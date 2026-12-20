# Tiramisu, a launcher for two copies of fpdb

Tiramisu opens a released fpdb, a development copy, or both at once, and says before the
click which build opens and which data it will change. It is for testing: fpdb does not
need it, and starts exactly as before without it.

The idea, the name and the first version, a portable launcher for Windows, are by
**Beezus Fuffoon**.

![The launcher, with a release and a development copy](images/tiramisu-launcher.png)

## Start it

From a source copy of fpdb, on any system:

```bash
uv run python -m fpdb_3_legacy.tiramisu
```

It looks for copies of fpdb beside its own folder and one level below. Use **Choose the
folder…** for any other: an unpacked release, `fpdb.app`, a git checkout, or the folder of
a development ZIP. A source copy also needs its Python packages: run `uv sync` in it once,
or point **Choose its Python…** at a Python that has them.

| Key | Does |
| --- | --- |
| `1` | opens the release |
| `2` | opens the development copy |
| `3` | opens both, each in its own test profile |
| `4` | checks the folders |
| `5` | turns the check at the start on or off |
| `8`, `Esc` | closes the launcher; the copies it opened stay open |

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

## Where it keeps things

| System | Folder |
| --- | --- |
| Windows | `%LOCALAPPDATA%\fpdb-tiramisu` |
| macOS | `~/Library/Application Support/fpdb-tiramisu` |
| Linux | `$XDG_DATA_HOME/fpdb-tiramisu`, usually `~/.local/share/fpdb-tiramisu` |

It holds `launcher.json` (your choices), `profiles/` and `logs/` (what each copy printed
the last time). Nothing is written beside the launcher, which can sit in a read-only
folder. Set `FPDB_TIRAMISU_HOME` to use another one.

**Empty the test profiles…** deletes the profiles and nothing else. To remove the launcher,
delete its folder above; your fpdb data is not in it.

## When a copy does not open

| It says | Do |
| --- | --- |
| The folder is not there any more | **Find where it went…**, or choose it again |
| No Python environment in the folder | run `uv sync` in that folder |
| Its environment points to a Python that is gone | the same: an environment does not survive its Python being removed |
| This build is for another operating system | download the archive for yours |
| Ended with an error | open the file it names: it holds what fpdb printed |
