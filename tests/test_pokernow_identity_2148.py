"""Explicit, session-scoped PokerNow ID changes."""

import csv
from io import StringIO

import pytest

from fpdb_3_legacy.pokernow_csv import read_pokernow_csv
from fpdb_3_legacy.pokernow_identity import PlayerIdentities
from fpdb_3_legacy.pokernow_ledger import LedgerError, validate_pokernow_ledger


def read(entries):
    stream = StringIO(newline="")
    writer = csv.writer(stream)
    writer.writerow(["entry", "order"])
    writer.writerows((entry, index) for index, entry in enumerate(entries))
    stream.seek(0)
    return read_pokernow_csv(stream)


START = '-- starting hand #1 (id: hand1) (No Limit Texas Hold\'em) (dealer: "Alpha") --'
END = "-- ending hand #1 --"
STACKS = 'Player stacks: #1 "Same @ a" (10) | #2 "Same @ b" (10)'


def test_explicit_change_inside_hand_keeps_seat_and_distinct_names():
    result = read([
        START, STACKS, '"Same @ a" posts a small blind of 1', '"Same @ b" posts a big blind of 2',
        'The player "Renamed @ c" changed the ID from a to c.',
        '"Renamed @ c" folds', 'Uncalled bet of 1 returned to "Same @ b"',
        '"Same @ b" collected 2 from pot', END,
    ])
    ledger = validate_pokernow_ledger(result.hands[0], result.identities)
    assert [seat.source_id for seat in ledger.seats] == ["a", "b"]
    assert ledger.net == {"Same @ a": -1, "Same @ b": 1}
    assert ledger.actions[2].player == "Same @ a"


def test_changes_outside_hand_apply_to_later_snapshots():
    result = read([
        'The player "New @ c" changed the ID from b to c',
        'The player "New @ b" changed the ID from a to b',
        START, 'Player stacks: #1 "New @ c" (10) | #2 "Other @ z" (10)',
        '"New @ c" posts a small blind of 1', '"Other @ z" posts a big blind of 2',
        '"New @ c" folds', 'Uncalled bet of 1 returned to "Other @ z"',
        '"Other @ z" collected 2 from pot', END,
    ])
    ledger = validate_pokernow_ledger(result.hands[0], result.identities)
    assert ledger.seats[0].source_id == "a"
    assert ledger.seats[1].source_id == "z"


@pytest.mark.parametrize(
    "second",
    [
        'The player "A @ a" changed the ID from b to a',
        'The player "A @ c" changed the ID from a to c',
        'The player "A @ b" changed the ID from z to b',
        'The player "A @ z" changed the ID from a to b',
    ],
)
def test_conflicting_changes_are_rejected(second):
    identities = PlayerIdentities()
    assert identities.observe('The player "A @ b" changed the ID from a to b')
    with pytest.raises(ValueError) as error:
        identities.observe(second)
    assert "A @" not in str(error.value)


def test_same_name_never_links_unrelated_ids():
    result = read([START, STACKS, '"Same @ c" folds', END])
    with pytest.raises(LedgerError, match="unknown_or_changed_identity"):
        validate_pokernow_ledger(result.hands[0], result.identities)
    assert result.identities.resolve("Same @ a") != result.identities.resolve("Same @ b")
