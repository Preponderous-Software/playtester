"""``desktop-queue``: a first-in, first-out queue for the shared Windows desktop.

Several local agent sessions may share one Windows desktop, which only one of
them may drive at a time (see ``harness/windows_driver.py``: ``pt start`` takes
the desktop lock and ``pt stop`` frees it). This module adds a queue in front
of that lock, so sessions wait their turn without telling each other, and a
*hold* so that work on the desktop that is not a ``pt`` session (an
installer, a check run by hand) takes the same lock::

    desktop-queue join NAME [--minutes N] [--note TEXT]   # get in line
    desktop-queue wait NAME [--timeout S]                 # block until it is NAME's turn, then hold
    desktop-queue hold NAME                               # take the desktop now, if free and nobody is ahead
    desktop-queue release NAME                            # give it back; the next in line gets it
    desktop-queue leave NAME                              # get out of line
    desktop-queue status [--json]                         # who holds it, for how long, who waits

Names are free-form (a session's name). The queue is a JSON file next to the
lock (``~/.pt-windows-desktop.queue.json``; ``PT_DESKTOP_QUEUE`` or
``--queue``), changed only under an ``flock`` on ``<queue>.guard``.

A hold is a lock record of the driver's own format (``take_hold``) whose pid
is a small keeper process started by ``hold``/``wait``: the lock stays live
exactly as long as the keeper runs, so the driver's staleness check
(``lock_is_live``) applies unchanged. The keeper ends at ``release``, when the
lock is no longer its own, or after ``--max-hold-minutes`` (it then frees the
desktop itself). ``pt start`` run with ``PT_DESKTOP_HOLDER=NAME`` works inside
NAME's hold.

Entries go stale and are dropped when the process that was waiting has gone
(a ``wait`` that was killed), or, for entries nobody waits on, after
``--max-age-minutes``.
"""

import argparse
import contextlib
import fcntl
import json
import os
import signal
import subprocess
import sys
import time
from typing import Any, Dict, Iterator, List, Optional

from .harness import windows_driver
from .harness.session import proc_start_time, same_process

QUEUE_ENV = "PT_DESKTOP_QUEUE"
DEFAULT_MAX_AGE_MIN = 360.0
DEFAULT_MAX_HOLD_MIN = 240.0
POLL_SEC = 2.0
KEEPER_POLL_SEC = 5.0
# what a queue process's command line contains (only consulted for records without a start time)
OWN_COMMANDS = ["desktop_queue", "desktop-queue"]
MAX_NAME = 64

# exit codes
OK, REFUSED, TIMED_OUT = 0, 1, 2


class QueueError(Exception):
    """A request that cannot be carried out; the message says why."""


def now_ms() -> int:
    return int(time.time() * 1000)


def default_queue_path(lock: Optional[str] = None) -> str:
    """``PT_DESKTOP_QUEUE``, or the lock's path with ``.lock`` replaced by ``.queue.json``."""
    explicit = os.environ.get(QUEUE_ENV)
    if explicit:
        return explicit
    lock = lock or windows_driver.lock_path()
    base = lock[:-len(".lock")] if lock.endswith(".lock") else lock
    return base + ".queue.json"


def check_name(name: str) -> str:
    """A queue name: free-form, but one line, not empty and at most 64 characters."""
    name = (name or "").strip()
    if not name or len(name) > MAX_NAME or any(c in name for c in "\r\n\t"):
        raise QueueError("a name must be 1 to %d characters on one line" % MAX_NAME)
    return name


def _process_live(pid: Any, start: Optional[str]) -> bool:
    return isinstance(pid, int) and same_process(pid, start, OWN_COMMANDS)


class DesktopQueue:
    """The queue file plus the desktop lock it sits in front of."""

    def __init__(self, queue: Optional[str] = None, lock: Optional[str] = None,
                 max_age_min: float = DEFAULT_MAX_AGE_MIN):
        self.lock = lock or windows_driver.lock_path()
        self.queue = queue or default_queue_path(self.lock)
        self.max_age_ms = int(max_age_min * 60 * 1000)

    # --- the queue file -------------------------------------------------------

    @contextlib.contextmanager
    def _guard(self) -> Iterator[None]:
        fd = os.open(self.queue + ".guard", os.O_RDWR | os.O_CREAT, 0o644)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            yield
        finally:
            os.close(fd)

    def _load(self) -> List[Dict[str, Any]]:
        try:
            with open(self.queue, encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            return []
        entries = data.get("entries") if isinstance(data, dict) else None
        return [e for e in entries or [] if isinstance(e, dict) and isinstance(e.get("name"), str)]

    def _save(self, entries: List[Dict[str, Any]]) -> None:
        tmp = self.queue + ".%d.tmp" % os.getpid()
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"entries": entries}, f, indent=2)
        os.replace(tmp, self.queue)

    def entry_is_live(self, entry: Dict[str, Any], at_ms: Optional[int] = None) -> bool:
        """An entry with a pid lives as long as that process; one without, until it is ``max_age`` old."""
        if isinstance(entry.get("pid"), int):
            return _process_live(entry["pid"], entry.get("pidStart"))
        return (at_ms or now_ms()) - int(entry.get("joinedAtMs") or 0) < self.max_age_ms

    def _clean(self, entries: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        at = now_ms()
        return [e for e in entries if self.entry_is_live(e, at)]

    @contextlib.contextmanager
    def _edit(self) -> Iterator[List[Dict[str, Any]]]:
        """The live entries, under the guard; changes to the list are saved."""
        with self._guard():
            entries = self._clean(self._load())
            yield entries
            self._save(entries)

    def entries(self) -> List[Dict[str, Any]]:
        """The live entries, head first (stale ones are dropped from the file as well)."""
        with self._edit() as entries:
            return [dict(e) for e in entries]

    # --- the lock -------------------------------------------------------------

    def holder(self) -> Optional[Dict[str, Any]]:
        """The live lock record (a pt session or a hold), or None when the desktop is free."""
        record = windows_driver.read_lock(self.lock)
        return record if windows_driver.lock_is_live(record) else None

    # --- requests ---------------------------------------------------------------

    def join(self, name: str, minutes: Optional[float] = None, note: Optional[str] = None,
             pid: Optional[int] = None) -> int:
        """Puts ``name`` at the end of the queue (or updates its estimate and note in place); its position."""
        name = check_name(name)
        with self._edit() as entries:
            entry = next((e for e in entries if e["name"] == name), None)
            if entry is None:
                entry = {"name": name, "joinedAtMs": now_ms()}
                entries.append(entry)
            if minutes is not None:
                entry["minutes"] = minutes
            if note is not None:
                entry["note"] = note
            if pid is not None and "heldSinceMs" not in entry:  # a holder's entry lives by its keeper
                entry["pid"] = pid
                entry["pidStart"] = proc_start_time(pid)
            return entries.index(entry) + 1

    def leave(self, name: str) -> bool:
        """Takes ``name`` out of the queue (a hold it has stays until ``release``); whether it was in it."""
        name = check_name(name)
        with self._edit() as entries:
            before = len(entries)
            entries[:] = [e for e in entries if e["name"] != name]
            return len(entries) < before

    def forget_waiter(self, name: str, pid: int) -> None:
        """A ``wait`` that gives up: the entry stays, but no longer lives by ``pid`` (it ages out instead)."""
        with self._edit() as entries:
            for e in entries:
                if e["name"] == name and e.get("pid") == pid:
                    e.pop("pid", None)
                    e.pop("pidStart", None)

    def try_take(self, name: str, minutes: Optional[float] = None, note: Optional[str] = None,
                 max_hold_min: float = DEFAULT_MAX_HOLD_MIN) -> Optional[Dict[str, Any]]:
        """Takes a hold for ``name`` if the desktop is free and nobody is ahead of it; the lock record or None.

        A name that already holds the desktop gets its hold back. A name not
        in the queue may take a free desktop only when nobody waits.
        """
        name = check_name(name)
        with self._edit() as entries:
            current = self.holder()
            if current is not None:
                if windows_driver.is_hold(current) and current.get("session") == name:
                    return current
                return None
            entry = next((e for e in entries if e["name"] == name), None)
            if entry is None:
                if entries:
                    return None
                entry = {"name": name, "joinedAtMs": now_ms()}
                entries.append(entry)
            elif entries[0] is not entry:
                return None
            if minutes is not None:
                entry["minutes"] = minutes
            if note is not None:
                entry["note"] = note
            until = now_ms() + int(max_hold_min * 60 * 1000)
            keeper = self._start_keeper(name, until)
            extra = {"expiresAtMs": until}
            for key in ("minutes", "note"):
                if entry.get(key) is not None:
                    extra[key] = entry[key]
            record = windows_driver.take_hold(name, keeper.pid, self.lock, extra)
            if record is None:
                keeper.stdin.close()  # no "go": it exits
                keeper.wait()
                return None
            entry.update({"pid": keeper.pid, "pidStart": record.get("pidStart"), "heldSinceMs": record["startedAtMs"]})
            keeper.stdin.write(b"go\n")
            keeper.stdin.close()
            return record

    def release(self, name: str) -> bool:
        """Frees ``name``'s hold and takes it out of the queue; whether there was either."""
        name = check_name(name)
        with self._guard():
            entries = self._clean(self._load())
            record = windows_driver.drop_hold(name, self.lock)
            kept = [e for e in entries if e["name"] != name]
            self._save(kept)
        if record is not None and _process_live(record.get("pid"), record.get("pidStart")):
            try:
                os.kill(record["pid"], signal.SIGTERM)
            except OSError:
                pass
        return record is not None or len(kept) < len(entries)

    def status(self) -> Dict[str, Any]:
        """Who holds the desktop and for how long, and who waits, head first."""
        at = now_ms()
        current = self.holder()
        holder = None  # type: Optional[Dict[str, Any]]
        if current is not None:
            hold = windows_driver.is_hold(current)
            holder = {"name": current.get("session"), "kind": "hold" if hold else "pt",
                      "root": None if hold else current.get("root"), "pid": current.get("pid"),
                      "sinceMs": current.get("startedAtMs"),
                      "heldSec": max(0, (at - int(current.get("startedAtMs") or at)) // 1000),
                      "minutes": current.get("minutes"), "note": current.get("note"),
                      "expiresAtMs": current.get("expiresAtMs")}
        queue = []
        ahead = 0.0
        for i, e in enumerate(self.entries()):
            holding = bool(holder and holder["kind"] == "hold" and holder["name"] == e["name"])
            queue.append({"position": i + 1, "name": e["name"], "minutes": e.get("minutes"), "note": e.get("note"),
                          "joinedAtMs": e.get("joinedAtMs"), "holding": holding,
                          "waiting": isinstance(e.get("pid"), int) and not holding,
                          "aheadMinutes": ahead})
            ahead += float(e.get("minutes") or 0)
        return {"free": holder is None, "holder": holder, "queue": queue, "lock": self.lock, "queueFile": self.queue}

    # --- the keeper -------------------------------------------------------------

    def _start_keeper(self, name: str, until_ms: int) -> subprocess.Popen:
        """Starts the process whose life is the hold's; it waits for "go" on its standard input."""
        env = dict(os.environ)
        src = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        env["PYTHONPATH"] = src + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
        cmd = [sys.executable, "-m", "playtester.desktop_queue", "--queue", self.queue, "--lock", self.lock,
               "_keep", name, "--until-ms", str(until_ms)]
        # its own session, and no inherited output: a backgrounded `wait` must be able to exit while it runs
        return subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                cwd="/", env=env, start_new_session=True)


def keep(q: DesktopQueue, name: str, until_ms: int, poll: float = KEEPER_POLL_SEC) -> int:
    """The keeper's loop: runs while the lock is its hold; at ``until_ms`` frees the desktop itself."""
    if sys.stdin.readline().strip() != "go":
        return OK
    me = os.getpid()
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    while True:
        record = windows_driver.read_lock(q.lock)
        if not windows_driver.is_hold(record) or record.get("pid") != me:
            return OK
        if now_ms() >= until_ms:
            windows_driver.drop_hold(name, q.lock, pid=me)
            with q._edit() as entries:
                entries[:] = [e for e in entries if not (e["name"] == name and e.get("pid") == me)]
            return OK
        time.sleep(max(0.05, min(poll, (until_ms - now_ms()) / 1000.0)))


def wait(q: DesktopQueue, name: str, timeout: Optional[float] = None, minutes: Optional[float] = None,
         note: Optional[str] = None, max_hold_min: float = DEFAULT_MAX_HOLD_MIN, poll: float = POLL_SEC,
         out: Any = None) -> int:
    """Joins (if need be) and blocks until ``name`` holds the desktop (OK) or ``timeout`` passes (TIMED_OUT)."""
    out = out or sys.stdout
    me = os.getpid()
    q.join(name, minutes, note, pid=me)
    deadline = None if timeout is None else time.time() + timeout
    last = None
    while True:
        record = q.try_take(name, minutes, note, max_hold_min)
        if record is not None:
            print("%s holds the desktop (pid %s); release it with: desktop-queue release %s"
                  % (name, record.get("pid"), _quote(name)), file=out, flush=True)
            return OK
        state = q.status()
        pos = next((e["position"] for e in state["queue"] if e["name"] == name), None)
        if pos is None:  # dropped meanwhile (left by hand, or cleaned): back in line at the end
            q.join(name, minutes, note, pid=me)
            continue
        line = "%s: position %d of %d; %s" % (name, pos, len(state["queue"]), _holder_text(state["holder"]))
        if line != last:
            print(line, file=out, flush=True)
            last = line
        if deadline is not None and time.time() >= deadline:
            q.forget_waiter(name, me)
            print("%s: gave up waiting after %ss (still in the queue; desktop-queue leave %s to get out)"
                  % (name, _num(timeout), _quote(name)), file=out, flush=True)
            return TIMED_OUT
        time.sleep(poll if deadline is None else max(0.0, min(poll, deadline - time.time())))


# --- output -------------------------------------------------------------------

def _num(x: Any) -> str:
    return ("%g" % x) if isinstance(x, (int, float)) else str(x)


def _quote(name: str) -> str:
    import shlex
    return shlex.quote(name)


def _duration(sec: float) -> str:
    sec = int(sec)
    return "%dh%02dm" % (sec // 3600, sec % 3600 // 60) if sec >= 3600 else "%dm%02ds" % (sec // 60, sec % 60)


def _holder_text(holder: Optional[Dict[str, Any]]) -> str:
    if holder is None:
        return "the desktop is free"
    what = "hold" if holder["kind"] == "hold" else "pt session in %s" % holder.get("root")
    text = "held by %s (%s, pid %s) for %s" % (holder["name"], what, holder.get("pid"), _duration(holder["heldSec"]))
    if holder.get("minutes"):
        text += ", estimate %s min" % _num(holder["minutes"])
    if holder.get("note"):
        text += ": %s" % holder["note"]
    return text


def format_status(state: Dict[str, Any]) -> str:
    lines = ["desktop: " + _holder_text(state["holder"])]
    if not state["queue"]:
        lines.append("queue: empty")
    else:
        lines.append("queue:")
        at = now_ms()
        for e in state["queue"]:
            flag = "holding" if e["holding"] else ("waiting" if e["waiting"] else "queued")
            text = "  %d. %s [%s] in line %s" % (e["position"], e["name"], flag,
                                                 _duration((at - int(e.get("joinedAtMs") or at)) / 1000.0))
            if e.get("minutes"):
                text += ", estimate %s min" % _num(e["minutes"])
            if e["aheadMinutes"] and not e["holding"]:
                text += ", ~%s min ahead" % _num(e["aheadMinutes"])
            if e.get("note"):
                text += ": %s" % e["note"]
            lines.append(text)
    return "\n".join(lines)


# --- command line -------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="desktop-queue", description=(
        "Take turns on the shared Windows desktop: a first-in, first-out queue in front of pt's desktop lock."))
    p.add_argument("--queue", help="the queue file (default: PT_DESKTOP_QUEUE, or next to the lock)")
    p.add_argument("--lock", help="the desktop lock (default: PT_WINDOWS_LOCK or ~/.pt-windows-desktop.lock)")
    p.add_argument("--max-age-minutes", type=float, default=DEFAULT_MAX_AGE_MIN,
                   help="drop entries nobody waits on after this long (default %(default)s)")
    sub = p.add_subparsers(dest="command")
    sub.required = True

    def entry_options(sp: argparse.ArgumentParser) -> None:
        sp.add_argument("--minutes", type=float, help="how long you expect to need the desktop")
        sp.add_argument("--note", help="what for")

    def hold_options(sp: argparse.ArgumentParser) -> None:
        sp.add_argument("--max-hold-minutes", type=float, default=DEFAULT_MAX_HOLD_MIN,
                        help="free the desktop by itself after this long (default %(default)s)")

    sp = sub.add_parser("join", help="get in line")
    sp.add_argument("name")
    entry_options(sp)
    sp = sub.add_parser("wait", help="block until it is NAME's turn and the desktop is free, then hold it")
    sp.add_argument("name")
    sp.add_argument("--timeout", type=float, help="give up after this many seconds (exit 2)")
    entry_options(sp)
    hold_options(sp)
    sp = sub.add_parser("hold", help="hold the desktop now (free, and nobody ahead), for work that is not pt")
    sp.add_argument("name")
    entry_options(sp)
    hold_options(sp)
    sp = sub.add_parser("release", help="free NAME's hold and leave the queue")
    sp.add_argument("name")
    sp = sub.add_parser("leave", help="get out of line")
    sp.add_argument("name")
    sp = sub.add_parser("status", help="who holds the desktop, and who waits")
    sp.add_argument("--json", action="store_true")
    sp = sub.add_parser("_keep", help=argparse.SUPPRESS)
    sp.add_argument("name")
    sp.add_argument("--until-ms", type=int, required=True)
    return p


def main(argv: Optional[List[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    q = DesktopQueue(args.queue, args.lock, args.max_age_minutes)
    try:
        if args.command == "_keep":
            return keep(q, args.name, args.until_ms)
        if args.command == "join":
            pos = q.join(args.name, args.minutes, args.note)
            print("%s is number %d in the queue" % (check_name(args.name), pos))
            return OK
        if args.command == "wait":
            return wait(q, args.name, args.timeout, args.minutes, args.note, args.max_hold_minutes)
        if args.command == "hold":
            record = q.try_take(args.name, args.minutes, args.note, args.max_hold_minutes)
            if record is None:
                print("not taken: %s" % format_status(q.status()), file=sys.stderr)
                return REFUSED
            print("%s holds the desktop (pid %s); release it with: desktop-queue release %s"
                  % (args.name, record.get("pid"), _quote(args.name)))
            return OK
        if args.command == "release":
            if q.release(args.name):
                print("%s released the desktop" % args.name)
                return OK
            print("%s held nothing and was not in the queue" % args.name, file=sys.stderr)
            return REFUSED
        if args.command == "leave":
            if q.leave(args.name):
                print("%s left the queue" % args.name)
                return OK
            print("%s was not in the queue" % args.name, file=sys.stderr)
            return REFUSED
        state = q.status()
        print(json.dumps(state, indent=2) if args.json else format_status(state))
        return OK
    except QueueError as e:
        print("desktop-queue: %s" % e, file=sys.stderr)
        return REFUSED


if __name__ == "__main__":
    sys.exit(main())
