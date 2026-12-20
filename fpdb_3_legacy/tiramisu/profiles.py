"""Test profiles, and the proof that two copies of fpdb will not meet (#1359).

A virtual environment separates packages, not data. Two copies started side by side
open the same settings, the same database and the same logs unless each is told
otherwise. A *test profile* is a folder that holds all of it:

* ``data``  -- ``FPDB_DATA_DIR``: settings, database, logs;
* ``home``  -- the user folder the copy is given. Several parts of fpdb write under the
  home folder whatever ``FPDB_DATA_DIR`` says (themes, failed hands, HUD positions), and
  looking for poker rooms starts there too, so an empty one also means no room found;
* ``temp``  -- temporary files, where fpdb keeps its instance locks.

A profile starts empty and nothing is ever copied into it: no settings, no database, no
password. It is refused, before anything starts, when its settings lead outside it: a
database given by path, a PostgreSQL or MySQL server, an alias that resolves elsewhere.
"""

from __future__ import annotations

import contextlib
import json
import os
import shutil
import sys
import uuid
from collections.abc import Iterable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import IO, Any

import psutil
from defusedxml import ElementTree as SafeElementTree
from defusedxml.common import DefusedXmlException
from defusedxml.ElementTree import ParseError

HOME_ENV = "FPDB_TIRAMISU_HOME"
CONFIG_NAME = "HUD_config.xml"
_MARKER = "tiramisu-profile.json"
_LOCK = "in-use.json"

#: Variables that would lead a test copy back to the user's data, packages or databases.
_DROPPED_PREFIXES = ("FPDB_", "PG", "MYSQL_", "PYTHON", "XDG_CONFIG", "XDG_DATA_HOME", "XDG_CACHE", "XDG_STATE")
_DROPPED = frozenset({"VIRTUAL_ENV", "__PYVENV_LAUNCHER__", "HOMEDRIVE", "HOMEPATH", "ONEDRIVE"})

#: The settings that name a folder fpdb writes to: element, attribute, what to call it.
_WRITABLE_SETTINGS = (
    ("import", "ResultsDirectory", "results"),
    ("import", "hhBulkPath", "bulk import"),
    ("general", "backup_dir", "backups"),
)


class ProfileError(RuntimeError):
    """A profile cannot be used; the message says why, in words for the user."""


def launcher_home(environ: Mapping[str, str] | None = None) -> Path:
    """Where the launcher keeps its settings, its logs and the test profiles.

    Never beside the program, which may be read-only, and never inside fpdb's own folder.
    """
    env = os.environ if environ is None else environ
    if env.get(HOME_ENV):
        return Path(os.path.abspath(os.path.expanduser(env[HOME_ENV])))
    home = Path(env.get("USERPROFILE" if sys.platform == "win32" else "HOME") or os.path.expanduser("~"))
    if sys.platform == "win32":
        base = Path(env.get("LOCALAPPDATA") or home / "AppData" / "Local")
    elif sys.platform == "darwin":
        base = home / "Library" / "Application Support"
    else:
        base = Path(env.get("XDG_DATA_HOME") or home / ".local" / "share")
    return base / "fpdb-tiramisu"


def normal_data_dir(honours_override: bool | None, environ: Mapping[str, str] | None = None) -> Path:
    """Where a copy started normally keeps its data, as ``Configuration`` decides it."""
    env = os.environ if environ is None else environ
    override = env.get("FPDB_DATA_DIR", "").strip()
    if override and honours_override:
        return Path(os.path.abspath(os.path.expanduser(override)))
    if sys.platform == "win32":
        return Path(env.get("APPDATA") or os.path.expanduser("~")) / "fpdb"
    return Path(env.get("HOME") or os.path.expanduser("~")) / ".fpdb"


# -- one profile -----------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Profile:
    """A folder that holds everything one copy of fpdb writes."""

    name: str
    root: Path

    @property
    def data(self) -> Path:
        return self.root / "data"

    @property
    def home(self) -> Path:
        return self.root / "home"

    @property
    def temp(self) -> Path:
        return self.root / "temp"

    def create(self) -> None:
        """Make the folders. An existing folder that is not a profile is refused, not adopted."""
        if self.root.exists() and not (self.root / _MARKER).is_file() and any(self.root.iterdir()):
            raise ProfileError(f"The folder of test profile “{self.name}” holds something else.")
        try:
            for folder in (self.data, self.home, self.temp):
                folder.mkdir(parents=True, exist_ok=True)
            (self.root / _MARKER).write_text(json.dumps({"profile": self.name}), encoding="utf-8")
        except OSError as exc:
            raise ProfileError(f"Test profile “{self.name}” cannot be created: {exc.strerror}.") from exc

    def reset(self) -> None:
        """Delete the profile's content, when it is one of ours and nothing uses it."""
        if not self.root.exists():
            return
        if self.root.is_symlink() or not (self.root / _MARKER).is_file():
            raise ProfileError(f"The folder of test profile “{self.name}” was not made by this launcher.")
        with self._one_launcher():
            if self.holder() is not None:
                raise ProfileError(f"Test profile “{self.name}” is in use. Close its fpdb first.")
            shutil.rmtree(self.root)

    def environment(self, environ: Mapping[str, str] | None = None) -> dict[str, str]:
        """The environment of a child that keeps to this profile; the launcher's own is not touched."""
        source = dict(os.environ if environ is None else environ)
        child = {
            name: value
            for name, value in source.items()
            if name.upper() not in _DROPPED and not name.upper().startswith(_DROPPED_PREFIXES)
        }
        home, temp = str(self.home), str(self.temp)
        child["FPDB_DATA_DIR"] = str(self.data)
        child.update({"HOME": home, "TMPDIR": temp})
        if sys.platform == "win32":
            child.update({"USERPROFILE": home, "TEMP": temp, "TMP": temp})
            child["APPDATA"] = str(self.home / "AppData" / "Roaming")
            child["LOCALAPPDATA"] = str(self.home / "AppData" / "Local")
            for folder in (child["APPDATA"], child["LOCALAPPDATA"]):
                os.makedirs(folder, exist_ok=True)
        elif "DISPLAY" in source and "XAUTHORITY" not in source:
            # The display's password file is looked for in the home folder that just changed.
            authority = Path(source.get("HOME") or os.path.expanduser("~")) / ".Xauthority"
            if authority.is_file():
                child["XAUTHORITY"] = str(authority)
        return child

    # -- one fpdb at a time ------------------------------------------------------------------------------------

    def holder(self) -> int | None:
        """The process using the profile, or None. A note left by one that is gone does not count."""
        try:
            note = self._read_note()
            pid, started = int(note["pid"]), float(note["started"])
        except (OSError, ValueError, KeyError, TypeError):
            return None
        try:
            # A number is used again by the system: the start time tells the two apart.
            return pid if abs(psutil.Process(pid).create_time() - started) < 2 else None
        except psutil.NoSuchProcess:
            return None
        except psutil.Error:
            return pid

    @contextmanager
    def _one_launcher(self) -> Iterator[None]:
        """Let one launcher at a time read the note and act on it; the system frees this if the launcher dies.

        The file is beside the profile rather than in it, so that a reset can delete the folder.
        """
        path = self.root.with_name(f"{self.name}.lock")
        try:
            with open(path, "a+b") as guard:
                _hold(guard)
                yield
        except OSError as exc:
            raise ProfileError(f"Test profile “{self.name}” cannot be locked: {exc.strerror}.") from exc

    def lock(self) -> str:
        """Take the profile for this process, or say who has it; the claim returned is what frees it."""
        claim = uuid.uuid4().hex
        with self._one_launcher():
            if self.holder() is not None:
                raise ProfileError(f"Test profile “{self.name}” is already used by a running fpdb. Close it first.")
            # No holder: there is no note, or one that a crash left behind.
            self._write_note(os.getpid(), claim)
        return claim

    def hand_over(self, pid: int, claim: str) -> None:
        """Make the child the holder, so the lock outlives the launcher and dies with fpdb."""
        self._write_note(pid, claim)

    def _read_note(self) -> Any:
        return json.loads((self.root / _LOCK).read_text(encoding="utf-8"))

    def _write_note(self, pid: int, claim: str) -> None:
        """Say who has the profile, in one move: nobody reads half a note."""
        path = self.root / _LOCK
        draft = path.with_name(f"{_LOCK}.{uuid.uuid4().hex}")
        draft.write_text(json.dumps({**_process_note(pid), "claim": claim}), encoding="utf-8")
        os.replace(draft, path)

    def unlock(self, claim: str) -> None:
        """Free the profile, unless another launcher has taken it since our fpdb ended.

        A note that cannot be removed names a process that is gone, and blocks nobody.
        """
        with contextlib.suppress(ProfileError, ValueError), self._one_launcher():
            note = self._read_note()
            if isinstance(note, dict) and note.get("claim") == claim:
                (self.root / _LOCK).unlink(missing_ok=True)


def _hold(file: IO[bytes]) -> None:
    """Wait for the file to be ours alone; closing it, or dying, gives it back."""
    if sys.platform == "win32":
        import msvcrt

        file.seek(0)
        msvcrt.locking(file.fileno(), msvcrt.LK_LOCK, 1)
    else:
        import fcntl

        fcntl.flock(file, fcntl.LOCK_EX)


def _hold(file: IO[bytes]) -> None:
    """Wait for the file to be ours alone; closing it, or dying, gives it back."""
    if sys.platform == "win32":
        import msvcrt

        file.seek(0)
        msvcrt.locking(file.fileno(), msvcrt.LK_LOCK, 1)
    else:
        import fcntl

        fcntl.flock(file, fcntl.LOCK_EX)


def _process_note(pid: int) -> dict[str, Any]:
    try:
        started = psutil.Process(pid).create_time()
    except psutil.Error:
        started = 0.0
    return {"pid": pid, "started": started}


def profile(name: str, home: Path | None = None) -> Profile:
    """The test profile called ``name``, in the launcher's folder."""
    if not name or not all(character.isalnum() or character in "-_" for character in name):
        raise ValueError(f"not a profile name: {name!r}")
    return Profile(name, (home or launcher_home()) / "profiles" / name)


# -- what a copy would write -------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Targets:
    """Everything one copy writes to, resolved: folders and files, and a database server if any."""

    paths: dict[str, Path] = field(default_factory=dict)
    #: ``server://host:port/name`` of a database outside the disk, without user or password.
    server: str | None = None
    #: Why the settings could not be read; nothing may then be promised about them.
    unreadable: str | None = None
    #: Settings written as relative paths. fpdb opens them from its working folder, which is
    #: the program's and not the profile's: where they lead cannot be promised.
    relative: tuple[str, ...] = ()


def _canonical(path: str | Path) -> str:
    """One spelling for one place: links followed, case folded where the system folds it."""
    real = os.path.normcase(os.path.realpath(path))
    return real.casefold() if sys.platform == "darwin" else real


def _inside(path: str | Path, folder: str | Path) -> bool:
    child, parent = _canonical(path), _canonical(folder)
    return child == parent or child.startswith(parent.rstrip(os.sep) + os.sep)


def _expand(value: str, home: Path) -> Path | None:
    """A path written in the settings, as a copy whose user folder is ``home`` reads it; None when relative."""
    if value == "~" or value.startswith(("~/", "~\\")):
        return home / value[2:]
    return Path(value) if os.path.isabs(value) else None


def _flag(value: str | None) -> bool:
    """A yes in the settings, in the spellings ``string_to_bool`` takes."""
    return (value or "").strip().lower() in {"1", "true", "t"}


def _databases(root: Any) -> list[Any]:
    """The databases fpdb reads from its settings."""
    databases = [node for group in root.iter("supported_databases") for node in group.iter("database")]
    return databases or root.findall("database")


def names_sqlite(settings: Path) -> bool:
    """Whether settings name a SQLite database, in the spelling fpdb's own tools look for."""
    try:
        root = SafeElementTree.parse(settings).getroot()
    except (OSError, ParseError, DefusedXmlException, ValueError):
        return False
    return any(node.get("db_server") == "sqlite" for node in _databases(root))


def _selected_database(root: Any) -> Any | None:
    """The database fpdb opens, chosen as ``Configuration`` does: the last default, else the first."""
    databases = _databases(root)
    defaults = [node for node in databases if _flag(node.get("default"))]
    return defaults[-1] if defaults else next(iter(databases), None)


def _database_targets(node: Any, data: Path) -> tuple[dict[str, Path | None], str | None]:
    """The files and the server one ``<database>`` line makes fpdb write to; None for a relative folder."""
    kind = (node.get("db_server") or "sqlite").strip().lower()
    name = node.get("db_name") or ""
    given = node.get("db_path")
    # fpdb uses this folder as it is written: "~" is not the user's folder here.
    folder = (Path(given) if os.path.isabs(given) else None) if given else data / "database"
    paths: dict[str, Path | None] = {"database": folder / name if folder and kind == "sqlite" and name else folder}
    if _flag(node.get("local_first")):
        local = node.get("local_path") or "fpdb-local.sqlite3"
        # get_db_parameters() clears db-path for local-first and Configuration uses
        # data/database for the resulting SQLite connection, regardless of the
        # configured server database folder above.
        local_folder = data / "database"
        paths["local copy"] = local_folder / local
    if kind == "sqlite":
        return paths, None
    host = (node.get("db_ip") or "localhost").strip().lower()
    host = "localhost" if host in {"127.0.0.1", "::1"} else host
    return paths, f"{kind}://{host}:{node.get('db_port') or 'default'}/{name}"


def _settings(config: Path, example: Path | None) -> Any | None:
    """The settings a copy will read, or None when nothing says what they are.

    fpdb copies its example over missing settings, and takes from it the sections that
    existing ones do not have: a database may come from there.
    """
    if not config.exists():
        return SafeElementTree.parse(example).getroot() if example is not None else None
    root = SafeElementTree.parse(config).getroot()
    with contextlib.suppress(OSError, ParseError, DefusedXmlException, ValueError):  # fpdb then does without it
        for section in SafeElementTree.parse(example).getroot() if example is not None else ():
            if root.find(f".//{section.tag}") is None:
                root.append(section)
    return root


def effective_targets(data: Path, home: Path, example: Path | None = None) -> Targets:
    """What a copy writes to when its data folder is ``data``, from the settings it will read.

    ``example`` is the file the copy makes its first settings from.
    """
    data = Path(os.path.realpath(data))
    config = data / CONFIG_NAME
    paths = {"settings": config, "logs": data / "log", "database": data / "database"}
    found: dict[str, Path | None] = {}
    try:
        root = _settings(config, example)
    except (OSError, ParseError, DefusedXmlException, ValueError) as exc:
        return Targets(paths, unreadable=type(exc).__name__)
    if root is None:
        return Targets(paths)  # a first start, on defaults that are all inside
    server = None
    database = _selected_database(root)
    if database is not None:
        files, server = _database_targets(database, data)
        found.update(files)
    for tag, attribute, label in _WRITABLE_SETTINGS:
        for node in root.iter(tag):
            value = (node.get(attribute) or "").strip()
            if value:
                found[label] = _expand(value, home)
    paths.update({label: path for label, path in found.items() if path is not None})
    return Targets(paths, server, relative=tuple(label for label, path in found.items() if path is None))


def saved_setting(own: Profile, tag: str, attribute: str) -> str:
    """One attribute of a profile's settings; empty when it is absent or unreadable."""
    try:
        root = SafeElementTree.parse(own.data / CONFIG_NAME).getroot()
    except (OSError, ParseError, DefusedXmlException, ValueError):
        return ""
    return next((node.get(attribute) or "" for node in root.iter(tag)), "").strip()


def escapes(own: Profile, example: Path | None = None) -> list[str]:
    """Why a test profile is not isolated; empty when everything it writes stays inside it.

    ``example`` is the file the chosen copy makes its first settings from.
    """
    targets = effective_targets(own.data, own.home, example)
    repair = "Reset the profile"
    if example is not None and not (own.data / CONFIG_NAME).exists():
        repair = f"Its first settings come from the chosen copy: correct {example.name} there"
    if targets.unreadable:
        return [f"The settings of test profile “{own.name}” cannot be read. {repair}."]
    reasons = []
    if targets.server:
        kind = targets.server.partition(":")[0]
        reasons.append(
            f"Test profile “{own.name}” is set to a {kind} server, which other copies share. "
            f"{repair}, or choose a SQLite database."
        )
    if targets.relative:
        reasons.append(
            f"The settings of test profile “{own.name}” hold a path that does not say where it starts: "
            f"{', '.join(targets.relative)}. {repair}, or write it in full."
        )
    places = {"data": own.data, "home": own.home, "temporary files": own.temp, **targets.paths}
    outside = [label for label, path in places.items() if not _inside(path, own.root)]
    if outside:
        reasons.append(f"Test profile “{own.name}” leads outside its folder: {', '.join(outside)}. {repair}.")
    return reasons


def shared(first: Targets, second: Targets) -> list[str]:
    """What two copies would both write to, by name; empty when they are apart."""
    meeting = [
        label
        for label, path in first.paths.items()
        for other in second.paths.values()
        if _inside(path, other) or _inside(other, path)
    ]
    # Where a relative path leads is not known, so nothing says that the two are apart.
    meeting += [*first.relative, *second.relative]
    if first.server is not None and first.server == second.server:
        meeting.append("database server")
    return list(dict.fromkeys(meeting))


def meets_user_data(own: Profile, user_folders: Iterable[Path]) -> bool:
    """Whether the profile's folder is, holds, or sits in a folder of the user's fpdb."""
    return any(_inside(own.root, folder) or _inside(folder, own.root) for folder in user_folders)
