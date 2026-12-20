"""The replayer's actions and streets are shown in French, and stay English keys in the code (#1116).

The replay states, the colours and the glyphs compare ``player.action`` and the
street names, so only the words drawn may change with the language.
"""

from __future__ import annotations

from collections.abc import Iterator
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest

from fpdb_3_legacy import i18n_compile
from fpdb_3_legacy.replay_history import (
    ACTION_STYLES,
    action_style,
    format_history_amount,
    phase_label,
    replay_history_entries,
)
from fpdb_3_legacy.replay_labels import action_label, seat_result, step_heading, street_label
from fpdb_3_legacy.replayer_panel import bet_section

FRENCH = Path(__file__).resolve().parent.parent / "locale" / "fpdb-fr_FR.po"


@pytest.fixture
def _french(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """The French catalogue behind the builtin ``_``, put back after the test."""
    messages = i18n_compile.parse_po(FRENCH)
    monkeypatch.setattr("builtins._", lambda text: messages.get(text, text), raising=False)
    yield


@pytest.fixture
def _english(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.delattr("builtins._", raising=False)
    yield


ACTIONS = [
    ("folds", "folds", "passe"),
    ("checks", "checks", "check"),
    ("calls", "calls", "paye"),
    ("bets", "bets", "mise"),
    ("raises", "raises", "relance"),
    ("ante", "ante", "ante"),
    ("small blind", "small blind", "petite blinde"),
    ("secondsb", "small blind", "petite blinde"),
    ("big blind", "big blind", "grosse blinde"),
    ("both", "both blinds", "deux blindes"),
    ("bringin", "bring-in", "bring-in"),
    ("discards 2", "discards 2", "jette 2"),
    ("stands pat", "stands pat", "reste servi"),
    ("collected", "collected", "gagne"),
    ("something new", "something new", "something new"),
    (None, "", ""),
]

STREETS = [
    ("PREFLOP", "Preflop", "Préflop"),
    ("FLOP", "Flop", "Flop"),
    ("FLOP2", "Flop 2", "Flop 2"),
    ("DEAL", "Deal", "Donne"),
    ("DRAWTWO", "Draw 2", "Tirage 2"),
    ("THIRD", "Third", "3e rue"),
    ("SEVENTH", "Seventh", "7e rue"),
    ("SOMETHING", "Something", "Something"),
    (None, "Start", "Début"),
]


@pytest.mark.parametrize(("key", "english", "_shown"), ACTIONS)
@pytest.mark.usefixtures("_english")
def test_an_action_in_english(key: str | None, english: str, _shown: str) -> None:
    assert action_label(key) == english


@pytest.mark.parametrize(("key", "_english_word", "french"), ACTIONS)
@pytest.mark.usefixtures("_french")
def test_an_action_in_french(key: str | None, _english_word: str, french: str) -> None:
    assert action_label(key) == french


@pytest.mark.parametrize(("key", "english", "_shown"), STREETS)
@pytest.mark.usefixtures("_english")
def test_a_street_in_english(key: str | None, english: str, _shown: str) -> None:
    assert street_label(key) == english


@pytest.mark.parametrize(("key", "_english_word", "french"), STREETS)
@pytest.mark.usefixtures("_french")
def test_a_street_in_french(key: str | None, _english_word: str, french: str) -> None:
    assert street_label(key) == french


@pytest.mark.usefixtures("_french")
def test_the_lines_around_the_table_in_french() -> None:
    assert step_heading("PREFLOP", 2, 14) == "PRÉFLOP  ·  action 3/14"
    assert seat_result(hi_winner=True, lo_winner=True) == "Gagnant HI / Gagnant LO"
    assert phase_label("FLOP1") == "Flop distribué (run 1)"
    section = bet_section("alice", "raises", bet_pct=Decimal(50), mdf_pct=None, fold_equity_pct=None, multiway=False)
    assert section.title == "alice relance"


def _player(name: str, stack: int, chips: int, action: str | None, *, allin: bool = False) -> SimpleNamespace:
    return SimpleNamespace(
        name=name, stack=Decimal(stack), chips=Decimal(chips), action=action, justacted=bool(action), allin=allin
    )


def _state(player: SimpleNamespace, street: str, *, ended: bool = False) -> SimpleNamespace:
    return SimpleNamespace(street=street, board={}, players={player.name: player}, ended=ended)


@pytest.mark.usefixtures("_french")
def test_the_history_reads_french_and_carries_english_verbs() -> None:
    states = [
        _state(_player("alice", 100, 0, None), "PREFLOP"),
        _state(_player("alice", 98, 2, "big blind"), "PREFLOP"),
        _state(_player("alice", 70, 30, "raises"), "PREFLOP"),
        _state(_player("alice", 0, 100, "calls", allin=True), "PREFLOP"),
        _state(_player("alice", 0, 200, "collected"), "PREFLOP", ended=True),
    ]
    entries = replay_history_entries(states, "play")
    two, thirty, seventy, pot = (format_history_amount(amount, "play") for amount in (2, 30, 70, 200))

    assert [entry.text for entry in entries] == [
        "Préflop",
        f"alice : poste la grosse blinde {two}",
        f"alice : relance à {thirty}",
        f"alice : paye {seventy} (tapis)",
        "Main terminée",
        f"alice : gagne {pot}",
    ]
    assert [entry.action for entry in entries] == [None, "big blind", "raises", "calls", None, "collected"]
    assert action_style(entries[2].action) is ACTION_STYLES["raises"]
