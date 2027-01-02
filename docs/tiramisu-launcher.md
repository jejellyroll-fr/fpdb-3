# Tiramisu, a launcher for two copies of fpdb

Tiramisu opens a released fpdb, a development copy, or both at once, and says before the
click which build opens and which data it will change. It is for testing: fpdb does not
need it, and starts exactly as before without it.

The idea, the name and the first version, a portable launcher for Windows, are by
**Beezus Fuffoon**.

![The launcher, with a release in Copy A and a development copy in Copy B](images/tiramisu-launcher.png)

## Start it

From a source copy of fpdb, on any system:

```bash
uv run python -m fpdb_3_legacy.tiramisu
```

It looks for copies of fpdb beside its own folder and one level below. Use **Choose the
folder…** for any other: an unpacked release, `fpdb.app`, a git checkout, or the folder of
a development ZIP. A source copy also needs its Python packages: run `uv sync` in it once,
or point **Choose its Python…** at a Python that has them.

The window has two places, **Copy A** and **Copy B**. The list at the top of each offers
every copy the launcher knows, so you can compare a release with a development copy, two
releases, two checkouts, or the same copy with itself. A copy is read again when you choose
it and just before it opens: if it changed in between, it does not open and the window
shows what it is now. Choosing another copy, from the list or with **Choose the folder…**, also
moves that side to its test profile, so that a build never opens on your own data because the
one before it did. So does finding a lost copy in another folder, or a development build where
there was a release. A release upgraded in its folder, or a checkout with new commits, keeps
your choice.

| Key | Does |
| --- | --- |
| `1` | opens Copy A |
| `2` | opens Copy B |
| `3` | opens both, each in its own test profile |
| `4` | checks the folders |
| `5` | turns the check at the start on or off |
| `6` | looks for new versions |
| `7` | turns the look at the start on or off |
| `8`, `Esc` | closes the launcher; the copies it opened stay open |

## Find a copy among many

**System Build Manager** opens a list of the source copies and one of the packaged releases,
with the state of each and whether it is Copy A or Copy B. It opens below the two copies,
which keep their size: in a small window, scroll up to go back to them. Closed, it leaves the
window as it was; the launcher remembers which you prefer.

![The System Build Manager, with three source copies and two releases](images/tiramisu-build-manager.png)

- **Add folder…** adds a folder to look in, up to 64. **Rescan nearby and added folders**
  reads them again and can be cancelled: what was known before stays.
- **Use for Copy A** and **Use for Copy B** choose the selected copy. Nothing opens, and a
  copy that is running keeps its place until you close it.
- **Relink missing installation…** looks for a copy whose folder moved, beside where it was
  first, and asks before it uses what it finds.

## What it says about a copy

The check reads files and never runs what it finds. The version comes from what the build
wrote about itself, or from git, never from a folder's name or a date.

| It shows | It means |
| --- | --- |
| `3.12.0` | a release |
| `3.12.0 DEV (574e7de)` | a build or a checkout between two releases, at that commit |
| `3.11.1 PACKAGED` | a packaged build that did not record its commit |
| `3.11.1 SOURCE, commit unknown` | a source ZIP: the version it declares, with no commit to compare |

`✗` is a problem, with its repair. `?` is something the files do not say: it does not stop
the launch.

## Your data, or a test profile

A virtual environment separates packages, not data: two copies started side by side open
the same settings and the same database. So each copy is started in one of two ways.

- **My normal fpdb data** is what double-clicking fpdb does. It reads and changes your own
  database and settings.
- **A test profile** is a folder of its own for settings, database, logs, temporary files
  and the user folder the copy sees. It starts empty. Your settings, your hands and your
  database password are never copied into it. Auto import and the HUD stay off until you
  start them in that copy.

**Open both** always uses two test profiles. Both are checked before either starts, and
the launch is refused, with the reason, when:

- a profile's settings, or the `HUD_config.xml.example` a copy makes the first ones from, lead
  outside it: a database given by path, a relative path, a PostgreSQL or MySQL server, a link to
  another folder;
- a profile is already in use;
- a build cannot keep its data in a profile. **fpdb 3.11.1 and earlier cannot**: they open
  alone, on your normal data.

Closing one copy leaves the other open. The launcher never ends an fpdb it started: close
it from its own window, which is the one that knows about unsaved work.

Use auto import and the HUD in **one copy at a time**. The HUD listens on one fixed port of
the computer, which two copies cannot share: the second HUD would not start, or would get
the hands of the first. On Windows, the lock fpdb takes around an import is probably shared
by the whole computer too, so that two imports would take turns.

## New versions

**Look for new versions** sends two anonymous requests to GitHub: the latest release, and
the commit at the tip of `development`. Nothing about your copies is in them. Nothing is
downloaded or installed: the two buttons open the project's pages. The look at the start is
off until you turn it on, is made at most once a day, and is separate from fpdb's own.

A checkout is compared with `development` through the history git already has, so it can be
behind, ahead, or both. A source ZIP has no commit to compare: the tip is shown, and the
comparison stays unknown. It stays unknown too when git cannot order two
commits: a different commit is not an older one. Without a network, everything else works.

## Work on a table skin

**Table skin workshop…** is for the artist of a replayer skin. Choose the folder that holds
the SVG files, then **Check and draw**:

![The workshop, with a synthetic skin beside the built-in table](images/tiramisu-workshop.png)

The report says which layers are used, which are missing and what to fix, with the wording
and the rules of [the skin guide](replay-skins.md). The picture shows the same invented
hand twice, at the same step and size, so that only the artwork differs. Compare with the
built-in table, or with another folder: the version before a correction. The files are read
again each time, and never written.

**Save the comparison…** keeps the picture and, beside it, a `.json` with the hand, the
size, the colours, the build that drew it and a fingerprint of each layer. No path is in it.

**Open fpdb with this skin** opens the real replayer, in a test profile of its own. That
profile has no hands at first: **Add invented hands** makes some, with fpdb's demo
generator. After changing an SVG, reopen the replayer window to see it. The skin goes to
that one fpdb only: your settings and your own fpdb keep the table they have.

Checking, drawing and inventing hands need a source copy that has the skin check. A
packaged build can still be opened with a skin when it knows table skins.

## Where it keeps things

| System | Folder |
| --- | --- |
| Windows | `%LOCALAPPDATA%\fpdb-tiramisu` |
| macOS | `~/Library/Application Support/fpdb-tiramisu` |
| Linux | `$XDG_DATA_HOME/fpdb-tiramisu`, usually `~/.local/share/fpdb-tiramisu` |

It holds `launcher.json` (your choices), `updates.json` (GitHub's last answer), `profiles/`
and `logs/` (what each copy printed the last time), and `workshop/` (the last comparison drawn). Nothing is written beside the launcher, which can sit in a read-only
folder. Set `FPDB_TIRAMISU_HOME` to use another one.

**Empty the test profiles…** deletes the profiles and nothing else. To remove the launcher,
delete its folder above; your fpdb data is not in it.

## Make a program of it

The launcher can be packaged, so that it needs no Python of its own. Build it on the system
it is for, from a source copy:

```bash
uv sync --extra build
uv run python -m PyInstaller --noconfirm --onedir --windowed --name Tiramisu --paths . fpdb_3_legacy/tiramisu/__main__.py
```

The result is the folder `dist/Tiramisu` (and `dist/Tiramisu.app` on macOS). Move it where
you like, whole. A development copy still needs its own Python and packages. fpdb's
releases do not include the launcher.

## What has been tried

| System | What | Result |
| --- | --- | --- |
| macOS 27, Apple silicon | two source copies side by side, in two test profiles | each kept to its own database and logs; the user's folder did not change |
| macOS 27, Apple silicon | the packaged fpdb 3.11.1, alone | opens on the normal data; refused in a test profile |
| macOS 27, Apple silicon | the launcher packaged, moved to a read-only folder with a non-ASCII name | starts; writes nothing beside itself |
| macOS 27, Apple silicon | the skin workshop, with synthetic layers | checks, draws, and opens fpdb with the skin |
| Windows | | not tried yet |
| Linux | | not tried yet |
| Any | two packaged builds side by side | not tried: no release after 3.11.1 exists yet |

These runs had no screen (Qt's offscreen mode). The automated tests cover Unicode, spaces,
moved and missing folders, a crash, a double click and a failed start; those that start a
process are skipped on Windows.

## When a copy does not open

| It says | Do |
| --- | --- |
| The folder is not there any more | **Find where it went…**, or choose it again |
| No Python environment in the folder | run `uv sync` in that folder |
| Its environment points to a Python that is gone | the same: an environment does not survive its Python being removed |
| This build is for another operating system | download the archive for yours |
| Ended with an error | open the file it names: it holds what fpdb printed |

## Ask for help

**Report for support…** shows a text you can read, then copy or save. It is never sent.
It holds no path, name, hand, setting or log, so it can go on Discord or in an issue:

```text
fpdb Tiramisu launcher report
It holds no path, name, hand, setting or log.

launcher: fpdb 3.11.1
system: Windows 11, AMD64
Python: 3.12.4

[release]
kind: packaged build
version: 3.11.1
channel: packaged
commit: unknown
can use a test profile: no
can draw table skins: no
last start: running
data: normal fpdb data

[development]
kind: source copy
version: 3.11.1
channel: source
commit: unknown
can use a test profile: yes
can draw table skins: yes
Python: found
unknown: Source without git: the version it declares is known, its exact revision is not.
last start: failed, exit code 1
data: test profile
profile isolated: yes
Python error: ModuleNotFoundError
```
## Native archive trash verification · #1473

The opt-in test moves a synthetic reviewed archive through the macOS system
trash using Qt, then restores that same file from the path returned by Qt.
It checks the bytes and removal of the private staging directory. The test
touches only its own synthetic archive.

```sh
FPDB_TEST_NATIVE_TRASH=1 QT_QPA_PLATFORM=cocoa python -m pytest -q -o addopts= \
  tests/qt/test_tiramisu_archive_dialog.py
```

The macOS Cocoa run passed with 57 tests across the archive dialog, planning,
installation and publication suites. That run did not cover Windows or Linux.
Finder's automatic Put Back action was not
tested. Qt receives the staged path, so its original-location metadata may
refer to the staging directory.

On Linux ARM64, the archive dialog suite also passes with the native trash
operation enabled using an isolated `XDG_DATA_HOME`. The run used PySide6
6.12.1 in a network-disabled Debian container and passed 14 tests. The test
checks the returned trash path, original bytes and staging cleanup. A desktop
file manager's restore action and Windows remain unverified.

```sh
FPDB_TEST_NATIVE_TRASH=1 QT_QPA_PLATFORM=offscreen python -m pytest -q -o addopts= \
  tests/qt/test_tiramisu_archive_dialog.py
```
