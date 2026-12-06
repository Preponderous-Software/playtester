"""desktop-queue: the FIFO in front of the Windows desktop lock, holds, and pt inside a hold.

Everything runs on temporary files; holds are kept by real (short-lived) keeper
processes, and dead or reused pids stand in for sessions that have gone.
"""

import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import warnings
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

from tests import helpers  # noqa: F401  (puts src/ on sys.path)
from playtester import desktop_queue
from playtester.desktop_queue import DesktopQueue
from playtester.harness import windows_driver


def dead_pid() -> int:
    p = subprocess.Popen([sys.executable, "-c", "pass"])
    p.wait()
    return p.pid


def wait_until(check, timeout=10.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if check():
            return True
        time.sleep(0.05)
    return False


class QueueTestBase(unittest.TestCase):
    def setUp(self):
        # keepers outlive the call that started them on purpose; their Popen objects are never waited for
        warnings.simplefilter("ignore", ResourceWarning)
        self.dir = tempfile.mkdtemp()
        self.lock = os.path.join(self.dir, "desktop.lock")
        self.queue = os.path.join(self.dir, "desktop.queue.json")
        self.q = DesktopQueue(self.queue, self.lock)
        env = mock.patch.dict(os.environ, {"PT_WINDOWS_LOCK": self.lock, "PT_DESKTOP_QUEUE": self.queue})
        env.start()
        self.addCleanup(env.stop)

    def tearDown(self):
        record = windows_driver.read_lock(self.lock)
        if windows_driver.is_hold(record):
            self.q.release(record["session"])
        shutil.rmtree(self.dir, ignore_errors=True)



def _zombie(pid):
    """Whether ``pid`` has ended (gone, or a zombie its parent has not reaped)."""
    try:
        with open("/proc/%d/stat" % pid) as f:
            return f.read().rsplit(")", 1)[1].split()[0] == "Z"
    except OSError:
        return True


class PathsAndNamesTest(unittest.TestCase):
    def test_the_queue_sits_next_to_the_lock(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("PT_DESKTOP_QUEUE", None)
            self.assertEqual(desktop_queue.default_queue_path("/x/.pt-windows-desktop.lock"),
                             "/x/.pt-windows-desktop.queue.json")
            os.environ["PT_DESKTOP_QUEUE"] = "/y/q.json"
            self.assertEqual(desktop_queue.default_queue_path("/x/a.lock"), "/y/q.json")

    def test_names_are_free_form_but_one_line(self):
        self.assertEqual(desktop_queue.check_name("  Night owl 2 "), "Night owl 2")
        for bad in ("", "   ", "a\nb", "x" * 65):
            with self.assertRaises(desktop_queue.QueueError):
                desktop_queue.check_name(bad)


class QueueOrderTest(QueueTestBase):
    def test_join_is_first_in_first_out_and_updates_in_place(self):
        self.assertEqual(self.q.join("Alpha", 20, "install check"), 1)
        self.assertEqual(self.q.join("Bravo"), 2)
        self.assertEqual(self.q.join("Alpha", 5), 1)
        entries = self.q.entries()
        self.assertEqual([e["name"] for e in entries], ["Alpha", "Bravo"])
        self.assertEqual(entries[0]["minutes"], 5)
        self.assertEqual(entries[0]["note"], "install check")

    def test_leave(self):
        self.q.join("Alpha")
        self.q.join("Bravo")
        self.assertTrue(self.q.leave("Alpha"))
        self.assertFalse(self.q.leave("Alpha"))
        self.assertEqual([e["name"] for e in self.q.entries()], ["Bravo"])

    def test_entries_of_dead_waiters_and_old_entries_are_dropped(self):
        now = desktop_queue.now_ms()
        entries = [
            {"name": "Gone", "joinedAtMs": now, "pid": dead_pid(), "pidStart": "1"},
            # this pid now belongs to another process (its start time differs)
            {"name": "Reused", "joinedAtMs": now, "pid": os.getpid(), "pidStart": "0"},
            {"name": "Old", "joinedAtMs": now - 7 * 3600 * 1000},
            {"name": "Fresh", "joinedAtMs": now},
            # a live waiter never ages out
            {"name": "Alive", "joinedAtMs": 0, "pid": os.getpid(), "pidStart": _start(os.getpid())},
        ]
        with open(self.queue, "w") as f:
            json.dump({"entries": entries}, f)
        self.assertEqual([e["name"] for e in self.q.entries()], ["Fresh", "Alive"])
        # and they are gone from the file too
        with open(self.queue) as f:
            self.assertEqual([e["name"] for e in json.load(f)["entries"]], ["Fresh", "Alive"])
        shorter = DesktopQueue(self.queue, self.lock, max_age_min=0)
        self.assertEqual([e["name"] for e in shorter.entries()], ["Alive"])

    def test_a_damaged_queue_file_reads_as_empty(self):
        with open(self.queue, "w") as f:
            f.write("{nope")
        self.assertEqual(self.q.entries(), [])
        self.assertEqual(self.q.join("Alpha"), 1)

    def test_concurrent_joins_lose_nobody(self):
        start = threading.Barrier(10)

        def join(i):
            start.wait()
            DesktopQueue(self.queue, self.lock).join("s%02d" % i)
        threads = [threading.Thread(target=join, args=(i,)) for i in range(10)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(sorted(e["name"] for e in self.q.entries()), ["s%02d" % i for i in range(10)])


def _start(pid):
    from playtester.harness.session import proc_start_time
    return proc_start_time(pid)


class HoldTest(QueueTestBase):
    def test_hold_writes_a_live_lock_in_the_drivers_format(self):
        record = self.q.try_take("Alpha", minutes=10, note="installer")
        self.assertIsNotNone(record)
        on_disk = windows_driver.read_lock(self.lock)
        self.assertEqual(on_disk["session"], "Alpha")
        self.assertTrue(windows_driver.is_hold(on_disk))
        self.assertTrue(windows_driver.lock_is_live(on_disk))
        self.assertNotEqual(on_disk["pid"], os.getpid())  # a keeper, not this process
        self.assertEqual(on_disk["minutes"], 10)
        # the holder heads the queue, kept alive by the keeper
        entries = self.q.entries()
        self.assertEqual(entries[0]["name"], "Alpha")
        self.assertEqual(entries[0]["pid"], on_disk["pid"])
        # holding again is a no-op that returns the same hold
        self.assertEqual(self.q.try_take("Alpha")["pid"], on_disk["pid"])
        # and so is waiting for it: the entry still lives by the keeper afterwards
        self.assertEqual(desktop_queue.wait(self.q, "Alpha", timeout=1, out=io.StringIO()), desktop_queue.OK)
        self.assertEqual(self.q.entries()[0]["pid"], on_disk["pid"])

    def test_pt_refuses_others_while_a_hold_is_live(self):
        self.q.try_take("Alpha")
        with self.assertRaises(windows_driver.DesktopLockError) as e:
            windows_driver.acquire_lock("s01", "/runs/a", os.getpid(), self.lock)
        self.assertIn("held by a desktop-queue hold by Alpha", str(e.exception))
        self.assertIn("PT_DESKTOP_HOLDER=Alpha", str(e.exception))

    def test_pt_runs_inside_its_holders_hold_and_leaves_it_in_place(self):
        record = self.q.try_take("Alpha")
        with mock.patch.dict(os.environ, {"PT_DESKTOP_HOLDER": "Alpha"}):
            got = windows_driver.acquire_lock("s01", "/runs/a", os.getpid(), self.lock)
            self.assertEqual(got["pid"], record["pid"])
            windows_driver.update_lock("s01", "/runs/a", os.getpid(), self.lock)
            self.assertFalse(windows_driver.release_lock("s01", "/runs/a", self.lock))
        self.assertEqual(windows_driver.read_lock(self.lock), record)
        with mock.patch.dict(os.environ, {"PT_DESKTOP_HOLDER": "Bravo"}):
            with self.assertRaises(windows_driver.DesktopLockError):
                windows_driver.acquire_lock("s01", "/runs/a", os.getpid(), self.lock)

    def test_a_pt_session_keeps_the_desktop_from_the_queue(self):
        windows_driver.acquire_lock("s01", "/runs/a", os.getpid(), self.lock)
        self.assertIsNone(self.q.try_take("Alpha"))
        state = self.q.status()
        self.assertFalse(state["free"])
        self.assertEqual(state["holder"]["kind"], "pt")
        self.assertEqual(state["holder"]["name"], "s01")
        windows_driver.release_lock("s01", "/runs/a", self.lock)
        self.assertIsNotNone(self.q.try_take("Alpha"))

    def test_nobody_jumps_the_queue(self):
        self.q.join("Alpha")
        self.q.join("Bravo")
        self.assertIsNone(self.q.try_take("Bravo"))
        self.assertIsNone(self.q.try_take("Charlie"))  # not in line, and others wait
        self.assertIsNotNone(self.q.try_take("Alpha"))
        self.assertIsNone(self.q.try_take("Bravo"))  # Alpha holds it
        self.assertTrue(self.q.release("Alpha"))
        self.assertIsNotNone(self.q.try_take("Bravo"))

    def test_release_frees_the_lock_stops_the_keeper_and_pops_the_holder(self):
        record = self.q.try_take("Alpha")
        self.q.join("Bravo")
        self.assertTrue(self.q.release("Alpha"))
        self.assertFalse(os.path.exists(self.lock))
        self.assertTrue(wait_until(lambda: _zombie(record["pid"]) or not os.path.exists("/proc/%d" % record["pid"])))
        self.assertEqual([e["name"] for e in self.q.entries()], ["Bravo"])
        self.assertFalse(self.q.release("Alpha"))

    def test_release_leaves_someone_elses_lock_alone(self):
        windows_driver.acquire_lock("s01", "/runs/a", os.getpid(), self.lock)
        self.q.join("Alpha")
        self.assertTrue(self.q.release("Alpha"))  # it only leaves the queue
        self.assertEqual(windows_driver.read_lock(self.lock)["session"], "s01")

    def test_a_hold_whose_keeper_died_is_stale(self):
        record = self.q.try_take("Alpha")
        os.kill(record["pid"], 9)
        self.assertTrue(wait_until(lambda: not windows_driver.lock_is_live(windows_driver.read_lock(self.lock))))
        self.assertTrue(self.q.status()["free"])
        self.assertEqual(self.q.entries(), [])  # the holder's entry lived by the keeper
        self.assertIsNotNone(self.q.try_take("Bravo"))

    def test_the_keeper_frees_the_desktop_when_the_hold_runs_out(self):
        record = self.q.try_take("Alpha", max_hold_min=1.0 / 60)  # one second
        self.assertTrue(wait_until(lambda: not os.path.exists(self.lock), timeout=15))
        self.assertTrue(wait_until(lambda: self.q.entries() == []))
        self.assertTrue(wait_until(lambda: _zombie(record["pid"]) or not os.path.exists("/proc/%d" % record["pid"])))

    def test_the_keeper_exits_when_the_lock_is_no_longer_its_own(self):
        record = self.q.try_take("Alpha")
        os.remove(self.lock)
        self.assertTrue(wait_until(lambda: _zombie(record["pid"]) or not os.path.exists("/proc/%d" % record["pid"]),
                                   timeout=15))


class WaitTest(QueueTestBase):
    def test_wait_takes_a_free_desktop_at_once(self):
        out = io.StringIO()
        self.assertEqual(desktop_queue.wait(self.q, "Alpha", timeout=5, out=out), desktop_queue.OK)
        self.assertIn("Alpha holds the desktop", out.getvalue())
        self.assertEqual(windows_driver.read_lock(self.lock)["session"], "Alpha")

    def test_wait_times_out_and_stays_in_line(self):
        windows_driver.acquire_lock("s01", "/runs/a", os.getpid(), self.lock)
        out = io.StringIO()
        code = desktop_queue.wait(self.q, "Alpha", timeout=0.3, minutes=5, poll=0.05, out=out)
        self.assertEqual(code, desktop_queue.TIMED_OUT)
        self.assertIn("position 1 of 1", out.getvalue())
        self.assertIn("held by s01", out.getvalue())
        entries = self.q.entries()
        self.assertEqual(entries[0]["name"], "Alpha")
        self.assertNotIn("pid", entries[0])  # it now ages out instead

    def test_waiters_get_the_desktop_in_order(self):
        self.q.try_take("Holder")
        got = []

        def waiter(name):
            q = DesktopQueue(self.queue, self.lock)
            if desktop_queue.wait(q, name, timeout=30, poll=0.05, out=io.StringIO()) == desktop_queue.OK:
                got.append(name)
        first = threading.Thread(target=waiter, args=("Alpha",))
        first.start()
        self.assertTrue(wait_until(lambda: [e["name"] for e in self.q.entries()] == ["Holder", "Alpha"]))
        second = threading.Thread(target=waiter, args=("Bravo",))
        second.start()
        self.assertTrue(wait_until(lambda: len(self.q.entries()) == 3))
        self.q.release("Holder")
        first.join(10)
        self.assertEqual(got, ["Alpha"])
        self.assertEqual(windows_driver.read_lock(self.lock)["session"], "Alpha")
        self.q.release("Alpha")
        second.join(10)
        self.assertEqual(got, ["Alpha", "Bravo"])

    def test_the_cli_wait_exits_while_its_keeper_runs_on(self):
        # run as a background job would: the command must end even though the keeper lives on
        env = dict(os.environ, PYTHONPATH=helpers.SRC)
        proc = subprocess.run([sys.executable, "-m", "playtester.desktop_queue", "wait", "Alpha", "--timeout", "10",
                               "--minutes", "3", "--note", "installer"],
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env, timeout=30)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        record = windows_driver.read_lock(self.lock)
        self.assertTrue(windows_driver.lock_is_live(record))
        self.assertEqual(record["note"], "installer")


class CliTest(QueueTestBase):
    def run_cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = desktop_queue.main(["--queue", self.queue, "--lock", self.lock] + list(argv))
        return code, out.getvalue(), err.getvalue()

    def test_join_hold_status_release(self):
        self.assertEqual(self.run_cli("join", "Alpha", "--minutes", "15", "--note", "headless check")[0], 0)
        self.assertEqual(self.run_cli("join", "Bravo", "--minutes", "30")[0], 0)
        code, _, err = self.run_cli("hold", "Bravo")
        self.assertEqual(code, desktop_queue.REFUSED)
        self.assertIn("1. Alpha", err)
        self.assertEqual(self.run_cli("hold", "Alpha")[0], 0)
        code, out, _ = self.run_cli("status")
        self.assertIn("held by Alpha (hold", out)
        self.assertIn("1. Alpha [holding]", out)
        self.assertIn("2. Bravo [queued]", out)
        self.assertIn("~15 min ahead", out)
        code, out, _ = self.run_cli("status", "--json")
        state = json.loads(out)
        self.assertEqual(state["holder"]["name"], "Alpha")
        self.assertEqual(state["holder"]["note"], "headless check")
        self.assertEqual([e["name"] for e in state["queue"]], ["Alpha", "Bravo"])
        self.assertEqual(self.run_cli("release", "Alpha")[0], 0)
        self.assertEqual(self.run_cli("release", "Alpha")[0], desktop_queue.REFUSED)
        self.assertTrue(json.loads(self.run_cli("status", "--json")[1])["free"])
        self.assertEqual(self.run_cli("leave", "Bravo")[0], 0)
        self.assertEqual(self.run_cli("leave", "Bravo")[0], desktop_queue.REFUSED)
        self.assertIn("queue: empty", self.run_cli("status")[1])

    def test_a_bad_name_is_refused(self):
        self.assertEqual(self.run_cli("join", " ")[0], desktop_queue.REFUSED)


if __name__ == "__main__":
    unittest.main()
