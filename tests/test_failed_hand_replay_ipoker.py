"""iPoker hands that fail during an import, replayed and retried right.

Seen on Bwin.fr (2026-11-28): the first hands of a session the hero only
watched are fully anonymous ("Player <seat>") and are set aside as partial
until a named hand says who sat where. Three things went wrong around them:

- The auto-import rewind of an unfinished last hand stopped 7 characters past
  its start: iPoker's splitter consumes the closing ``</game>``, which the
  rewind never gave back. The next read began inside the hand
  (``ersion="1.0"...`` for the first one, ``ecode="..."`` for a later one).
- A later hand was captured for the Parser Debugger without the session
  header that holds the game type: replayed, it failed on "could not
  determine game type" instead of its real reason.
- The Parser Debugger called the partial hand a crash that "would stop the
  importer": it compared the exception's name with a pre-rename alias.

The session is the anonymized ChampionPoker cash fixture: its first five
hands were played without the hero, the last three with.
"""

from __future__ import annotations

import re
import shutil
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from fpdb_3_legacy.Configuration import Config
from fpdb_3_legacy.Exceptions import FpdbHandPartial
from fpdb_3_legacy.failed_hand_debug import FailedHandRegistry
from fpdb_3_legacy.iPoker.base import iPoker
from fpdb_3_legacy.parser_debug import debug_parse_text

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "regression-test-files/cash/iPoker/Flop/PLO-EUR-0.02-0.04-202611.ChampionPoker.anonymous.seats.xml"
TEXT = FIXTURE.read_text(encoding="utf-8").replace("\r\n", "\n")
HEADER = TEXT[: TEXT.index(" <game ")]
GAMES = re.findall(r" <game gamecode=.*?</game>\n", TEXT, re.DOTALL)
ANONYMOUS = GAMES[:5]  # the hero not dealt in: every seat is "Player <seat>"
NAMED = GAMES[5:]


def session(games: list[str], *, crlf: bool = True) -> str:
    """An iPoker session file as the client writes it, ``crlf`` as on Windows and macOS."""
    text = HEADER + "".join(games) + "</session>\n"
    return text.replace("\n", "\r\n") if crlf else text


def gamecode(game: str) -> str:
    return re.search(r'gamecode="(\d+)"', game).group(1)


def converter(path: Path, index: int = 0) -> iPoker:
    config = MagicMock()
    config.supported_sites = {"iPoker": SimpleNamespace(network="iPoker")}
    hhc = iPoker(
        config,
        in_path=str(path),
        index=index,
        autostart=False,
        starsArchive=False,
        ftpArchive=False,
        sitename="iPoker",
    )
    hhc.setAutoPop(True)
    return hhc


def test_the_fixture_has_the_hands_these_tests_need() -> None:
    assert len(ANONYMOUS) == 5 and len(NAMED) == 3
    assert all('name="Player ' in game for game in ANONYMOUS)
    assert all('name="Hero"' in game for game in NAMED)


# --------------------------------------------------------------------------
# Auto import: where the next read starts
# --------------------------------------------------------------------------


@pytest.mark.parametrize("crlf", [True, False])
def test_an_unfinished_first_hand_is_read_again_from_the_start_of_the_file(tmp_path, crlf) -> None:
    path = tmp_path / "session.xml"
    path.write_bytes(session(ANONYMOUS[:1], crlf=crlf).encode("utf-8"))

    hhc = converter(path)
    hhc.start()

    assert hhc.index == 0
    # The client rewrites the file with one more game: the retry reads it whole.
    path.write_bytes(session(ANONYMOUS[:2], crlf=crlf).encode("utf-8"))
    assert path.read_bytes().decode("utf-8")[hhc.index :].startswith('<?xml version="1.0"')


@pytest.mark.parametrize("crlf", [True, False])
def test_an_unfinished_later_hand_is_read_again_from_its_first_line(tmp_path, monkeypatch, crlf) -> None:
    path = tmp_path / "session.xml"
    path.write_bytes(session(NAMED[:2], crlf=crlf).encode("utf-8"))
    hhc = converter(path)
    unfinished = gamecode(NAMED[1])
    process_hand = hhc.processHand

    def still_being_written(text):
        if f'gamecode="{unfinished}"' in text:
            raise FpdbHandPartial("the client has not finished writing this hand")
        return process_hand(text)

    monkeypatch.setattr(hhc, "processHand", still_being_written)
    monkeypatch.setattr(hhc.error_handler, "should_reset_file_position", lambda *_: True)

    hhc.start()

    assert [hand.handid for hand in hhc.getProcessedHands()] == [gamecode(NAMED[0])]
    rest = path.read_bytes().decode("utf-8")[hhc.index :]
    assert rest.lstrip().startswith(f'<game gamecode="{unfinished}">')


def test_a_session_read_to_its_end_picks_up_the_next_hand_whole(tmp_path) -> None:
    path = tmp_path / "session.xml"
    path.write_bytes(session(NAMED[:1]).encode("utf-8"))
    first = converter(path)
    first.start()
    assert [hand.handid for hand in first.getProcessedHands()] == [gamecode(NAMED[0])]

    path.write_bytes(session(NAMED[:2]).encode("utf-8"))
    second = converter(path, index=first.index)
    second.start()

    assert (second.numErrors, second.numPartial) == (0, 0)
    assert [hand.handid for hand in second.getProcessedHands()] == [gamecode(NAMED[1])]


# --------------------------------------------------------------------------
# The Parser Debugger replay
# --------------------------------------------------------------------------


@pytest.fixture(scope="module")
def config(tmp_path_factory) -> Config:
    path = tmp_path_factory.mktemp("config") / "HUD_config.xml"
    shutil.copyfile(ROOT / "HUD_config.xml", path)
    return Config(file=str(path))


def captured(tmp_path: Path, games: list[str]) -> list:
    """The failed hands an import of ``games`` leaves for the Parser Debugger."""
    path = tmp_path / "session.xml"
    path.write_bytes(session(games).encode("utf-8"))
    registry = FailedHandRegistry(tmp_path / "failed_hands.json")
    hhc = converter(path)
    hhc.setAutoPop(False)
    hhc.failed_hand_callback = lambda **record: registry.add(
        site="iPoker", converter="iPoker", source=str(path), mode="auto", **record
    )
    hhc.start()
    return sorted(registry.entries(), key=lambda entry: entry.hand_index)


def test_every_failed_hand_is_captured_with_the_session_header(tmp_path) -> None:
    entries = captured(tmp_path, ANONYMOUS[:2])

    assert [entry.hand_index for entry in entries] == [1, 2]
    for entry in entries:
        assert entry.replay_text.count("<gametype>") == 1
        assert entry.replay_text.count("<session ") == 1
    # The first hand already carries the header: it is not doubled.
    assert entries[0].replay_text == entries[0].raw_text


def test_a_later_failed_hand_replays_to_its_real_failure(tmp_path, config) -> None:
    second = captured(tmp_path, ANONYMOUS[:2])[1]

    report = debug_parse_text(second.replay_text, config)

    [hand] = report.hands
    assert hand.status == "partial"
    assert "fully anonymous" in hand.error
    kinds = {diagnostic.kind for diagnostic in report.diagnostics}
    assert "GameTypeUnknown" not in kinds


def test_a_partial_hand_is_not_reported_as_a_crash(config) -> None:
    report = debug_parse_text(session(ANONYMOUS[:1]), config)

    [hand] = report.hands
    assert hand.status == "partial"
    [diagnostic] = [item for item in report.diagnostics if item.kind == "Partial"]
    assert "importer would stop" not in diagnostic.message
    assert not [item for item in report.diagnostics if item.kind == "Crash"]
