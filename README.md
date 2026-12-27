# FPDB-3 — Free Poker Database

[![Release](https://img.shields.io/github/v/release/jejellyroll-fr/fpdb-3?sort=semver)](https://github.com/jejellyroll-fr/fpdb-3/releases/latest)
[![CI](https://github.com/jejellyroll-fr/fpdb-3/actions/workflows/ci.yml/badge.svg?branch=development)](https://github.com/jejellyroll-fr/fpdb-3/actions/workflows/ci.yml?query=branch%3Adevelopment)
[![Coverage](https://img.shields.io/endpoint?url=https%3A%2F%2Fraw.githubusercontent.com%2Fjejellyroll-fr%2Ffpdb-3%2Fbadges%2Fcoverage.json)](https://github.com/jejellyroll-fr/fpdb-3/actions/workflows/ci.yml?query=branch%3Adevelopment)
[![License: AGPL-3.0](https://img.shields.io/badge/license-AGPL--3.0-blue)](LICENSE)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-3776AB?logo=python&logoColor=white)](pyproject.toml)
[![Platforms](https://img.shields.io/badge/platforms-Linux%20%7C%20macOS%20%7C%20Windows-lightgrey)](#-prebuilt-downloads)
[![Downloads](https://img.shields.io/github/downloads/jejellyroll-fr/fpdb-3/total)](https://github.com/jejellyroll-fr/fpdb-3/releases)
[![Discord](https://img.shields.io/badge/chat-Discord-5865F2?logo=discord&logoColor=white)](https://discord.gg/mQJwt4NpUz)

A free, open-source poker tracker and HUD. fpdb imports your hand histories from 28 rooms into a
database you own, shows a real-time HUD over your tables, and gives you reports, graphs, a hand
replayer, tournament ICM and study tools afterwards. No account, no upload, no telemetry.

**Version 3.11.1 — released 28 November 2026.** Download it from the
[3.11.1 release](https://github.com/jejellyroll-fr/fpdb-3/releases/tag/v3.11.1). It fixes iPoker
auto-import (a retried hand is read again from its first line) and the Parser Debugger replay of
failed iPoker hands: see its [release notes](docs/RELEASE_NOTES_3.11.1.md). The
[3.11.0 release notes](docs/RELEASE_NOTES_3.11.0.md) cover the new rooms (PokerStars skins,
bet365.fr, win2day, ChampionPoker, Betclic's new client, Unibet.fr's 2026 client, BetRivers), the
redesigned HUD editor, the replayer's inspector and decision panel, the PokerTracker 4 database
import and the new Results Calendar and Tourney Stats.

The original FPDB-3 Python application: hand-history parsers, PySide6 GUI, statistics engine, and the HUD overlay. This repository hosts the standalone, self-contained legacy Python stack. It has been separated from the `fpdb-new` monorepo by removing all Rust and modern FastAPI components to keep it lightweight, fast, and easy to run.

## ✨ Highlights

- **Hand-History Import & Analysis** from 28 poker rooms. See [PARSER_SUPPORT.md](PARSER_SUPPORT.md) for which converters are covered by golden snapshots and which are kept only for historical archives.
- **Live capture** for rooms that write no hand-history files: SwC Poker (HTTP and native desktop), iPoker. The captures that reach into a client are off until you turn them on ([docs/live-capture.md](docs/live-capture.md)).
- **Real-Time HUD** overlay with draggable multiblock stats, positional panels, and a per-profile hero toggle. It shows players' history, never a recommended action, and never acts in the client: see [what fpdb does while you play](docs/fair-play.md) and check your room's rules first.
- **FastHUD for fast-fold tables** with deterministic seat rotation, single-renderer ownership,
  duplicate-HUD interlocks, and platform contracts for macOS and Windows.
- **Auto Notes**: rule-driven player notes with a visual workbench and card miniatures.
- **Stats & analytics**: preflop/postflop/sizing/tournament stat modules, leak detector, player profiler.
- **Databases**: SQLite (default), PostgreSQL, MySQL/MariaDB — configurable from the GUI, with a cross-backend migration engine.
- **Localized**: 14 locale catalogues ship with the app; switch at runtime from *View → Language*.
- **PySide6 Desktop GUI**: The graphical interface has been completely ported to PySide6.
- **Self-Contained Platform Detection**: Window detection and geometry calculations are fully integrated for Linux, macOS, and Windows.

## 🔎 Advanced Poker Analytics

Beyond the classic reports, fpdb-3 answers poker questions about your own
database — without writing SQL, and without having to know which statistic to
ask for.

### Start from the spot

**Choose a spot → compare with the field → look at the picture → open the
hands.**

The **Study Explorer** names poker situations, not metrics. Pick the one you
want to work on and fpdb runs the seven or eight readings of it that are worth
having, all over the same population.

![The Study Explorer landing page](docs/images/study-explorer-landing.png)

**Don't know which spot?** *Biggest Differences vs Field* compares every
curated study panel and ranks the spots where your frequencies differ most from
the people you actually play. It is a review queue, not a verdict — see
[Reading differences responsibly](docs/reading-differences.md).

![Biggest Differences vs Field](docs/images/study-differences.png)

**Compare.** Every study opens in Hero vs Field: each panel answers once over
your decisions and once over everyone else's, from the same query with the
population identity flipped, with the gap and both samples beside it.

![A single-raised-pot study overview](docs/images/study-srp-overview.png)

**Visualize.** Sizing distributions, position matrices, board-texture heatmaps,
the 13×13 range grid, hand-strength composition, realized and EV-adjusted
profit — each a tab of the same study. Clicking a bar, a cell or a texture adds
a visible, removable cross-filter that narrows every panel and both sides at
once.

![A board texture heatmap](docs/images/study-board-heatmap.png)

**Inspect the hands.** Under every panel, the hands behind the number, with
your population, your actions, the field's population and the field's actions
kept apart rather than merged into one ambiguous list. Double-click one to open
the replayer.

![The source hands pane](docs/images/study-source-hands.png)

Shipped study packs: **No-limit Hold'em 6-max**, **Pot-Limit Omaha 6-max** and
**tournaments** (organised around effective stack depth rather than treating a
tournament hand as a cash hand with one more filter).

→ [Study Explorer quick start](docs/study-explorer-quick-start.md) — the whole
workflow in five minutes, on invented data.

### Custom / Advanced Research

When no study asks your question, the **Research Browser** is the power-user
path: one screen for building a query in poker words, reading the answer and
inspecting the hands behind it.

![The Research Browser answering a grouped question](docs/images/research-table.png)

**Ask in poker words.** *Population* (who), *situation* (the spot), *metric*
(how often / how much) and *breakdown* (how it is split) are selected from poker
labels, and a plain-language sentence restates the query before it runs. A
**beginner** view offers the common controls; **expert** reveals the rest.

**A built-in library of 40+ presets** covers what players actually ask:

- **Preflop** — RFI, VPIP and PFR by position, 3-bet and 4-bet rates, blind
  defence versus a button open, squeeze opportunities, open and 3-bet sizing.
- **Postflop** — c-bet frequency and size, fold-versus-c-bet by size, delayed
  c-bets, turn probes, barrels, river overbets, check-raises.
- **Pot type** — c-betting and defence in 3-bet pots, aggression in 4-bet pots,
  first bet in a limped pot.
- **Board** — how suit structure, pairing and connectivity change the c-bet rate.
- **Range** — the 13×13 grid of what hero and opponents actually hold, and the
  **postflop hand-strength composition** (air / pair / set / draw) behind a bet.
- **Population** — the pool's baseline, so your numbers have something to sit
  beside.
- **Profit** — **realized profit** and the separate **EV-adjusted (all-in EV)**
  result, per decision and by pot type.

![The 13x13 range grid](docs/images/research-range.png)

**A workbench, not one table.** Summary, Table, Frequencies, Sizing, Position,
Board, Range, Hand Strength, Profit and Hands are tabs of one screen; every view
keeps the denominator and numerator beside the value and names its sample size.
Double-clicking a hand opens it in the replayer.

### Reference HUDs

Three `.fpdbhud` packages ship ready to import (**Preferences → HUD → Import**):

- **Basic** — the eight numbers that answer "who am I playing against".
- **Advanced** — the same small grid over fpdb's hierarchical popups: preflop,
  single-raised pot, 3-bet pot, 4-bet pot, one click deep.
- **Dynamic** — context-aware panels that change with the situation: preflop,
  facing a c-bet, 3-bet pots, short stacks, sizing thresholds. Its rules are
  scoped to the Dynamic profile, so other profiles keep their current layout.
  Panel titles and compact stat headings are editable in the `.fpdbhud` package.

![A compact dynamic HUD panel for a single-raised pot](docs/images/reference-huds/dynamic-srp-cbet-ip.png)

For multi-tabling, set `display_label` on a `<stat>` to use a short visible
heading while retaining the longer `tip` as its explanation. The profile's
`title_font_scale` and `heading_font_scale` control title and heading sizes. See
the [Advanced HUD guide](docs/hud-advanced-guide.md#tune-dynamic-panel-labels-in-a-package)
for the XML example and editing notes.

![The dynamic panel rule editor and its preview](docs/images/hud-preferences-dynamic-panels.png)

### Documentation

User guides (task-first, poker vocabulary) and the developer references beside
them:

| Guide | For |
| --- | --- |
| [What fpdb does while you play](docs/fair-play.md) | what runs at the table, what only runs afterwards, and what rooms say about it |
| [Hand review](docs/hand-review.md) | mark a hand from the HUD, find it, replay and annotate it, review it; what is certified and what is not |
| [The look of the replayer's table](docs/replayer-table-skins.md) | choose a table skin, go back to the built-in table, and which setting wins |
| [Hand-review annotations](docs/hand-review-annotations.md) | local favorites, notes, review status, tags, and portable backup archives |
| [Moving from PokerTracker 4 or Holdem Manager 3](docs/migrate-from-pt4-hm3.md) | bring your hand history over: where the files are, the import wizard, what comes next |
| [Study Explorer quick start](docs/study-explorer-quick-start.md) | spot → compare → visualize → hands, in five minutes |
| [Reading differences responsibly](docs/reading-differences.md) | what a Hero-vs-Field gap is, and is not |
| [Reading the visualizations](docs/study-visualizations.md) | sizing, matrices, heatmaps, range grid, strength, EV |
| [Research for Omaha](docs/research-omaha.md) | the PLO study pack and what four cards change |
| [PLO river population studies](docs/plo-river-studies.md) | river studies by exact action line, with the blockers of the bettor |
| [Research for tournaments](docs/research-tournaments.md) | the MTT pack, stack-depth bands, what fpdb cannot know |
| [Research Browser in five minutes](docs/research-quick-start.md) | the power-user path: building a query by hand |
| [Research export](docs/research-export.md) | opt-in, privacy-preserving, versioned aggregate exports for offline research |
| [Preflop opportunities export](docs/research-preflop-opportunities.md) | exact observed preflop decisions of a filtered population, with coverage counts, under the pinned v1 review contract -- opt-in, local, anonymized by default |
| [Longitudinal windows](docs/research-longitudinal.md) | descriptive performance over fixed windows and along the series: bb/100, EV coverage, stake exposure, uncertainty, dated stake transitions, session quotes, versioned privacy-preserving export, consented paired comparison, read-only Study Explorer panel -- no causal claims |
| [Analytics concepts](docs/analytics-concepts.md) | opportunity, sample, SPR, pot type, realized vs EV |
| [Advanced HUD guide](docs/hud-advanced-guide.md) | the reference packages and popups |
| [Dynamic HUD guide](docs/hud-dynamic-guide.md) | panels, thresholds, what is truly live |
| [What the HUD does in each room](docs/hud-room-compatibility.md) | static, positional and dynamic HUD, room by room |
| [Reference HUD design system](docs/hud-design-system.md) | what each colour means, samples, panel titles |
| [Drawing a skin for the replayer](docs/replay-skins.md) | for artists: the SVG files, the Inkscape export, the check that says what to repair, and how to see it on a hand |
| [Certifying the replayer's tables](docs/replayer-visual-certification.md) | which hands, sizes and skins were looked at, what passes, what fails, and how to draw the pictures again |
| [Screenshots](docs/screenshots.md) | what each picture shows and how to regenerate it |
| [research-browser.md](docs/research-browser.md), [query-engine.md](docs/query-engine.md), [dynamic-panels.md](docs/dynamic-panels.md), [stat-definitions.md](docs/stat-definitions.md), [icm.md](docs/icm.md) | implementation reference |
| [Tiramisu, a launcher for two copies](docs/tiramisu-launcher.md) | open a release and a development copy, alone or side by side, without sharing their data |

Every screenshot above is generated from a **deterministic demo workspace** of
invented players — no private hand history is ever needed (see [Demo mode](#demo-mode)):

```sh
python tools/make_demo_workspace.py
python tools/capture_wiki_screenshots.py --config ~/fpdb-demo/HUD_config.xml --out docs/images
```

## 📦 Prebuilt downloads

Standalone builds for macOS (Apple Silicon), Windows x64 and Linux x64 are attached to every
[release](https://github.com/jejellyroll-fr/fpdb-3/releases/latest). They bundle their own Python
runtime — no install step. On macOS, read [docs/macos-gatekeeper.md](docs/macos-gatekeeper.md) first:
release artifacts are Developer ID signed and notarized only when the repository's macOS release
credentials are configured; otherwise the workflow publishes an ad-hoc artifact with the limitations
described there.

Running from source on a Mac instead (an Intel Mac, or to follow `development`)? `./install_macos.sh`
sets it up in one step: see [docs/macos-install.md](docs/macos-install.md).

### Update notice

On first start fpdb asks whether it may check for new releases. If you agree, it checks at most once a
day and shows a line in the status bar when a newer release is out. The line links to the release notes
and to the archive built like yours (same packager, OS and architecture). *Help ▸ Check for updates*
checks right away, whatever the setting.

What the check does, and does not do:

- It sends a single anonymous `GET` to `api.github.com/repos/jejellyroll-fr/fpdb-3/releases/latest`
  from a background thread, so startup never waits on it.
- It sends no identifier, no cookie and nothing about you or your hands. fpdb has no telemetry.
- It never downloads or installs anything. Replacing the build stays your decision.
- When you are offline, rate-limited or behind a proxy that blocks GitHub, nothing is shown.
- The setting is `check_for_updates` on `<general>` in `HUD_config.xml`, editable in
  *File ▸ Preferences*. Pre-releases are only announced with `update_prereleases="True"`.
- The time of the last automatic check is kept in `update_check.json`, next to `HUD_config.xml`.

## 🌍 Help translate fpdb

fpdb speaks 14 languages, most of them only partly: *View ▸ Language* shows how much of the
interface each one covers. Translations live in `locale/fpdb-<language>.po`, one file per
language, kept in step with the source through `locale/fpdb.pot`.

To translate:

1. Open your language's `.po` file in [Poedit](https://poedit.net/) (or any gettext editor) and
   fill in the empty entries. An entry marked *fuzzy* is a guess from a similar string: check it,
   then clear the mark — fpdb does not show fuzzy translations.
2. Check your work with `python tools/update_pot.py --check`, which also prints each language's
   completion (it needs GNU gettext: `brew install gettext` or `apt install gettext`).
3. Open a pull request against `development`.

Developers who add or change a translatable string run `python tools/update_pot.py --merge`; CI
fails when the template or a catalogue lags the source.

## 🔗 Related projects

- [poker-eval](https://github.com/jejellyroll-fr/poker-eval) — the C hand evaluator behind fpdb's
  equity calculations, used through its `pypoker-eval` binding (see
  [Native equity engine](#native-equity-engine)).
- [PreflopAdvisor](https://github.com/jejellyroll-fr/PreflopAdvisor) — reads PLO and PLO8 Monker
  preflop simulations. fpdb sends a replayed hand to it for a solver review.
- [fpdb-3-packs](https://github.com/jejellyroll-fr/fpdb-3-packs) — the gallery of HUD packages and
  stat packs that *Tools ▸ Get packs* installs from. Share yours there.
- [PokerKit](https://github.com/uoftcprg/pokerkit) — defines the PHH hand-history format fpdb
  imports, and is the reference fpdb follows for PHH betting rules.
- [FPDB on SourceForge](https://sourceforge.net/projects/fpdb/) — the original Free Poker Database,
  which fpdb-3 continues.

## Credits

FPDB-3 continues the original FPDB project, whose history predates the Python
3 migration. The complete historical contributor list is preserved in
[`contributors.txt`](contributors.txt), including project administration,
code, documentation, translations, testing and community support.

The Python 3 continuation is credited to MegaphoneJon and ChazDazzle, with
contributions from Bruno Duyé, Carl Gherardi and Samuele Fiorin (`sf-87`),
and current maintenance, release and documentation work by jejellyroll-fr.

Several features come from the fork of Gabriel Alves de Lisboa
([`thecrawler1`](https://github.com/thecrawler1/fpdb-3)): the replayer's
amounts in big blinds, its action history and its decision metrics (SPR, bet
sizing, MDF, fold equity), the results calendar, and the Hand Viewer's bounded
cache, hand-number search and faster profit curves. The decision metrics
module is contributed as written in the fork; the others were rewritten on
fpdb-3 from that work. The TheCrawler Dark and TheCrawler Light themes follow
the colour system Gabriel designed and documented there
([`docs/COLOR_SYSTEM.md`](https://github.com/thecrawler1/fpdb-3/blob/personal/docs/COLOR_SYSTEM.md)).

### Existing clones after a history rewrite

If you cloned the repository before a history rewrite, do not pull directly
into the old branch. First preserve any local work, then realign the clone to
the remote branch. This keeps a recoverable pointer to your previous state:

```sh
git stash push -u -m "before fpdb history sync"
git fetch origin
git branch backup/before-fpdb-history-sync
git switch main
git reset --hard origin/main
git switch development
git reset --hard origin/development
```

Use the backup branch to recover local commits and `git stash pop` to restore
uncommitted work if needed. The `reset --hard` commands discard uncommitted
changes on the two local branches, which is why the stash command comes first.

The available packagers depend on the platform:

- macOS ships only `fpdb-pyoxidizer-macos-arm64`. Keeping a single signed app
  identity is required for reliable Screen Recording and Accessibility grants.
- Linux ships both the PyOxidizer single-interpreter build and the PyInstaller
  directory distribution.
- Windows ships only the PyInstaller directory distribution. The PyOxidizer
  bundle was dropped with the move to CPython 3.11 (#457): that Windows archive
  cannot be embedded. HUD timing does not depend on the packager anyway -- how
  fast a Fast-Fold HUD fills in is decided by whether the client's chairs can be
  read from the table window (see `fpdb_3_legacy/winamax_ax_seats.py`).

## 🔧 Requirements

- Source installation: Python 3.11.5+ (3.13 recommended).
- PyOxidizer binaries: no system Python is required; they embed CPython
  3.11.10, the newest PyOxidizer 0.24 can link (see `pyoxidizer.bzl`).
- Before a local PyOxidizer build, prepare the integrity-checked evaluator wheel
  with `uv run --no-project --python 3.11 python tools/install_ci_dependencies.py --download-wheel-dir build/poker-eval-wheel`.
- OS: Linux, Windows, macOS
- HUD: X11 (Linux), native window support (Windows/macOS)
- A C compiler and CMake — the equity engine is a native extension built at install time (see below)

## ⚙️ Install

From the repository root:

```bash
# venv + editable install with test extras (macOS/Linux)
python3 -m venv .venv
source .venv/bin/activate
pip install -e .[test]

# or with uv (faster)
uv pip install -e .[test]
```

On macOS, `./install_macos.sh` does all of this in one step — Homebrew Python 3.13 and CMake,
the virtual environment (an existing `.venv`, uv-made included, is reused), the native equity
engine and a Finder launcher. See [docs/macos-install.md](docs/macos-install.md). The script comes
from [thegreatgabbsy](https://github.com/thegreatgabbsy)'s fork.

On Windows PowerShell, create and activate the environment with
`py -3 -m venv .venv` and `.venv\Scripts\Activate.ps1`, then run the same
`pip install` command.

Platform/feature extras: `.[linux]`, `.[windows]`, `.[macos]`, `.[postgresql]`, `.[mysql]`.

### Native equity engine

Equity calculations (AoF analyses, hand replayer EV) use the
[pypoker-eval](https://github.com/jejellyroll-fr/poker-eval) C extension. It is a **required**
dependency, pinned in `pyproject.toml`, and pip builds it from source during the install above — which is
why a C compiler and CMake are needed. See [docs/EQUITY_ENGINE.md](docs/EQUITY_ENGINE.md).

## ▶️ Run

```bash
# Full launcher (console script — runs fpdb_3_legacy/legacy_launcher.py)
uv run fpdb_3_legacy

# Desktop GUI directly
python fpdb_3_legacy/fpdb.pyw

# HUD process
python fpdb_3_legacy/HUD_main.pyw
```

### Demo mode

Want to see what fpdb does without importing a single real hand? One command
builds a **demo workspace** of invented players, hands and statistics in
`~/fpdb-demo`, with its own database and its own `HUD_config.xml`:

```bash
python tools/make_demo_workspace.py                  # build ~/fpdb-demo (about a minute)
python fpdb_3_legacy/fpdb.pyw -c ~/fpdb-demo/HUD_config.xml
```

Your own configuration and your own database are never read or written. The
build is deterministic (same seed, same hands, same statistics), so it is also
what the screenshots in this README are taken from. It covers:

| Corpus | What it contains |
| --- | --- |
| Hold'em cash | 6-max No Limit ring games, twelve invented playing styles, 120 days of sessions |
| Tournaments | PokerStars sit-and-gos and multi-table tournaments, with summaries, places and prizes |
| Lottery sit-and-gos | Winamax Expresso (3-max, prize pool a multiple of the buy-in) |
| Omaha and mixed games | Omaha, Omaha Hi/Lo, `Mixed NLH/PLO` and `Mixed Omaha H/L` rotations, cash and tournaments |
| HORSE, HOSE and 8-Game | Stud, Razz, Stud Hi/Lo, 2-7 Triple Draw and the flop games, rotating: cash, sit-and-gos and tournaments |

Useful options:

```bash
python tools/make_demo_workspace.py --hands 8000 --out /tmp/fpdb-demo   # more hands, other folder
python tools/make_demo_workspace.py --seed 7                            # another, equally reproducible, set
python tools/make_demo_workspace.py --generate-only                     # write the hand files, skip the import
```

Three reference HUD configurations are generated next to it
(`HUD_config.xml` Basic, `HUD_config.advanced.xml`, `HUD_config.dynamic.xml`);
launch with the one you want to look at. The workspace's own `README.md` lists
what to open first.

### macOS prebuilt builds

For an ad-hoc build (including a release built without the optional signing secrets), Gatekeeper
assesses the `fpdb.app` bundle as a unit, but the app is not notarized and its privacy identity is
not stable across builds. Move the bundle out of `~/Downloads` and clear the quarantine attribute:

```bash
mv ~/Downloads/fpdb.app /Applications/
xattr -dr com.apple.quarantine /Applications/fpdb.app
```

Extracting the archive with `tar` rather than Finder avoids the quarantine flag in the first place.
Full explanation in [docs/macos-gatekeeper.md](docs/macos-gatekeeper.md).

The 3.7.0 release also hardens the fast-fold HUD lifecycle: only one renderer may own a table,
stale overlays are removed, and the HUD reports the process holding the interlock when a second
instance is refused.

### Linux / Wayland

```bash
./fpdb-xwayland.sh        # from repo root
# or: export FPDB_FORCE_X11=1
```

### Profiling

Profiling is off by default. To record a session, set `FPDB_PROFILE=1`; fpdb
then writes a `.prof` and a readable summary to `~/fpdb_profiles` on exit.

```bash
FPDB_PROFILE=1 python fpdb_3_legacy/fpdb.pyw
```

## 🧪 Tests

See [Campaign coordination](docs/campaign-coordination.md) before starting or merging a campaign PR.

From the repository root:

```bash
make test                 # main suite (excludes GUI)
make test-all             # incl. GUI (using run_tests.sh)
uv run pytest -k "stats"  # pattern
make lint && make format
```

Parser behaviour is locked by a golden-master corpus (`tests/fixtures/`) with per-hand invariant
checks. Adding a hand-history fixture under `tests/fixtures/hands/<room>/` also requires an entry in
`tests/fixtures/hands/live_parser_snapshots.json` — `test_live_parser_regression.py` globs each room
directory and fails on any file the manifest does not cover.

## 🗂 Layout (selected)

```
fpdb_3_legacy/
├── *ToFpdb.py            # one parser per poker room
├── iPoker/               # iPoker parser split into mixins
├── Hand.py, Database.py  # core hand model + DB layer
├── Hud.py, HUD_main.pyw  # HUD overlay
├── AutoNotes*.py         # auto-note rules engine
├── *_capture*.py         # SwC / iPoker live capture
├── fpdb.pyw              # desktop GUI entry point
└── legacy_launcher.py    # `fpdb_3_legacy` console script
fpdb/
└── infrastructure/platform/  # platform window and geometry detection
locale/                   # gettext .po catalogues (14 locales)
tests/fixtures/           # golden-master hand-history corpus
docs/                     # equity engine, macOS Gatekeeper, SwC capture, issue reporting
```

## 📄 License

AGPL v3 — see [LICENSE](LICENSE).
