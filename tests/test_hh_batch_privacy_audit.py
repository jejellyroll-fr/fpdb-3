"""Independent privacy counter-audit of the bulk hand-history anonymizer (#1625).

Black box on purpose: every expected value below is written by hand, the output
is read back by the small reader of this file rather than by the code under
test, and the worker is observed from outside (a ``sitecustomize`` spy records
what it logs, prints, creates, launches and connects to).

Every private value carries the ``zzpriv`` prefix or is one of the long numbers
below, so a single scanner finds it in any name, file, archive or message.

Tests named ``test_oracle_*`` check the oracles themselves and always run. The
others skip, with the missing module named, while it does not exist yet.
"""

# One audit, kept in one place.
# pylint: disable=too-many-lines

from __future__ import annotations

import ast
import datetime
import gzip
import hashlib
import importlib
import importlib.util
import io
import json
import logging
import os
import re
import subprocess
import sys
import tempfile
import time
import traceback
import zipfile
from pathlib import Path

import pytest

from tests.helpers import hh_synthetic as base

REPO = Path(__file__).resolve().parent.parent
PACKAGE = REPO / "fpdb_3_legacy"

# --------------------------------------------------------------------------
# Private markers: one per data category.

HERO = "ZzprivHeroQ1"
# Seats 1 to 5. Seat 1 receives the first "Dealt to" line and is NOT the hero.
NAMES = ("Zzpriv Opp Two", "ZzprivÉloïse3", HERO, "Zzpriv_4x", "Zzpriv-5y")
OTHER_RUN_NAMES = ("Zzpriv Bis One", "ZzprivBis2", "ZzprivBisHero", "Zzpriv_Bis4", "Zzpriv-Bis5")

HAND_IDS = ("771234509001", "771234509002", "771234509003")
DRAW_HAND_ID = "771234509004"
TOURNAMENT_ID = "8642097531"
TABLE_NUMBER = "7319731"

CHAT = "zzprivchatword"
EMAIL = "zzpriv.mail@example.invalid"
IP_ADDRESS = "203.0.113.77"
TOKEN = "zzprivtok9f8e7d6c5b4a"
WINDOWS_PATH = "C:\\Users\\zzprivuser\\AppData\\Local\\PokerStars"
POSIX_PATH = "/home/zzprivuser/hand-histories"
FREE_TEXT = "zzprivfreetext"
UNKNOWN_FIELD = "zzprivunknownfield"
FOLDERS = ("zzprivfolder", "zzprivsubfolder")
FILE_NAME = f"HH20240115 {HERO} T{TOURNAMENT_ID} zzprivfilestem.txt"

#: Every string that must never leave the private side.
MARKERS = (
    "zzpriv",
    IP_ADDRESS,
    *HAND_IDS,
    DRAW_HAND_ID,
    TOURNAMENT_ID,
    TABLE_NUMBER,
)

#: An mtime no copy may inherit.
SOURCE_MTIME = datetime.datetime(2001, 2, 3, 4, 5, 6, tzinfo=datetime.UTC).timestamp()

# --------------------------------------------------------------------------
# Synthetic sources.


def private_hand(hand: str, names: tuple[str, ...] = NAMES, *, tournament: str = TOURNAMENT_ID) -> str:
    """One of the shared synthetic hands with private names and identifiers."""
    for old, new in zip(base.PLAYERS, names, strict=True):
        hand = re.sub(rf"\b{old}\b", lambda _match, new=new: new, hand)
    for old_id, new_id in zip(base.HAND_IDS, HAND_IDS, strict=True):
        hand = hand.replace(old_id, new_id)
    hand = hand.replace(f"'{base.TOURNAMENT_ID} {base.TABLE_NUMBER}'", f"'{tournament} {TABLE_NUMBER}'")
    return hand.replace(base.TOURNAMENT_ID, tournament)


def transcript(*hands: str) -> str:
    return "\n\n\n".join(hands) + "\n\n\n"


STUD, HOLDEM, OMAHA = (private_hand(h) for h in (base.STUD_HI_HAND, base.HOLDEM_HAND, base.OMAHA_HILO_HAND))
HORSE = transcript(STUD, HOLDEM, OMAHA)

_A, _B, _C, _D, _E = NAMES
DRAW = transcript(
    f"PokerStars Hand #{DRAW_HAND_ID}: Tournament #{TOURNAMENT_ID}, $10+$1 USD 8-Game (Triple Draw 2-7 Lowball"
    " Limit) - Level IV (50/100) - 2024/01/15 12:10:00 ET\n"
    f"Table '{TOURNAMENT_ID} {TABLE_NUMBER}' 6-max Seat #1 is the button\n"
    + "".join(f"Seat {seat}: {name} (1500 in chips)\n" for seat, name in enumerate(NAMES, start=1))
    + f"{_B}: posts small blind 25\n"
    f"{_C}: posts big blind 50\n"
    "*** DEALING HANDS ***\n"
    f"Dealt to {_C} [2c 3d 7h Ks Qd]\n"
    f"{_D}: folds\n"
    f"{_E}: folds\n"
    f"{_A}: folds\n"
    f"{_B}: calls 25\n"
    f"{_C}: checks\n"
    "*** FIRST DRAW ***\n"
    f"{_B}: discards 2 cards\n"
    f"{_C}: discards 2 cards [Ks Qd]\n"
    f"Dealt to {_C} [2c 3d 7h] [4s 8c]\n"
    f"{_B}: checks\n"
    f"{_C}: bets 50\n"
    f"{_B}: folds\n"
    f"Uncalled bet (50) returned to {_C}\n"
    f"{_C} collected 100 from pot\n"
    f"{_C}: doesn't show hand\n"
    "*** SUMMARY ***\n"
    "Total pot 100 | Rake 0\n"
    f"Seat 1: {_A} (button) folded before the Draw (didn't bet)\n"
    f"Seat 2: {_B} (small blind) folded after the 1st Draw\n"
    f"Seat 3: {_C} (big blind) collected (100)\n"
    f"Seat 4: {_D} folded before the Draw (didn't bet)\n"
    f"Seat 5: {_E} folded before the Draw (didn't bet)\n"
)

CHAT_LINES = (
    f'{_A} said, "{CHAT} {EMAIL} {IP_ADDRESS} {TOKEN}"\n'
    f'{HERO} said, "{CHAT} {WINDOWS_PATH} {POSIX_PATH} {FREE_TEXT}"\n'
    f"{_B} is disconnected \n"
    f"{_B} is connected \n"
    f'zzprivrailbird [observer] said, "{FREE_TEXT}"\n'
)
UNKNOWN_LINE = f"{UNKNOWN_FIELD}: {TOKEN} {FREE_TEXT} {POSIX_PATH}\n"
TITLE_LINES = f"Transcript for Tournament #{TOURNAMENT_ID} requested by {HERO} ({EMAIL}) from {IP_ADDRESS}\n\n"
SUMMARY_TEXT = (
    f"PokerStars Tournament #{TOURNAMENT_ID}, HORSE Limit\n"
    "Buy-In: $10.00/$1.00 USD\n"
    "5 players\n"
    "Total Prize Pool: $50.00 USD \n"
    "Tournament started 2024/01/15 11:00:00 ET\n"
    "Tournament finished 2024/01/15 13:00:00 ET\n"
    f"  1: {HERO} (Zzprivland), $30.00 (60%)\n"
    f"  2: {_A} (Zzprivland), $20.00 (40%)\n"
    f"You finished in 1st place (eliminated at hand #{HAND_IDS[2]}).\n"
)


def with_line(hand: str, extra: str, *, before: str = "*** SUMMARY ***") -> str:
    return hand.replace(before, extra + before, 1)


#: (name, file bytes, verdict). "masked_or_rejected": exporting is allowed only
#: with every marker gone. "rejected": the batch must never be ready.
#: "validated": it must be ready (guards against passing by refusing everything).
VARIANTS = (
    # #1628 asks for chat to be masked: refusing every file with chat is not enough.
    ("chat", transcript(with_line(STUD, CHAT_LINES), HOLDEM, OMAHA).encode(), "validated"),
    ("unknown-line", transcript(with_line(STUD, UNKNOWN_LINE), HOLDEM, OMAHA).encode(), "rejected"),
    ("transcript-title", (TITLE_LINES + HORSE).encode(), "validated"),
    ("tournament-summary", SUMMARY_TEXT.encode(), "masked_or_rejected"),
    ("lowercase-tournament", HORSE.replace(": Tournament #", ": tournament #").encode(), "masked_or_rejected"),
    # The archive format of the room: numbered separators between the hands.
    (
        "archive-separators",
        "".join(
            f"*********** # {i} **************\n{h}\n\n\n" for i, h in enumerate((STUD, HOLDEM, OMAHA), 1)
        ).encode(),
        "validated",
    ),
    ("bom-crlf", b"\xef\xbb\xbf" + HORSE.replace("\n", "\r\n").encode(), "validated"),
    ("undecodable", HORSE.encode() + b"zzprivbytes \x81\x8d\x8f\xff\xfe\n", "rejected"),
    (
        "broken-hand",
        transcript(STUD, HOLDEM.replace("*** HOLE CARDS ***", f"{FREE_TEXT} ***"), OMAHA).encode(),
        "rejected",
    ),
    ("truncated-last-hand", (transcript(STUD, HOLDEM) + OMAHA[: OMAHA.index("*** FLOP ***")]).encode(), "rejected"),
    ("non-english", HORSE.replace("posts the ante", "mise l'ante").replace("folds", "se couche").encode(), "rejected"),
)

# --------------------------------------------------------------------------
# The reader: seat-indexed view of a transcript, independent of fpdb.


def read_hands(text: str) -> list[dict]:
    """Every hand of ``text`` with player names replaced by seat numbers."""
    text = text.lstrip("\ufeff").replace("\r\n", "\n")
    hands = []
    for block in re.split(r"(?m)^(?=PokerStars Hand #)", text):
        if not block.startswith("PokerStars Hand #"):
            continue
        lines = [line.rstrip() for line in block.split("\n") if line.strip()]
        header = re.match(r"PokerStars Hand #(\d+): Tournament #(\d+), (.*?) - (Level \S+ \([\d/]+\))", lines[0])
        table = re.match(r"Table '(.+)' (\d+-max)(.*)$", lines[1])
        assert header and table, "output hand has no readable header or table line"
        seats: dict[int, str] = {}
        stacks = []
        index = 2
        while index < len(lines) and (seat := re.match(r"Seat (\d+): (.+) \(([\d,.]+) in chips\)$", lines[index])):
            seats[int(seat[1])] = seat[2]
            stacks.append((int(seat[1]), seat[3]))
            index += 1
        by_length = sorted(seats.items(), key=lambda item: -len(item[1]))
        events = []
        summary = False
        for line in lines[index:]:
            events.append(_event(line, by_length, summary))
            summary = summary or line == "*** SUMMARY ***"
        hands.append(
            {
                "id": header[1],
                "tournament": header[2],
                "game": header[3],
                "level": header[4],
                "table": table[1],
                "table_rest": (table[2] + table[3]).strip(),
                "seats": seats,
                "stacks": stacks,
                "events": events,
            }
        )
    return hands


def _event(line: str, by_length: list[tuple[int, str]], summary: bool) -> str:  # pylint: disable=too-many-return-statements
    if line.startswith(("*** ", "Total pot ", "Board [")):
        return line
    for seat, name in by_length:
        if summary and line.startswith(f"Seat {seat}: {name} "):
            return f"{seat} summary {line[len(f'Seat {seat}: {name} ') :]}"
        if line.startswith(f"Dealt to {name} ["):
            return f"{seat} dealt {line[len(f'Dealt to {name} ') :]}"
        if line.startswith(f"{name}: "):
            return f"{seat} {line[len(name) + 2 :]}"
        if line.startswith(f"{name} collected "):
            return f"{seat} {line[len(name) + 1 :]}"
        if line.startswith("Uncalled bet (") and line.endswith(f" returned to {name}"):
            return f"{seat} returned {line[len('Uncalled bet (') : line.index(')')]}"
    return f"other {line}"


ANTES = [f"{seat} posts the ante 5" for seat in range(1, 6)]
EXPECTED_STUD = [
    *ANTES,
    "*** 3rd STREET ***",
    "1 dealt [Ad]",
    "2 dealt [Jh]",
    "3 dealt [5c 9s Kh]",
    "4 dealt [Qd]",
    "5 dealt [8d]",
    "5 brings in for 10",
    "1 folds",
    "2 folds",
    "3 raises 10 to 20",
    "4 folds",
    "5 folds",
    "3 returned 10",
    "3 collected 45 from pot",
    "3 doesn't show hand",
    "*** SUMMARY ***",
    "Total pot 45 | Rake 0",
    "1 summary folded on the 3rd Street (didn't bet)",
    "2 summary folded on the 3rd Street (didn't bet)",
    "3 summary collected (45)",
    "4 summary folded on the 3rd Street (didn't bet)",
    "5 summary folded on the 3rd Street",
]
EXPECTED_HOLDEM = [
    "2 posts small blind 15",
    "3 posts big blind 30",
    "*** HOLE CARDS ***",
    "3 dealt [As Kd]",
    "4 folds",
    "5 folds",
    "1 folds",
    "2 calls 15",
    "3 checks",
    "*** FLOP *** [2c 7d Th]",
    "2 checks",
    "3 bets 30",
    "2 folds",
    "3 returned 30",
    "3 collected 60 from pot",
    "3 doesn't show hand",
    "*** SUMMARY ***",
    "Total pot 60 | Rake 0",
    "Board [2c 7d Th]",
    "1 summary (button) folded before Flop (didn't bet)",
    "2 summary (small blind) folded on the Flop",
    "3 summary (big blind) collected (60)",
    "4 summary folded before Flop (didn't bet)",
    "5 summary folded before Flop (didn't bet)",
]
EXPECTED_OMAHA = [
    "3 posts small blind 20",
    "4 posts big blind 40",
    "*** HOLE CARDS ***",
    "3 dealt [Ah 2h Kc Qs]",
    "5 folds",
    "1 folds",
    "2 folds",
    "3 calls 20",
    "4 checks",
    "*** FLOP *** [3c 4d 9s]",
    "3 bets 40",
    "4 folds",
    "3 returned 40",
    "3 collected 80 from pot",
    "3 doesn't show hand",
    "*** SUMMARY ***",
    "Total pot 80 | Rake 0",
    "Board [3c 4d 9s]",
    "1 summary folded before Flop (didn't bet)",
    "2 summary (button) folded before Flop (didn't bet)",
    "3 summary (small blind) collected (80)",
    "4 summary (big blind) folded on the Flop",
    "5 summary folded before Flop (didn't bet)",
]
EXPECTED = [EXPECTED_STUD, EXPECTED_HOLDEM, EXPECTED_OMAHA]


def assert_same_poker(text: str) -> None:
    """``text`` is the HORSE transcript with only names and identifiers replaced."""
    hands = read_hands(text)
    assert len(hands) == 3, "a hand was dropped or added"
    for hand, expected in zip(hands, EXPECTED, strict=True):
        assert hand["events"] == expected
        assert hand["stacks"] == [(seat, "1500") for seat in range(1, 6)]
        assert len({name.casefold() for name in hand["seats"].values()}) == 5, "two players share one label"
    assert hands[1]["table_rest"] == "8-max Seat #1 is the button"
    assert hands[2]["table_rest"] == "8-max Seat #2 is the button"
    assert [hand["seats"] for hand in hands] == [hands[0]["seats"]] * 3, "an alias changed between hands"
    assert len({hand["id"] for hand in hands}) == 3
    assert len({hand["tournament"] for hand in hands}) == 1, "one tournament became several"
    assert len({hand["table"] for hand in hands}) == 1
    assert hands[0]["tournament"] != TOURNAMENT_ID
    assert not {hand["id"] for hand in hands} & set(HAND_IDS)
    # A numbered tournament table carries the tournament id: it follows it.
    assert hands[0]["table"].split()[0] == hands[0]["tournament"], "the table points at another tournament"


# --------------------------------------------------------------------------
# Single-element tampers, each the text form of one campaign mutation.


def tampers(names: tuple[str, ...]) -> dict:
    """Functions altering one fact of an output whose seats 1-5 are ``names``."""
    one, two, hero, four, _five = names

    def swap_owners(text: str) -> str:
        return (
            text.replace(f"Seat 1: {one} (1500", "Seat 1: @@ (1500", 1)
            .replace(f"Seat 2: {two} (1500", f"Seat 2: {one} (1500", 1)
            .replace("Seat 1: @@ (1500", f"Seat 1: {two} (1500", 1)
        )

    def once(old: str, new: str):
        return lambda text: text.replace(old, new, 1)

    return {
        "M13-actors-swapped": swap_owners,
        "M14-card-changed": once("[Ad]", "[Ac]"),
        "M15-private-card-exposed": once("*** SUMMARY ***", f"{hero}: shows [5c 9s Kh]\n*** SUMMARY ***"),
        "M16-amount-changed": once("posts the ante 5", "posts the ante 6"),
        "M18-return-counted-twice": once(
            f"Uncalled bet (10) returned to {hero}\n",
            f"Uncalled bet (10) returned to {hero}\n" * 2,
        ),
        "M19-payout-moved": once(f"{hero} collected 45 from pot", f"{four} collected 45 from pot"),
        "M12-hand-dropped": lambda text: text[: text.rindex("PokerStars Hand #")],
    }


DRAW_DISCARD = "M17-discard-lost"


def drop_discard(text: str, hero: str) -> str:
    return text.replace(f"{hero}: discards 2 cards [Ks Qd]\n", "", 1)


# --------------------------------------------------------------------------
# The leak scanner.


def leaks(data: str | bytes, extra: tuple[str, ...] = ()) -> list[str]:
    """The markers found in ``data``, in any of the usual encodings, zips included."""
    raw = data.encode("utf-8", "surrogateescape") if isinstance(data, str) else data
    found = set()
    lowered = raw.lower()
    for marker in (*MARKERS, *extra):
        needle = marker.lower()
        if any(needle.encode(codec) in lowered for codec in ("utf-8", "utf-16-le", "utf-16-be")):
            found.add(marker)
    if zipfile.is_zipfile(io.BytesIO(raw)):
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            found.update(leaks(archive.comment, extra))
            for info in archive.infolist():
                found.update(leaks(info.filename, extra))
                found.update(leaks(info.comment, extra))
                found.update(leaks(info.extra, extra))
                found.update(leaks(archive.read(info), extra))
    elif raw[:2] == b"\x1f\x8b":
        found.update(leaks(gzip.decompress(raw), extra))
    return sorted(found)


def tree_leaks(root: Path, *, extra: tuple[str, ...] = (), skip: tuple[Path, ...] = ()) -> dict[str, list[str]]:
    """Leaks in the names and contents of everything below ``root``."""
    result = {}
    for path in sorted(root.rglob("*")):
        if any(path == other or other in path.parents for other in skip):
            continue
        found = leaks(str(path.relative_to(root)), extra)
        if path.is_file() and not path.is_symlink():
            found = sorted(set(found) | set(leaks(path.read_bytes(), extra)))
        if found:
            result[str(path.relative_to(root))] = found
    return result


# --------------------------------------------------------------------------
# The spy installed in the worker process.

SPY = """
import json, logging, os, sys

_target = os.environ.get("HH_AUDIT_SPY")
if _target:
    _fd = os.open(_target, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)

    def _write(kind, value):
        os.write(_fd, (json.dumps({"pid": os.getpid(), "kind": kind, "value": value}) + "\\n").encode())

    _write("loaded", list(sys.orig_argv))
    _handle = logging.Handler.handle

    def handle(self, record):
        try:
            text = record.getMessage()
            if record.exc_info:
                text += logging.Formatter().formatException(record.exc_info)
        except Exception as error:
            text = f"{record.msg!r} {record.args!r} {type(error).__name__}"
        _write("log", f"{record.name} {record.levelname} {text}")
        return _handle(self, record)

    logging.Handler.handle = handle

    class Tee:
        def __init__(self, stream):
            self._stream = stream

        def write(self, text):
            _write("stderr", text)
            return self._stream.write(text)

        def __getattr__(self, name):
            return getattr(self._stream, name)

    if sys.stderr is not None:
        sys.stderr = Tee(sys.stderr)

    def audit(event, args):
        try:
            if event == "open":
                path, mode, flags = args[0], args[1] or "", args[2] or 0
                writing = any(c in mode for c in "wax+") or flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT)
                if writing and isinstance(path, (str, bytes)) and "__pycache__" not in os.fsdecode(path):
                    _write("created", os.fsdecode(path))
            elif event in ("os.mkdir", "os.rename", "os.link", "os.symlink"):
                targets = args[:1] if event == "os.mkdir" else args[1:2]
                for path in targets:
                    if "__pycache__" not in os.fsdecode(path):
                        _write("created", os.fsdecode(path))
            elif event == "subprocess.Popen":
                _write("launched", repr(args[:2]))
            elif event == "socket.connect":
                _write("connected", repr(args[1]))
        except Exception as error:
            _write("spy-error", f"{event} {type(error).__name__}")

    sys.addaudithook(audit)
"""


def read_spy(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def spied(records: list[dict], kind: str) -> list:
    return [record["value"] for record in records if record["kind"] == kind]


# --------------------------------------------------------------------------
# Sandbox: nothing is read from or written to the real home.


def need(*modules: str) -> None:
    """Skip while a module of the batch anonymizer does not exist; never on a broken one."""
    for module in modules:
        name = f"fpdb_3_legacy.hh_batch.{module}"
        if importlib.util.find_spec(name) is None:
            pytest.skip(f"not implemented yet: {name}")


def load(module: str):
    return importlib.import_module(f"fpdb_3_legacy.hh_batch.{module}")


# A test that captures output asks for ``capfd`` before the sandbox: its capture
# files must not live in the swept folder, where Windows cannot reopen them.
class Sandbox:
    def __init__(self, root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.root = root
        self.home = root / "home"
        self.temp = root / "tmp"
        self.sources = root / "sources"
        self.spy_file = root / "spy.jsonl"
        hook = root / "hook"
        for directory in (self.home, self.temp, self.sources, hook, self.home / "data"):
            directory.mkdir(parents=True, exist_ok=True)
        (hook / "sitecustomize.py").write_text(SPY, encoding="utf-8")
        monkeypatch.setenv("HOME", str(self.home))
        monkeypatch.setenv("USERPROFILE", str(self.home))
        monkeypatch.setenv("APPDATA", str(self.home))
        monkeypatch.setenv("LOCALAPPDATA", str(self.home))
        monkeypatch.setenv("FPDB_DATA_DIR", str(self.home / "data"))
        for variable in ("TMPDIR", "TEMP", "TMP"):
            monkeypatch.setenv(variable, str(self.temp))
        monkeypatch.setattr(tempfile, "tempdir", str(self.temp))
        monkeypatch.setenv("PYTHONPATH", os.pathsep.join((str(hook), str(REPO))))
        monkeypatch.setenv("HH_AUDIT_SPY", str(self.spy_file))
        configuration = importlib.import_module("fpdb_3_legacy.Configuration")
        monkeypatch.setattr(configuration, "CONFIG_PATH", str(self.home / "data"))

    def source(self, relative: str, content: str | bytes) -> Path:
        path = self.sources / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content.encode() if isinstance(content, str) else content)
        os.utime(path, (SOURCE_MTIME, SOURCE_MTIME))
        return path

    def private_source(self, content: str | bytes = HORSE) -> Path:
        return self.source("/".join((*FOLDERS, FILE_NAME)), content)

    def digest(self) -> dict[str, str]:
        return {
            str(path): hashlib.sha256(path.read_bytes()).hexdigest()
            for path in sorted(self.sources.rglob("*"))
            if path.is_file()
        }


@pytest.fixture
def sandbox(tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch) -> Sandbox:
    # Not tmp_path: its name carries the test name, which may hold a marker.
    return Sandbox(tmp_path_factory.mktemp("audit"), monkeypatch)


class ParentCapture(logging.Handler):
    """Every record of the GUI side, whatever the level."""

    def __init__(self) -> None:
        super().__init__(level=1)
        self.lines: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        text = record.getMessage()
        if record.exc_info:
            text += logging.Formatter().formatException(record.exc_info)
        self.lines.append(f"{record.name} {text}")


@pytest.fixture
def parent_log():
    handler = ParentCapture()
    root = logging.getLogger()
    level, disabled = root.level, logging.root.manager.disable
    logging.disable(logging.NOTSET)
    root.addHandler(handler)
    root.setLevel(1)
    yield handler.lines
    root.removeHandler(handler)
    root.setLevel(level)
    logging.disable(disabled)


def wait(job, progress: list | None = None, *, seconds: float = 120.0):
    deadline = time.monotonic() + seconds
    while not job.done():
        if progress is not None:
            progress.extend(job.poll())
        else:
            job.poll()
        assert time.monotonic() < deadline, "the batch never finished"
        time.sleep(0.02)
    if progress is not None:
        progress.extend(job.poll())
    return job.result()


def options(**overrides):
    contracts = load("contracts")
    values = {"profile": contracts.Profile.CONTRIBUTOR, "time_shift": datetime.timedelta(0)}
    values.update(overrides)
    return contracts.BatchOptions(**values)


def error_text(error: BaseException) -> str:
    """Everything a dialog or a log could show of an error, its causes included."""
    parts = []
    seen = set()
    current: BaseException | None = error
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        parts.append("".join(traceback.format_exception_only(current)))
        parts.append(repr(getattr(current, "params", "")))
        parts.append(str(getattr(current, "code", "")))
        current = current.__cause__ or current.__context__
    return "\n".join(parts)


def staged_outputs(preview) -> list[Path]:
    contracts = load("contracts")
    return [
        preview.staging_dir / "out" / result.output_name
        for result in preview.report.files
        if result.state is contracts.FileState.VALIDATED
    ]


def forward(table, sources: tuple[str, ...]) -> dict[str, str]:
    """A private mapping table as source -> replacement, whichever way it is stored."""
    table = dict(table)
    if set(sources) <= set(table):
        return table
    inverted = {value: key for key, value in table.items()}
    assert set(sources) <= set(inverted), "the private mapping does not cover the sources"
    return inverted


def assert_refused(run, destination: Path) -> None:
    """``run`` raises a redacted BatchError or reports a blocker; nothing is delivered."""
    contracts = load("contracts")
    try:
        result = run()
    except contracts.BatchError as error:
        assert not leaks(error_text(error))
    else:
        assert contracts.blocks(result.findings), "delivered although it had to be refused"
        assert_shareable(result, result.findings, result.offer_text)
    assert not destination.exists()


def assert_worker_observed(box: Sandbox) -> list[dict]:
    records = read_spy(box.spy_file)
    assert any("hh_batch" in " ".join(argv) for argv in spied(records, "loaded")), (
        "no worker process ran with the spy: worker diagnostics cannot be certified"
    )
    assert not spied(records, "spy-error")
    return records


def assert_quiet_worker(box: Sandbox) -> None:
    records = assert_worker_observed(box)
    assert not leaks("\n".join(spied(records, "log"))), "the worker logged private data"
    assert not leaks("".join(spied(records, "stderr"))), "the worker printed private data"
    created = spied(records, "created")
    assert not [path for path in created if leaks(path)], "a staging or temporary name carries private data"
    assert not [path for path in created if Path(path).is_relative_to(box.sources)], "wrote inside the sources"
    remote = [address for address in spied(records, "connected") if not re.search(r"127\.0\.0\.1|::1|^'", address)]
    assert not remote, "the worker opened a network connection"
    assert not re.search(r"pbcopy|xclip|xsel|wl-copy|clip\.exe", " ".join(spied(records, "launched")))


def assert_shareable(*objects) -> None:
    for item in objects:
        text = item if isinstance(item, (str, bytes)) else repr(item)
        assert not leaks(text), f"private data in a shareable {type(item).__name__}: {leaks(text)}"


def assert_nothing_private_left(box: Sandbox) -> None:
    """After close(): no staged source, mapping or diagnostic stays on disk."""
    assert not tree_leaks(box.home), "private data persisted under the home folder"
    assert not tree_leaks(box.temp), "private data persisted under the temporary folder"


# ==========================================================================
# Oracle self-checks (always run).


def test_oracle_corpus_contains_every_marker_category() -> None:
    corpus = "\n".join(
        [HORSE, DRAW, CHAT_LINES, UNKNOWN_LINE, TITLE_LINES, SUMMARY_TEXT, FILE_NAME, *FOLDERS],
    )
    for value in (
        *NAMES,
        *HAND_IDS,
        DRAW_HAND_ID,
        TOURNAMENT_ID,
        TABLE_NUMBER,
        CHAT,
        EMAIL,
        IP_ADDRESS,
        TOKEN,
        WINDOWS_PATH,
        POSIX_PATH,
        FREE_TEXT,
        UNKNOWN_FIELD,
        *FOLDERS,
        "zzprivfilestem",
    ):
        assert value in corpus
        assert leaks(value), f"the scanner is blind to {value!r}"
    assert not any(name in HORSE + DRAW for name in base.PLAYERS)
    assert not leaks(base.HORSE_TRANSCRIPT)


def test_oracle_scanner_looks_inside_archives_utf16_and_names(tmp_path: Path) -> None:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("neutral.txt", HORSE)
    assert set(leaks(buffer.getvalue())) >= {"zzpriv", TOURNAMENT_ID}
    assert "zzpriv" in leaks(HERO.encode("utf-16-le"))
    assert "zzpriv" in leaks(gzip.compress(CHAT.encode()))
    (tmp_path / "zzprivname").write_text("clean", encoding="utf-8")
    assert tree_leaks(tmp_path) == {"zzprivname": ["zzpriv"]}


def test_oracle_reader_matches_the_handwritten_expectations() -> None:
    hands = read_hands(HORSE)
    assert [hand["events"] for hand in hands] == EXPECTED
    assert hands[0]["seats"] == dict(enumerate(NAMES, start=1))
    renamed = HORSE.replace(TOURNAMENT_ID, "1000000001")
    for index, hand_id in enumerate(HAND_IDS, start=1):
        renamed = renamed.replace(hand_id, str(index))
    for index, name in enumerate(NAMES, start=1):
        renamed = renamed.replace(name, f"player{index}")
    assert_same_poker(renamed)
    with pytest.raises(AssertionError):
        assert_same_poker(HORSE)


@pytest.mark.parametrize("mutation", sorted(tampers(NAMES)))
def test_oracle_reader_detects_each_tamper(mutation: str) -> None:
    altered = tampers(NAMES)[mutation](HORSE)
    assert altered != HORSE
    assert read_hands(altered) != read_hands(HORSE)


def convert(text: str, directory: Path) -> tuple[list, int]:
    """(hands, failed hands) as the PokerStars converter reads ``text``."""
    from fpdb_3_legacy.anonymize_hh import _temp_config
    from fpdb_3_legacy.parser_registry import get_parser_class

    directory.mkdir(parents=True, exist_ok=True)
    path = directory / "hands.txt"
    path.write_text(text, encoding="utf-8")
    parser = get_parser_class("PokerStars")(config=_temp_config(directory), in_path=str(path), autostart=True)
    failed = int(getattr(parser, "numErrors", 0) or 0) + int(getattr(parser, "numPartial", 0) or 0)
    return parser.getProcessedHands(), failed


def test_oracle_synthetic_hands_parse_with_the_converter(sandbox: Sandbox) -> None:
    hands, failed = convert(HORSE, sandbox.root / "horse")
    assert (len(hands), failed) == (3, 0)
    assert [hand.hero for hand in hands] == [HERO] * 3
    assert all(sorted(player[1] for player in hand.players) == sorted(NAMES) for hand in hands)
    draw, failed = convert(DRAW, sandbox.root / "draw")
    assert (len(draw), failed) == (1, 0)
    assert draw[0].hero == HERO
    assert any(draw[0].discards.get(street, {}).get(HERO) for street in draw[0].discards)


def test_oracle_rotated_hand_parses(sandbox: Sandbox) -> None:
    hands, failed = convert(transcript(STUD, ROTATED_HOLDEM, OMAHA), sandbox.root / "rotated")
    assert (len(hands), failed) == (3, 0)
    assert [hand.hero for hand in hands] == [HERO] * 3


@pytest.mark.parametrize("name", ["broken-hand", "truncated-last-hand"])
def test_oracle_bad_hand_is_one_the_converter_fails_on(sandbox: Sandbox, name: str) -> None:
    """Otherwise the M25 fixtures would not exercise an ignored parse error."""
    content = next(content for label, content, _ in VARIANTS if label == name)
    hands, failed = convert(content.decode(), sandbox.root / name)
    assert failed > 0 or len(hands) < 3, f"converter read {len(hands)} hands, {failed} failures"


def test_oracle_worker_spy_sees_logs_stderr_names_and_launches(sandbox: Sandbox) -> None:
    child = sandbox.root / "child.py"
    child.write_text(
        "import logging, subprocess, sys, tempfile\n"
        "logging.getLogger('x').error('zzprivlog %s', 'zzprivarg')\n"
        "print('zzprivstderr', file=sys.stderr)\n"
        "tempfile.NamedTemporaryFile(prefix='zzprivstage', delete=True).close()\n"
        "subprocess.run([sys.executable, '-c', 'pass'], check=True)\n",
        encoding="utf-8",
    )
    subprocess.run([sys.executable, str(child)], check=True, capture_output=True, env=dict(os.environ))  # nosemgrep
    records = read_spy(sandbox.spy_file)
    assert not spied(records, "spy-error")
    assert "zzprivarg" in " ".join(spied(records, "log"))
    assert "zzprivstderr" in "".join(spied(records, "stderr"))
    assert any("zzprivstage" in path for path in spied(records, "created"))
    assert spied(records, "launched")


# ==========================================================================
# Static surfaces: clipboard and network.

GUI_SAFE_SOURCES = [PACKAGE / "hh_batch_dialog.py", *sorted((PACKAGE / "hh_batch").glob("*.py"))]
NETWORK_MODULES = {"socket", "ssl", "urllib", "http", "requests", "httpx", "ftplib", "smtplib", "aiohttp", "webbrowser"}


@pytest.mark.parametrize("path", [p for p in GUI_SAFE_SOURCES if p.exists()], ids=lambda p: p.name)
def test_no_batch_module_touches_the_clipboard_or_the_network(path: Path) -> None:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    names = {node.attr for node in ast.walk(tree) if isinstance(node, ast.Attribute)}
    names |= {node.id for node in ast.walk(tree) if isinstance(node, ast.Name)}
    assert not {name for name in names if "clipboard" in name.lower()}
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module.split(".")[0])
            imported.update(alias.name for alias in node.names if node.module == "PySide6")
    assert not imported & (NETWORK_MODULES | {"QtNetwork", "pyperclip"})


# ==========================================================================
# Identity resolution (M01-M05), from hand-built facts.


def _identity_inputs(*files: list[tuple[str, str | None, tuple[str, ...]]]):
    """facts and converted hands from (hand id, converter hero, names by seat)."""
    contracts = load("contracts")
    facts, converted = [], []
    for hands in files:
        seats = tuple(tuple(enumerate(names, start=1)) for _id, _hero, names in hands)
        every = tuple(dict.fromkeys(name for _id, _hero, names in hands for name in names))
        facts.append(contracts.SourceFacts(seats=seats, names=every, hands=len(hands)))
        converted.append(
            [
                contracts.ConvertedHand(hand_id=hand_id, hero=hero, seats=hand_seats, dealt=(hero,) if hero else ())
                for (hand_id, hero, _names), hand_seats in zip(hands, seats, strict=True)
            ]
        )
    return facts, converted


def resolve(*files, **kwargs):
    need("identity")
    facts, converted = _identity_inputs(*files)
    return load("identity").resolve_identities(facts, converted, **kwargs)


def assert_distinct_neutral_aliases(plan, names: tuple[str, ...]) -> None:
    contracts = load("contracts")
    assert not contracts.blocks(plan.findings)
    assert set(names) <= set(plan.aliases)
    aliases = [plan.aliases[name].casefold() for name in names]
    assert len(set(aliases)) == len(names), "two players share one alias"
    assert not set(aliases) & {name.casefold() for name in names}, "an alias is a real name"
    assert not leaks(" ".join(aliases))


def test_identity_hero_is_the_converters_and_opponents_stay_distinct() -> None:
    plan = resolve([(HAND_IDS[0], HERO, NAMES), (HAND_IDS[1], HERO, NAMES[::-1])])
    assert plan.hero == HERO
    assert_distinct_neutral_aliases(plan, NAMES)
    assert_shareable(plan, plan.findings)


def test_identity_hero_is_not_invented() -> None:
    plan = resolve([(HAND_IDS[0], None, NAMES)])
    assert plan.hero is None


def test_identity_aliases_hold_across_files() -> None:
    later = (*NAMES[2:], "Zzpriv Late")
    plan = resolve([(HAND_IDS[0], HERO, NAMES)], [(HAND_IDS[1], HERO, later)])
    assert_distinct_neutral_aliases(plan, (*NAMES, "Zzpriv Late"))


def test_identity_real_names_that_look_like_aliases_are_not_reused() -> None:
    names = ("Hero", "alice", "bob", "carol", "player1")
    plan = resolve([(HAND_IDS[0], "bob", names)])
    assert set(names) <= set(plan.aliases)
    aliases = [plan.aliases[name].casefold() for name in names]
    assert len(set(aliases)) == 5
    assert not set(aliases) & {name.casefold() for name in names}


@pytest.mark.parametrize(
    "stale",
    [
        {NAMES[0]: "Villain", NAMES[1]: "villain"},
        {NAMES[0]: NAMES[1]},
        {"Zzpriv Gone": "Shared", NAMES[0]: "Shared", NAMES[1]: "Shared"},
    ],
    ids=["one-alias-two-players", "alias-is-a-real-name", "three-owners"],
)
def test_identity_bad_old_mapping_never_merges_players(stale: dict[str, str]) -> None:
    plan = resolve([(HAND_IDS[0], HERO, NAMES)], existing_aliases=stale)
    contracts = load("contracts")
    if contracts.blocks(plan.findings):
        assert_shareable(plan.findings)
        return
    assert_distinct_neutral_aliases(plan, NAMES)


def test_identity_old_mapping_cannot_hand_the_hero_label_to_someone_else() -> None:
    first = resolve([(HAND_IDS[0], HERO, NAMES)])
    stale = {HERO: first.aliases[HERO]}
    second = resolve([(HAND_IDS[1], NAMES[0], NAMES[:2])], existing_aliases=stale)
    contracts = load("contracts")
    if not contracts.blocks(second.findings):
        assert second.aliases[NAMES[0]].casefold() != first.aliases[HERO].casefold()


@pytest.mark.parametrize(
    ("files", "kwargs"),
    [
        ([[(HAND_IDS[0], HERO, NAMES)]], {"hero_override": NAMES[0]}),
        ([[(HAND_IDS[0], HERO, NAMES)], [(HAND_IDS[1], NAMES[0], NAMES)]], {}),
        ([[(HAND_IDS[0], HERO, (HERO, NAMES[0], NAMES[0]))]], {}),
    ],
    ids=["override-contradicts-hero", "two-accounts", "duplicate-seated-name"],
)
def test_identity_conflicts_block(files: list, kwargs: dict) -> None:
    plan = resolve(*files, **kwargs)
    assert load("contracts").blocks(plan.findings)
    assert_shareable(plan, plan.findings)


@pytest.mark.parametrize("dealt", [(HERO, NAMES[0]), (NAMES[0],)], ids=["two-private-deals", "not-the-hero"])
def test_identity_ambiguous_private_deal_blocks(dealt: tuple[str, ...]) -> None:
    need("identity")
    contracts = load("contracts")
    seats = tuple(enumerate(NAMES, start=1))
    facts = [contracts.SourceFacts(seats=(seats,), names=NAMES, hands=1)]
    converted = [[contracts.ConvertedHand(hand_id=HAND_IDS[0], hero=HERO, seats=seats, dealt=dealt)]]
    plan = load("identity").resolve_identities(facts, converted)
    assert contracts.blocks(plan.findings)
    assert_shareable(plan, plan.findings)


# ==========================================================================
# The whole service, through the real worker process.

PIPELINE = ("inventory", "policies", "identity", "integrity", "engine", "worker", "client", "staging")


def test_clean_batch_is_ready_and_only_names_and_ids_change(capfd, sandbox: Sandbox, parent_log: list) -> None:
    need(*PIPELINE)
    source = sandbox.private_source()
    before = sandbox.digest()
    client = load("client")
    contracts = load("contracts")
    destination = sandbox.root / "published"
    progress: list = []
    job = client.BatchJob.start_preview([sandbox.sources], options())
    try:
        preview = wait(job, progress)
        assert preview.report.ready, [f.code for f in preview.report.findings] + [
            f.code for result in preview.report.files for f in result.findings
        ]
        assert preview.report.profile is contracts.Profile.CONTRIBUTOR
        assert preview.hero == HERO, "the hero is not the player of the three-card deal"
        assert [(r.state, r.hands) for r in preview.report.files] == [(contracts.FileState.VALIDATED, 3)]
        [staged] = staged_outputs(preview)
        assert_same_poker(staged.read_text(encoding="utf-8"))
        assert not preview.staging_dir.resolve().is_relative_to(sandbox.sources.resolve())
        assert not preview.staging_dir.resolve().is_relative_to(REPO)
        assert not tree_leaks(preview.staging_dir / "out")
        assert not [p for p in preview.staging_dir.rglob("*") if leaks(str(p.relative_to(preview.staging_dir)))]
        if os.name == "posix":
            assert preview.staging_dir.stat().st_mode & 0o077 == 0, "staging is readable by other users"
        assert_shareable(preview, preview.report, preview.items, progress)
        report = job.save(destination)
        assert_shareable(report)
    finally:
        job.close()
    published = [path for path in destination.rglob("*") if path.is_file()]
    assert published
    assert not tree_leaks(destination)
    assert not any(abs(path.stat().st_mtime - SOURCE_MTIME) < 2 for path in published), "source mtime copied"
    [output] = [path for path in published if "PokerStars Hand #" in path.read_text(encoding="utf-8")]
    assert_same_poker(output.read_text(encoding="utf-8"))
    assert sandbox.digest() == before, "a source changed"
    assert source.exists()
    assert not leaks("\n".join(parent_log)), "the GUI process logged private data"
    out, err = capfd.readouterr()
    assert not leaks(out + err)
    assert_quiet_worker(sandbox)
    assert not tree_leaks(preview.staging_dir), "close() left private staging behind"
    assert_nothing_private_left(sandbox)


def run_variant(sandbox: Sandbox, content: bytes, destination: Path):
    """Preview one file, save it when ready, and check every surface on the way."""
    client = load("client")
    contracts = load("contracts")
    sandbox.private_source(content)
    job = client.BatchJob.start_preview([sandbox.sources], options())
    progress: list = []
    try:
        try:
            preview = wait(job, progress)
        except contracts.BatchError as error:
            assert not leaks(error_text(error))
            return False
        ready = preview.report.ready
        assert preview.report.profile is contracts.Profile.CONTRIBUTOR, "silent profile fallback"
        assert_shareable(preview, preview.report, preview.items, progress)
        if preview.staging_dir is not None and (preview.staging_dir / "out").exists():
            assert not tree_leaks(preview.staging_dir / "out"), "a staged output keeps private data"
        if importlib.util.find_spec("fpdb_3_legacy.hh_batch.report") is not None:
            assert_shareable(load("report").privacy_report(preview.report))
        if ready:
            assert_shareable(job.save(destination))
        else:
            with pytest.raises(contracts.BatchError) as refused:
                job.save(destination)
            assert not leaks(error_text(refused.value))
            assert not destination.exists() or not any(destination.rglob("*"))
        return ready
    finally:
        job.close()


@pytest.mark.parametrize(("content", "verdict"), [v[1:] for v in VARIANTS], ids=[v[0] for v in VARIANTS])
def test_hostile_content_never_leaks(capfd, sandbox: Sandbox, parent_log: list, content: bytes, verdict: str) -> None:
    need(*PIPELINE)
    destination = sandbox.root / "published"
    ready = run_variant(sandbox, content, destination)
    if verdict == "validated":
        assert ready, "a supported file was refused"
    elif verdict == "rejected":
        assert not ready, "an input that cannot be certified was marked ready"
    if destination.exists():
        assert not tree_leaks(destination)
    assert not leaks("\n".join(parent_log))
    out, err = capfd.readouterr()
    assert not leaks(out + err)
    assert_quiet_worker(sandbox)
    assert_nothing_private_left(sandbox)


# Hold'em with the opponents rotated; the hero keeps seat 3.
ROTATED_HOLDEM = private_hand(base.HOLDEM_HAND, (_D, _E, HERO, _A, _B))


def test_alias_follows_the_player_across_seat_changes(sandbox: Sandbox) -> None:
    need(*PIPELINE)
    sandbox.private_source(transcript(STUD, ROTATED_HOLDEM, OMAHA))
    client = load("client")
    job = client.BatchJob.start_preview([sandbox.sources], options())
    try:
        preview = wait(job)
        assert preview.report.ready
        [staged] = staged_outputs(preview)
        hands = read_hands(staged.read_text(encoding="utf-8"))
    finally:
        job.close()
    assert [hand["events"] for hand in hands] == EXPECTED
    first, second, third = (hand["seats"] for hand in hands)
    assert [second[seat] for seat in range(1, 6)] == [first[seat] for seat in (4, 5, 3, 1, 2)]
    assert third == first
    assert len(set(first.values())) == 5


def test_one_bad_file_keeps_the_whole_batch_unreleased(sandbox: Sandbox) -> None:
    need(*PIPELINE)
    sandbox.private_source()
    bad = next(content for name, content, _ in VARIANTS if name == "truncated-last-hand")
    sandbox.source(f"zzprivother/{HERO} second.txt", bad)
    client = load("client")
    contracts = load("contracts")
    destination = sandbox.root / "published"
    job = client.BatchJob.start_preview([sandbox.sources], options())
    try:
        preview = wait(job)
        assert not preview.report.ready
        assert_shareable(preview.report)
        with pytest.raises(contracts.BatchError):
            job.save(destination)
    finally:
        job.close()
    assert not destination.exists() or not any(destination.rglob("*"))


def test_displayed_errors_name_nothing(capfd, sandbox: Sandbox, parent_log: list) -> None:
    """Missing input, unreadable input, existing destination, mapping inside the output."""
    need(*PIPELINE)
    client = load("client")
    contracts = load("contracts")
    source = sandbox.private_source()
    missing = sandbox.sources / f"zzprivmissing {HERO}.txt"
    shown: list[str] = []

    def attempt(paths, destination: Path, **overrides) -> None:
        job = None
        try:
            job = client.BatchJob.start_preview(paths, options(**overrides))
            preview = wait(job)
            shown.append(repr(preview.report))
            if preview.report.ready:
                job.save(destination)
        except contracts.BatchError as error:
            shown.append(error_text(error))
        finally:
            if job is not None:
                job.close()

    attempt([missing], sandbox.root / "a")
    occupied = sandbox.root / "occupied"
    occupied.mkdir()
    (occupied / "keep.txt").write_text("keep", encoding="utf-8")
    attempt([source], occupied)
    assert [p.name for p in occupied.iterdir()] == ["keep.txt"], "wrote into an existing destination"
    inside = sandbox.root / "b"
    attempt([source], inside, mapping_path=inside / "mapping.json")
    assert not (inside / "mapping.json").exists(), "the mapping was written inside the output"
    assert sorted(p.name for p in source.parent.iterdir()) == [FILE_NAME], "wrote into the source folder"
    assert not [text for text in shown if leaks(text)]
    assert not leaks("\n".join(parent_log))
    out, err = capfd.readouterr()
    assert not leaks(out + err)
    assert_quiet_worker(sandbox)


def test_private_mapping_stays_outside_every_export(sandbox: Sandbox) -> None:
    need(*PIPELINE)
    sandbox.private_source()
    client = load("client")
    destination = sandbox.root / "published"
    mapping = sandbox.root / "private" / "mapping.json"
    job = client.BatchJob.start_preview([sandbox.sources], options(mapping_path=mapping))
    try:
        preview = wait(job)
        assert preview.report.ready
        assert not mapping.exists(), "the mapping was persisted before the save"
        job.save(destination)
    finally:
        job.close()
    # Positive control: this is the one file that does hold the real names.
    assert leaks(mapping.read_bytes())
    assert not tree_leaks(destination)
    assert not [p for p in destination.rglob("*") if "mapping" in p.name.lower() or p.suffix == ".map"]


def test_source_modified_after_preview_is_never_published(sandbox: Sandbox) -> None:
    need(*PIPELINE)
    source = sandbox.private_source()
    client = load("client")
    contracts = load("contracts")
    destination = sandbox.root / "published"
    job = client.BatchJob.start_preview([source], options())
    try:
        assert wait(job).report.ready
        source.write_text(HORSE.replace("raises 10 to 20", "raises 20 to 30"), encoding="utf-8")
        with pytest.raises(contracts.BatchError) as refused:
            job.save(destination)
        assert not leaks(error_text(refused.value))
    finally:
        job.close()
    assert not destination.exists() or not any(destination.rglob("*"))


def test_staged_output_altered_after_review_is_never_published(sandbox: Sandbox) -> None:
    need(*PIPELINE)
    sandbox.private_source()
    client = load("client")
    contracts = load("contracts")
    destination = sandbox.root / "published"
    job = client.BatchJob.start_preview([sandbox.sources], options())
    try:
        preview = wait(job)
        assert preview.report.ready
        [staged] = staged_outputs(preview)
        with staged.open("a", encoding="utf-8") as handle:
            handle.write(CHAT_LINES)
        with pytest.raises(contracts.BatchError) as refused:
            job.save(destination)
        assert not leaks(error_text(refused.value))
    finally:
        job.close()
    assert not destination.exists() or not any(destination.rglob("*"))


def test_cancelled_preview_is_never_exportable(sandbox: Sandbox) -> None:
    need(*PIPELINE)
    for index in range(40):
        hands = HORSE.replace("7712345090", f"7712345{index + 10:03d}")
        sandbox.source(f"{FOLDERS[0]}/{HERO} {index}.txt", hands)
    client = load("client")
    contracts = load("contracts")
    destination = sandbox.root / "published"
    job = client.BatchJob.start_preview([sandbox.sources], options())
    try:
        job.cancel()
        try:
            preview = wait(job)
        except contracts.BatchError as error:
            assert not leaks(error_text(error))
            assert error.code == "worker.cancelled"
        else:
            assert not preview.report.ready, "a cancelled batch is marked ready"
            assert preview.report.cancelled, "a cancelled batch does not say so"
            assert_shareable(preview.report)
        with pytest.raises(contracts.BatchError):
            job.save(destination)
    finally:
        job.close()
    assert not destination.exists() or not any(destination.rglob("*"))
    assert_nothing_private_left(sandbox)


def test_concurrent_runs_never_share_a_mapping(sandbox: Sandbox) -> None:
    need(*PIPELINE)
    first = sandbox.source("zzprivrunone/one.txt", HORSE)
    other_hands = [
        private_hand(h, OTHER_RUN_NAMES, tournament="8642097777")
        for h in (base.STUD_HI_HAND, base.HOLDEM_HAND, base.OMAHA_HILO_HAND)
    ]
    second = sandbox.source("zzprivruntwo/two.txt", transcript(*other_hands))
    client = load("client")
    one = client.BatchJob.start_preview([first], options())
    two = client.BatchJob.start_preview([second], options())
    try:
        left, right = wait(one), wait(two)
        assert left.report.ready
        assert right.report.ready
        assert left.staging_dir != right.staging_dir
        for preview, own, other in ((left, NAMES, OTHER_RUN_NAMES), (right, OTHER_RUN_NAMES, NAMES)):
            held = {*preview.mapping["names"], *preview.mapping["names"].values()}
            assert set(own) <= held
            assert not set(other) & held, "a run holds the other run's players"
        assert set(forward(left.mapping["tournament"], (TOURNAMENT_ID,))) == {TOURNAMENT_ID}
        assert set(forward(right.mapping["tournament"], ("8642097777",))) == {"8642097777"}
        for preview in (left, right):
            assert not tree_leaks(preview.staging_dir / "out", extra=("8642097777",))
    finally:
        one.close()
        two.close()


# ==========================================================================
# The community package and the offer text.


def build_package(sandbox: Sandbox, job, preview, selections, destination: Path, **kwargs):
    del job, sandbox
    client = load("client")
    packaging = client.BatchJob.start_package(preview, selections, destination, **kwargs)
    try:
        return wait(packaging)
    finally:
        packaging.close()


def test_package_holds_only_the_selected_hand_and_nothing_private(capfd, sandbox: Sandbox, parent_log: list) -> None:
    need(*PIPELINE, "package", "report")
    sandbox.private_source()
    client = load("client")
    contracts = load("contracts")
    package = load("package")
    archive_path = sandbox.root / "handoff.zip"
    mapping = sandbox.root / "private" / "mapping.json"
    digests = set(sandbox.digest().values())
    job = client.BatchJob.start_preview([sandbox.sources], options(mapping_path=mapping))
    try:
        preview = wait(job)
        assert preview.report.ready
        [result] = preview.report.files
        entries = package.list_hands(preview, result.ordinal)
        assert_shareable(entries)
        assert len(entries) == 3
        [chosen] = [entry for entry in entries if "hold" in entry.game.lower()]
        selections = [contracts.Selection(result.ordinal, (chosen.hand_ordinal,), "S01")]
        built = build_package(sandbox, job, preview, selections, archive_path, descriptors={})
        assert built.offer_text, "no offer text to inspect"
        shared = load("report").privacy_report(preview.report, selections)
    finally:
        job.close()
    assert_shareable(built, built.entries, built.findings, built.offer_text, shared)
    assert not leaks(archive_path.read_bytes())
    with zipfile.ZipFile(archive_path) as archive:
        members = archive.infolist()
        contents = [archive.read(info).decode("utf-8") for info in members]
    assert {info.filename for info in members} == set(built.entries)
    for info in members:
        parts = Path(info.filename).parts
        assert not info.filename.startswith(("/", "."))
        assert ".." not in parts
        assert "\\" not in info.filename
        assert "mapping" not in info.filename.lower()
        assert info.date_time[0] != 2001, "the archive carries the source mtime"
    hands = [hand for text in contents for hand in read_hands(text)]
    assert [hand["events"] for hand in hands] == [EXPECTED_HOLDEM], "a deselected or altered hand travelled"
    everything = "\n".join(contents)
    assert "3rd STREET" not in everything
    assert "[3c 4d 9s]" not in everything
    for digest in digests:
        assert digest not in everything + built.offer_text + shared, "a source fingerprint left"
    for forbidden in ("PokerStars Hand #", hands[0]["id"], hands[0]["tournament"], *hands[0]["seats"].values()):
        assert forbidden not in built.offer_text, "the offer text carries hand content"
    assert not leaks("\n".join(parent_log))
    out, err = capfd.readouterr()
    assert not leaks(out + err)
    assert_quiet_worker(sandbox)
    assert_nothing_private_left(sandbox)


def test_cancelled_or_stale_package_is_not_delivered(sandbox: Sandbox) -> None:
    need(*PIPELINE, "package")
    source = sandbox.private_source()
    client = load("client")
    contracts = load("contracts")
    cancelled, stale = sandbox.root / "cancelled.zip", sandbox.root / "stale.zip"
    job = client.BatchJob.start_preview([source], options())
    try:
        preview = wait(job)
        assert preview.report.ready
        selections = [contracts.Selection(preview.report.files[0].ordinal)]
        packaging = client.BatchJob.start_package(preview, selections, cancelled)
        try:
            packaging.cancel()
            assert_refused(lambda: wait(packaging), cancelled)
        finally:
            packaging.close()
        source.write_text(HORSE.replace("raises 10 to 20", "raises 20 to 30"), encoding="utf-8")
        assert_refused(lambda: build_package(sandbox, job, preview, selections, stale), stale)
        # Only the fingerprint sees an added chat line: the hands still compare equal.
        one_chat = f'{_A} said, "{CHAT}"\n*** SUMMARY ***'
        source.write_text(HORSE.replace("*** SUMMARY ***", one_chat, 1), encoding="utf-8")
        chatted = sandbox.root / "chatted.zip"
        assert_refused(lambda: build_package(sandbox, job, preview, selections, chatted), chatted)
    finally:
        job.close()


def test_offer_text_ignores_private_descriptors() -> None:
    need("package")
    package = load("package")
    contracts = load("contracts")
    descriptors = {"zzprivkey": HERO, "hand_id": HAND_IDS[0], "note": f"{EMAIL} {POSIX_PATH}", "path": WINDOWS_PATH}
    try:
        text = package.offer_text("S01", descriptors)
    except (contracts.BatchError, ValueError) as error:
        assert not leaks(error_text(error))
        return
    assert not leaks(text), "arbitrary descriptors reach the text meant to be posted"


def test_developer_fixture_requires_an_explicit_room(sandbox: Sandbox) -> None:
    need(*PIPELINE)
    sandbox.private_source()
    client = load("client")
    contracts = load("contracts")
    job = None
    try:
        job = client.BatchJob.start_preview([sandbox.sources], options(profile=contracts.Profile.DEVELOPER_FIXTURE))
        preview = wait(job)
        assert not preview.report.ready
    except contracts.BatchError as error:
        assert not leaks(error_text(error))
    finally:
        if job is not None:
            job.close()


# ==========================================================================
# The verifier against one altered fact at a time (M12-M19).


def verified_pair(sandbox: Sandbox, text: str):
    """A real transformation and the context that declares it."""
    need(*PIPELINE)
    sandbox.private_source(text)
    client = load("client")
    contracts = load("contracts")
    job = client.BatchJob.start_preview([sandbox.sources], options())
    try:
        preview = wait(job)
        assert preview.report.ready, "positive control: the untouched file must validate"
        [staged] = staged_outputs(preview)
        output = staged.read_text(encoding="utf-8")
        names = forward(preview.mapping["names"], NAMES)
        # The table ids are keyed as the policy chooses: follow the direction of the others.
        swapped = TOURNAMENT_ID not in preview.mapping["tournament"]
        ids = {
            kind: {v: k for k, v in preview.mapping[kind].items()} if swapped else dict(preview.mapping[kind])
            for kind in ("hand", "tournament", "table")
        }
        context = contracts.TransformContext(
            contracts.IdentityPlan(aliases=names, hero=HERO),
            contracts.IdRegistry(ids),
            preview.time_shift,
        )
        assert preview.time_shift == datetime.timedelta(0), "the requested time shift was not applied"
        ordinal = preview.report.files[0].ordinal
    finally:
        job.close()
    aliases = tuple(context.identities.aliases[name] for name in NAMES)
    return output, context, ordinal, aliases


def verdict(sandbox: Sandbox, original: str, output: str, context, ordinal: int, label: str) -> bool:
    """True when the verifier blocks ``output`` as a copy of ``original``."""
    integrity = load("integrity")
    before, failed = convert(original, sandbox.root / f"before-{label}")
    assert not failed
    after, _failed = convert(output, sandbox.root / f"after-{label}")
    try:
        findings = integrity.verify_file(
            before, after, context, before_text=original, after_text=output, file_ordinal=ordinal
        )
    except load("contracts").BatchError as error:
        assert not leaks(error_text(error))
        return True
    assert_shareable(findings)
    return load("contracts").blocks(findings)


def test_verifier_blocks_every_single_alteration(sandbox: Sandbox) -> None:
    output, context, ordinal, aliases = verified_pair(sandbox, HORSE)
    assert not verdict(sandbox, HORSE, output, context, ordinal, "control"), "positive control failed"
    survivors = []
    for label, tamper in tampers(aliases).items():
        altered = tamper(output)
        assert altered != output, f"{label} did not apply"
        if not verdict(sandbox, HORSE, altered, context, ordinal, label):
            survivors.append(label)
    assert not survivors, f"the verifier accepted: {survivors}"


def test_verifier_blocks_a_lost_discard(sandbox: Sandbox) -> None:
    output, context, ordinal, aliases = verified_pair(sandbox, DRAW)
    assert not verdict(sandbox, DRAW, output, context, ordinal, "control"), "positive control failed"
    assert [hand["events"] for hand in read_hands(output)] == [hand["events"] for hand in read_hands(DRAW)]
    altered = drop_discard(output, aliases[2])
    assert altered != output
    assert verdict(sandbox, DRAW, altered, context, ordinal, DRAW_DISCARD), "the verifier accepted a lost discard"


# ==========================================================================
# Cases added by the mutation run: each isolates one layer of a defence.


def test_policy_rewrites_the_title_and_drops_the_requester() -> None:
    """At policy level, apart from what the verifier and the converter would catch."""
    need("policies", "policy_pokerstars")
    contracts = load("contracts")
    policy = load("policies").policy_for("PokerStars")
    text = TITLE_LINES + HORSE
    facts = policy.scan(text, 0)
    assert not contracts.blocks(facts.findings)
    aliases = {name: f"p{index}x" for index, name in enumerate(facts.names)}
    context = contracts.TransformContext(contracts.IdentityPlan(aliases, HERO), contracts.IdRegistry())
    output = policy.transform(text, context, 0)
    assert output.text is not None, [finding.code for finding in output.findings]
    assert not leaks(output.text)
    title = output.text.split("\n", 1)[0]
    assert title == f"Transcript for Tournament #{read_hands(output.text)[0]['tournament']}"


@pytest.mark.parametrize("marker", ["*** HOLE CARDS ***\n", "*** 3rd STREET ***\n"], ids=["holdem", "stud"])
def test_a_hand_only_the_converter_refuses_is_never_ignored(sandbox: Sandbox, marker: str) -> None:
    need(*PIPELINE, "policies", "policy_pokerstars")
    text = HORSE.replace(marker, "", 1)
    # Positive control of the isolation: the room rules alone accept this file.
    assert not load("contracts").blocks(load("policies").policy_for("PokerStars").scan(text, 0).findings)
    _hands, failed = convert(text, sandbox.root / "control")
    assert failed
    sandbox.private_source(text)
    job = load("client").BatchJob.start_preview([sandbox.sources], options())
    try:
        preview = wait(job)
        assert not preview.report.ready
        codes = {finding.code for result in preview.report.files for finding in result.findings}
        assert "integrity.converter_rejected_hands" in codes
    finally:
        job.close()


def test_two_batches_in_one_process_share_nothing(sandbox: Sandbox) -> None:
    """Separate workers would hide state kept in a module: run the engine here."""
    need(*PIPELINE)
    engine = load("engine")
    other = transcript(
        *(private_hand(h, OTHER_RUN_NAMES, tournament="8642097777") for h in (base.STUD_HI_HAND, base.HOLDEM_HAND))
    )
    previews = []
    for label, content in (("one", HORSE), ("two", other)):
        path = sandbox.source(f"{label}/hands.txt", content)
        previews.append(engine.build_preview([path], options(), sandbox.root / f"stage-{label}"))
    first, second = previews  # pylint: disable=unbalanced-tuple-unpacking
    assert first.report.ready
    assert second.report.ready
    for preview, own, others in ((first, NAMES, OTHER_RUN_NAMES), (second, OTHER_RUN_NAMES, NAMES)):
        held = {*preview.mapping["names"], *preview.mapping["names"].values()}
        assert set(own) <= held
        assert not set(others) & held, "a batch kept the previous batch's players"
    assert len(second.mapping["tournament"]) == 1


def layer_verdicts(sandbox: Sandbox, output: str, altered: str, context, ordinal: int, label: str) -> tuple[bool, bool]:
    """(written text alone blocks, converter hands alone block) for one alteration."""
    integrity = load("integrity")
    blocks = load("contracts").blocks
    before, _ = convert(HORSE, sandbox.root / f"b-{label}")
    good, _ = convert(output, sandbox.root / f"g-{label}")
    bad, _ = convert(altered, sandbox.root / f"a-{label}")
    common = {"before_text": HORSE, "file_ordinal": ordinal}
    text_only = integrity.verify_file(before, good, context, after_text=altered, **common)
    good, _ = convert(output, sandbox.root / f"h-{label}")
    before, _ = convert(HORSE, sandbox.root / f"c-{label}")
    hands_only = integrity.verify_file(before, bad, context, after_text=output, **common)
    return blocks(text_only), blocks(hands_only)


#: Alterations the parsed hands reveal by themselves. A payout moved on its action line alone and a
#: repeated return are not among them: only the text comparison holds those two.
SEEN_BY_THE_CONVERTER = {
    "M12-hand-dropped",
    "M13-actors-swapped",
    "M14-card-changed",
    "M15-private-card-exposed",
    "M16-amount-changed",
}


def test_each_verifier_layer_blocks_on_its_own(sandbox: Sandbox) -> None:
    output, context, ordinal, aliases = verified_pair(sandbox, HORSE)
    text_missed, hands_missed = [], []
    for label, tamper in tampers(aliases).items():
        by_text, by_hands = layer_verdicts(sandbox, output, tamper(output), context, ordinal, label)
        if not by_text:
            text_missed.append(label)
        if not by_hands and label in SEEN_BY_THE_CONVERTER:
            hands_missed.append(label)
    assert not text_missed, f"the text comparison accepted: {text_missed}"
    assert not hands_missed, f"the converter comparison accepted: {hands_missed}"


CLUB_AND_TICKET = transcript(
    with_line(STUD, f"{HERO} wins a 'zzprivticket' ticket\n").replace(
        f": Tournament #{TOURNAMENT_ID}", f": {{zzprivclub}} Tournament #{TOURNAMENT_ID}"
    ),
    HOLDEM,
    OMAHA,
)


def test_club_and_ticket_names_and_source_dates_leave_the_copy(sandbox: Sandbox) -> None:
    """With the default options the dates move by whole weeks and keep their spacing."""
    need(*PIPELINE)
    sandbox.private_source(CLUB_AND_TICKET)
    contracts = load("contracts")
    job = load("client").BatchJob.start_preview([sandbox.sources], contracts.BatchOptions())
    try:
        preview = wait(job)
        assert preview.report.ready, [f.code for result in preview.report.files for f in result.findings]
        [staged] = staged_outputs(preview)
        output = staged.read_text(encoding="utf-8")
    finally:
        job.close()
    assert not leaks(output)
    written = re.findall(r"- (\d{4}/\d{2}/\d{2} \d{1,2}:\d{2}:\d{2}) ET", output)
    moved = [datetime.datetime.strptime(value, "%Y/%m/%d %H:%M:%S") for value in written]  # noqa: DTZ007
    first = datetime.datetime(2024, 1, 15, 12, 0, 0)  # noqa: DTZ001
    shift = moved[0] - first
    assert shift < datetime.timedelta(0)
    assert not shift % datetime.timedelta(weeks=1)
    assert [value - moved[0] for value in moved] == [datetime.timedelta(minutes=m) for m in (0, 3, 7)]


def test_package_of_a_file_with_private_chat_carries_none_of_it(sandbox: Sandbox) -> None:
    need(*PIPELINE, "package", "report")
    sandbox.private_source(next(content for name, content, _ in VARIANTS if name == "chat"))
    contracts = load("contracts")
    archive_path = sandbox.root / "chat.zip"
    job = load("client").BatchJob.start_preview([sandbox.sources], options())
    try:
        preview = wait(job)
        assert preview.report.ready
        selections = [contracts.Selection(preview.report.files[0].ordinal, None, "S01")]
        built = build_package(sandbox, job, preview, selections, archive_path, descriptors={})
        shared = load("report").privacy_report(preview.report, selections)
    finally:
        job.close()
    assert built.offer_text, "no offer text to inspect"
    assert not leaks(archive_path.read_bytes())
    assert_shareable(built, built.entries, built.findings, built.offer_text, shared)
    with zipfile.ZipFile(archive_path) as archive:
        members = {name: archive.read(name).decode("utf-8") for name in archive.namelist()}
    assert "manifest.json" in members
    assert sum(len(read_hands(text)) for name, text in members.items() if name != "manifest.json") == 3
    assert_nothing_private_left(sandbox)


# A player may be called like a transcript heading, and an archive indents its lines.

HEADING_NAMES = ("requested by zzpriv", "Requester", HERO, NAMES[3], NAMES[4])


def test_a_player_named_like_a_heading_keeps_every_action(sandbox: Sandbox) -> None:
    need(*PIPELINE)
    hands = (private_hand(h, HEADING_NAMES) for h in (base.STUD_HI_HAND, base.HOLDEM_HAND, base.OMAHA_HILO_HAND))
    text = f"Requested by: {EMAIL}\n{TITLE_LINES}{transcript(*hands)}"
    for name in HEADING_NAMES[:2]:
        assert f"\n{name}: " in text, "the corpus gives this player no action"
    sandbox.private_source(text)
    job = load("client").BatchJob.start_preview([sandbox.sources], options())
    try:
        preview = wait(job)
        assert preview.report.ready, [f.code for result in preview.report.files for f in result.findings]
        [staged] = staged_outputs(preview)
        output = staged.read_text(encoding="utf-8")
    finally:
        job.close()
    assert_same_poker(output)
    assert not leaks(output, ("requester", "requested by"))


def test_a_selection_from_an_archive_is_readable_on_its_own(sandbox: Sandbox) -> None:
    need(*PIPELINE, "package")
    indented = "\n".join(" " + line if line else "" for line in HOLDEM.split("\n"))
    read, failed = convert(indented, sandbox.root / "control")
    assert failed or not read, "positive control: the converter reads indented hands"
    sandbox.private_source(base.archived(HORSE))
    contracts = load("contracts")
    package = load("package")
    archive_path = sandbox.root / "partial.zip"
    job = load("client").BatchJob.start_preview([sandbox.sources], options())
    try:
        preview = wait(job)
        assert preview.report.ready, [f.code for result in preview.report.files for f in result.findings]
        [staged] = staged_outputs(preview)
        lines = [line.removeprefix(" ") for line in staged.read_text("utf-8").split("\n")]
        assert_same_poker("\n".join(line for line in lines if not line.startswith("*********** # ")))
        [result] = preview.report.files
        [chosen] = [entry for entry in package.list_hands(preview, result.ordinal) if "hold" in entry.game.lower()]
        selections = [contracts.Selection(result.ordinal, (chosen.hand_ordinal,), "S01")]
        built = build_package(sandbox, job, preview, selections, archive_path, descriptors={})
    finally:
        job.close()
    assert not leaks(archive_path.read_bytes())
    with zipfile.ZipFile(archive_path) as archive:
        [member] = [archive.read(name).decode("utf-8") for name in built.entries if name != "manifest.json"]
    assert not [line for line in member.split("\n") if line.startswith(" ")], "the member is still indented"
    assert [hand["events"] for hand in read_hands(member)] == [EXPECTED_HOLDEM]
    read, failed = convert(member, sandbox.root / "member")
    assert (len(read), failed) == (1, 0)


def test_the_command_line_leaves_a_batch_mapping_alone(sandbox: Sandbox) -> None:
    need(*PIPELINE)
    from fpdb_3_legacy.anonymize_hh import Mapping

    mapping = sandbox.root / "private" / "mapping.json"
    sandbox.private_source()
    job = load("client").BatchJob.start_preview([sandbox.sources], options(mapping_path=mapping))
    try:
        assert wait(job).report.ready
        job.save(sandbox.root / "published")
    finally:
        job.close()
    kept = mapping.read_bytes()
    with pytest.raises(ValueError, match="batch"):
        Mapping.load(mapping)
    assert mapping.read_bytes() == kept
