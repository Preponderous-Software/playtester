# Playtester - AI Playtesting and Game Automation

An open-source Python toolkit for playing games with AI: parallel AI agents that playtest a real game headless, and a framework for automating game play from screenshots.

## Description

Playtester has two parts:

- **The agent playtest kit** (the main part). Any number of AI agents (for example Claude Code subagents) play the real game at once, each in its own headless session and toward its own goal, the way a person would: by looking at screenshots and pressing keys. Each writes a structured report, and the reports are merged into one summary with grouped findings and objective timings. The `pt` command runs and drives the sessions; a **profile** describes each game; games can optionally implement a small **probe** (state and event files) so agents can steer precisely. A tiny demo game ships with the kit, and Beyond Nations, Kindling and Atman are bundled as profiles. A profile can also give agents questions to answer at the end of a session (what the game seemed to be about, say), and the summary sets their answers side by side. See [docs/AGENT_PLAYTESTING.md](docs/AGENT_PLAYTESTING.md).
- **The screenshot automation framework (experimental).** Screenshot capture, an AI decision engine and a keyboard executor, wired together by `GameAutomator`. The decision engine is **mocked**: no AI model is integrated yet, and [docs/IMPLEMENTATION_PLAN.md](docs/IMPLEMENTATION_PLAN.md) describes how one could be (LLaVA, CLIP, MiniGPT-4, OpenFlamingo). See [The automation framework](#the-automation-framework-experimental).

## Quick start: the agent playtest kit

You need Linux (or WSL2) with Python 3.8 or newer; no desktop is needed. The kit is standard-library Python, so installing it installs no Python packages.

```bash
# system tools: a virtual X server, input, screenshots, software OpenGL
sudo apt-get install -y xvfb xdotool imagemagick libgl1-mesa-dri

git clone https://github.com/Preponderous-Software/playtester.git
cd playtester
pip install -e .                   # gives the `pt` command (also `python -m playtester`)
# or, without a checkout: pip install git+https://github.com/Preponderous-Software/playtester

pt profiles                        # the bundled game profiles
PT_ROOT=/tmp/pt-try pt smoke --profile demo
```

`pt smoke --profile demo` plays the bundled demo game through a scripted session (start it, walk to the trees, chop until the *Gather wood* objective completes) and prints `PASS` when this machine can run the kit. Its screenshots and logs stay under `/tmp/pt-try`.

Then drive one session by hand, as an agent would:

```bash
export PT_ROOT=/tmp/pt-try PT_SESSION=me     # every pt command needs these
pt start --profile demo --seed 7
pt shot title                                # prints the PNG path; open it
pt key space && pt await WORLD
pt state                                     # what the game reports about itself
pt walkto tree && pt key e                   # walk to the nearest tree and chop
pt events 5
pt stop
```

To run a coordinated playtest with many agents, install the coordinator skill into the game's checkout and ask Claude Code to `/playtest`:

```bash
pt install-skill ~/beyond-nations --profile beyond-nations
```

To playtest your own game, write a profile for it: see [Adding a game](docs/PROFILES.md#adding-a-game). The profile can live in the game's own repository (`tests/playtest/profile.json`), where `pt` finds it with no `--profile`, and `pt smoke` (scripted inputs, screenshots and an expected event, no AI) can run in the game's CI: see [Keeping the profile in the game's repository](docs/PROFILES.md#keeping-the-profile-in-the-games-repository) and [A deterministic smoke check in the game's CI](docs/PROFILES.md#a-deterministic-smoke-check-in-the-games-ci).

One install serves every game: clone playtester once, `pip install -e .` into a virtual environment, and point it at each game with `--game-dir`. Keep game-specific scripts in the game's repository, not in a scratch directory or a per-game copy of playtester.

| Document | |
| --- | --- |
| [docs/AGENT_PLAYTESTING.md](docs/AGENT_PLAYTESTING.md) | The kit: install, commands, running N agents, costs, goals, reading the summary, troubleshooting |
| [docs/PROFILES.md](docs/PROFILES.md) | Game profiles: every field, and [adding a game](docs/PROFILES.md#adding-a-game) |
| [docs/PROBE_CONTRACT.md](docs/PROBE_CONTRACT.md) | The optional probe a game can implement (`state.json`, `events.jsonl`) |

## Bundled games

| Profile | Game | Needs |
| --- | --- | --- |
| `demo` | A tiny top-down test game that ships with playtester (`playtester.demo`) | Nothing more: no clone, no build |
| `beyond-nations` | [Beyond Nations](https://github.com/Preponderous-Software/beyond-nations), a 3D colony-and-nations game | The .NET 8 SDK; release **0.5.0** or newer for the probe (0.5.0 is marked as a pre-release on GitHub, so the "latest release" link skips it) |
| `kindling` | [Kindling](https://github.com/Preponderous-Software/kindling), a first-person homestead game | CMake and a C++17 compiler, plus the X11 development packages its SDL3 build needs; commit **d47730f** or newer for the probe |
| `atman` | [Atman](https://github.com/Preponderous-Software/atman), a first-person game about Advaita Vedānta | CMake and a C++17 compiler, plus the X11 development packages its SDL3 build needs; release **0.1.0** or newer. No probe: agents play from screenshots, and answer questions about what the game taught |

The profiles start a game you have cloned and built; pass its checkout with `--game-dir` (or `PT_GAME_DIR`). `pt validate-profile NAME` prints a profile's build command and the toolchain it needs.

Games on the Strata engine can also run on the **Strata driver**, headless with no Xvfb, xdotool or ImageMagick, and with `pt start --clock stepped` a world that waits for the agent: `kindling-strata`, `atman-strata`, `steading-strata`, `orrery-strata` and `sisyphus-strata`. See [Drivers](docs/PROFILES.md#drivers) and [The Strata driver](docs/AGENT_PLAYTESTING.md#the-strata-driver).

Windows-only games can run on the **Windows driver**, from WSL2 on the real Windows desktop (one session at a time, under a desktop lock, since it takes over the screen): `warband`, for Mount&Blade: Warband and its modules, with probe lines a module's test build shows on screen, read by OCR ([PROBE_LINES.md](docs/PROBE_LINES.md)), and errors from the game's `rgl_log.txt` after it exits as the probe. See [The Windows driver](docs/AGENT_PLAYTESTING.md#the-windows-driver).

**Beyond Nations** (`pt start --profile beyond-nations --game-dir ~/beyond-nations`):

```bash
git clone https://github.com/Preponderous-Software/beyond-nations.git ~/beyond-nations
cd ~/beyond-nations
git checkout 0.5.0          # or any later release; main works too
dotnet build src/BeyondNations.Desktop/BeyondNations.Desktop.csproj -c Release
```

**Kindling** (`pt start --profile kindling --game-dir ~/kindling`):

```bash
sudo apt-get install -y cmake g++ libx11-dev libxext-dev libxcursor-dev libxi-dev \
    libxfixes-dev libxrandr-dev libxss-dev
git clone https://github.com/Preponderous-Software/kindling.git ~/kindling
cd ~/kindling
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release && cmake --build build --target kindling -j4
```

**Atman** (`pt start --profile atman --game-dir ~/atman`), with the same packages as Kindling:

```bash
git clone https://github.com/Preponderous-Software/atman.git ~/atman
cd ~/atman
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release && cmake --build build --target atman -j4
```

A game without a probe can still be playtested from screenshots alone; the probe adds precise state, events and the `await`, `face` and `walkto` commands.

## Sharing the Windows desktop

The Windows driver's desktop lock lets one session at a time drive the desktop, but a second session is simply refused. When several agent sessions on one machine share a Windows desktop, `desktop-queue` puts them in line in front of that lock, so each waits its turn without telling the others, and covers desktop work that is not a `pt` session (an installer, a check run by hand) with a **hold** on the same lock.

```bash
desktop-queue status                                   # who holds the desktop, for how long, who waits (--json)
desktop-queue wait NAME --minutes 20 --note "UI check" # join, block until NAME's turn, then hold it (exit 0)
PT_DESKTOP_HOLDER=NAME pt start ...                    # pt runs inside NAME's hold; pt stop leaves the hold
desktop-queue release NAME                             # free the desktop; the next in line gets it
desktop-queue hold NAME                                # hold it now, if free and nobody is ahead (exit 1 if not)
desktop-queue join NAME [--minutes N] [--note TEXT]    # get in line without waiting
desktop-queue leave NAME                               # get out of line
```

`NAME` is free-form (a session's name). An agent runs `wait` as a background job: it exits when the desktop is that session's, which is the notification. `wait --timeout S` gives up after S seconds with exit 2 and stays in line. `python -m playtester.desktop_queue` is the same command.

The queue is a JSON file next to the lock (`~/.pt-windows-desktop.queue.json`; `PT_DESKTOP_QUEUE` or `--queue`), changed under an `flock`. A hold is a lock record in the driver's own format whose pid is a small keeper process, so the driver's staleness check covers it: a hold ends at `release`, if its keeper dies, or after `--max-hold-minutes` (default 240), when the keeper frees the desktop itself. Queue entries are dropped when the `wait` that owned them has gone, and entries nobody waits on after `--max-age-minutes` (default 360). A `pt` session started outside the queue still holds the desktop as before, and waiters wait for it.

## Ghost trails

`pt ghosts` replays recorded sessions as fading coloured paths, one colour a session, so a run shows at a glance where players went, where they lingered and where they gave up: a **ring** marks a stall, a **cube** a death, a **pin** where the session ended.

![Three Kindling sessions as ghost trails, rendered with Strata](docs/media/ghosts-kindling.gif)

*Three scripted Kindling sessions on the Strata driver's stepped clock ([how they were recorded](docs/media/ghosts-kindling/record.sh)): s01 walks in to the hearth and on to the window and debris, s02 wanders the yard and stands by the mare for half a minute, s03 walks in, turns and stands still for 25 seconds. Rendered with [Strata](https://github.com/Preponderous-Software/strata), headless on llvmpipe.*

```bash
pt ghosts $PT_ROOT -o ghosts.png                  # every session of a run
pt ghosts run-a run-b --gif ghosts.gif           # two runs, replayed side by side
```

Positions come from `track.jsonl`, which `pt` writes from the probe's `state.json` as a session is played, so every game with a probe has one. Rendering needs Strata's Python binding (`pip install "strata-engine @ git+https://github.com/Preponderous-Software/strata#subdirectory=bindings/python"`), which playtester does not depend on. See [Ghost trails](docs/AGENT_PLAYTESTING.md#ghost-trails).

## The automation framework (experimental)

The framework captures screenshots of a game running on your desktop, asks a decision engine for an action and sends key presses. **The decision engine is mocked** (it cycles through a fixed list of actions), and the Ophidian and Roam presets are templates with mocked implementations. It needs a graphical desktop (X11, Wayland, Windows or macOS) and the `automation` extra, which adds pillow, pyautogui and pynput:

```bash
pip install -e ".[automation]"
```

Without the extra, `from playtester import GameAutomator` raises an `ImportError` that names it.

### Documentation

- [User Guide](USER_GUIDE.md) – Getting started and common scenarios
- [API Reference](docs/API_REFERENCE.md) – Complete API documentation
- [Implementation Plan](docs/IMPLEMENTATION_PLAN.md) – Roadmap for AI integration
- [Architecture](docs/ARCHITECTURE.md) – System design diagrams

### Running the example

```bash
cd examples
python basic_example.py
```

### Game-Specific Automation

```python
from playtester.games import OphidianAutomator

# Create and start the automator
automator = OphidianAutomator(save_screenshots=True)
automator.start(max_cycles=10)
```

### Custom Automation

```python
from playtester import GameAutomator, ScreenshotCapture
from playtester.ai_decision_engine import MockedAIDecisionEngine, GameAction
from playtester.action_executor import KeyboardActionExecutor

capture = ScreenshotCapture()
engine = MockedAIDecisionEngine([GameAction.MOVE_UP, GameAction.ACTION_PRIMARY])
executor = KeyboardActionExecutor()

automator = GameAutomator(capture, engine, executor)
for cycle in automator.run_continuous(max_cycles=20):
    print(f"{cycle['action'].name} (confidence: {cycle['confidence']:.2f})")
```

`KeyboardActionExecutor` sends real key presses to whatever window has focus; use `MockedActionExecutor` to try the loop safely.

## Support

### Experiencing a bug?

Please file a bug report [here](https://github.com/Preponderous-Software/playtester/issues/new).

- [Known Issues](https://github.com/Preponderous-Software/playtester/issues)

### Questions?

- [Documentation](docs/AGENT_PLAYTESTING.md) for the agent kit, [docs/README.md](docs/README.md) for the automation framework
- Ask in a [GitHub issue](https://github.com/Preponderous-Software/playtester/issues)

### Security

Report vulnerabilities privately, as described in [SECURITY.md](SECURITY.md).

## Contributing

- [CONTRIBUTING.md](CONTRIBUTING.md) – How to contribute to this project
- [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md) – How we treat each other
- [GitHub Issues](https://github.com/Preponderous-Software/playtester/issues) – Find something to work on

See [CONTRIBUTING.md](CONTRIBUTING.md) for detailed information on how to contribute to this project.

## Testing

### Test suite

```bash
python -m unittest discover -s tests -t .
```

The end-to-end tests in `tests/test_harness_live.py` play the demo game in real virtual displays; they are skipped unless Xvfb, xdotool and ImageMagick are installed. The rest need nothing beyond Python.

### Syntax Verification

```bash
python -m py_compile src/playtester/*.py src/playtester/*/*.py examples/*.py ci/*.py tests/*.py
```

If all files compile without errors, the syntax is valid.

### Continuous Integration

Every pull request runs the `Build` workflow (job `test`, Python 3.8): the syntax check above, the unit and end-to-end test suite (`python -m unittest discover -s tests -t .`, which plays the bundled demo game in real virtual displays, three sessions at once), `pt smoke --profile demo`, an import check of the automation classes and `ci/smoke_test.py`, which captures screenshots of a virtual screen and runs four mocked automation cycles. The automation classes need the `automation` extra and a display at import time, so those checks run under Xvfb; the agent kit needs neither. See [CONTRIBUTING.md](CONTRIBUTING.md#continuous-integration) for running these locally.

### Manual Testing

Run the automation framework's example scripts (requires a display environment and the `automation` extra):

```bash
cd examples
python basic_example.py
python ophidian_example.py
python roam_example.py
```

## Development

### Technology Stack

- **Language**: Python 3.8+
- **Dependencies**: none for the agent kit (standard-library Python plus Xvfb, xdotool and ImageMagick); pillow, pyautogui and pynput for the automation framework (the `automation` extra)
- **Package Manager**: pip
- **Build Tool**: setuptools

### Project Structure

```
playtester/
├── src/playtester/          # Main package
│   ├── harness/             # Agent playtest kit: the pt command, sessions, profiles, smoke, measure
│   ├── agents/              # Agent prompt, report validation, aggregation
│   ├── data/                # Bundled profiles, schemas, the agent prompt, the coordinator skill
│   ├── demo.py              # A tiny game implementing the probe, for tests
│   ├── probecheck.py, schema.py
│   ├── screenshot_capture.py, ai_decision_engine.py, action_executor.py, game_automator.py
│   └── games/               # Automation presets (Ophidian, Roam)
├── examples/                # Example scripts
├── docs/                    # Documentation
└── tests/                   # Unit and end-to-end tests
```

### Development Workflow

1. Fork and clone the repository
2. Create a feature branch
3. Make your changes
4. Test your changes
5. Submit a pull request

See [CONTRIBUTING.md](CONTRIBUTING.md) for detailed instructions.

## Authors and Acknowledgement

### Developers

| Name | Main Contributions |
|------|-------------------|
| dmccoystephenson | Project creator and maintainer |

Much of the code and documentation was written with AI coding assistants (GitHub Copilot and Claude Code) and reviewed by the maintainer.

### Project Origin

Playtester began as an open-source framework for automating gameplay through AI-driven decision making, and grew into a kit for letting AI agents playtest real games headless and report what they find.

## License

This project is licensed under the [MIT License](LICENSE).

## Project Status

This project is in active development.

### Current Status

✅ **Implemented:**
- The agent playtest kit: headless sessions, the `pt` command, game profiles, the probe contract, the agent prompt, report validation and aggregation, ghost trails of where players went (`pt ghosts`, rendered with Strata), the `/playtest` coordinator skill
- Unit and end-to-end tests for the kit, run in CI
- The automation framework's architecture and loop, screenshot capture and action execution
- Game-specific automation templates (Ophidian, Roam), with mocked implementations

🚧 **In Progress:**
- AI decision engine integration with open-source models (the engine is mocked)
- Game-specific UI detection for the automation framework

See [CHANGELOG.md](CHANGELOG.md) for version history and [docs/IMPLEMENTATION_PLAN.md](docs/IMPLEMENTATION_PLAN.md) for the roadmap.

### Supported Games

- **Agent playtest kit** – the demo game, Beyond Nations, Kindling and Atman, plus Kindling, Atman, steading, orrery and Sisyphus on the Strata driver (see [Bundled games](#bundled-games)), and any game you write a profile for
- **Automation framework** – Ophidian and Roam templates with mocked implementations, and a base for your own automators