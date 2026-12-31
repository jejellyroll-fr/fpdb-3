"""Independent synthetic chip ledgers for PokerNow hands."""

import csv
from decimal import Decimal
from io import StringIO

import pytest

from fpdb_3_legacy.pokernow_csv import read_pokernow_csv
from fpdb_3_legacy.pokernow_ledger import LedgerError, validate_pokernow_ledger


def block(events):
    stream = StringIO(newline="")
    writer = csv.writer(stream)
    writer.writerow(["entry", "order"])
    entries = [
        '-- starting hand #1 (id: hand1) (No Limit Texas Hold\'em) (dealer: "Alpha") --',
        *events, "-- ending hand #1 --",
    ]
    writer.writerows((entry, index) for index, entry in enumerate(entries))
    stream.seek(0)
    return read_pokernow_csv(stream).hands[0]


TWO = 'Player stacks: #1 "Alpha @ a" (10) | #2 "Beta @ b" (20)'
POSTS = ['"Alpha @ a" posts a small blind of 1', '"Beta @ b" posts a big blind of 2']


def test_folded_pot_has_native_net():
    ledger = validate_pokernow_ledger(block([
        TWO, *POSTS, '"Alpha @ a" folds', 'Uncalled bet of 1 returned to "Beta @ b"',
        '"Beta @ b" collected 2 from pot',
    ]))
    assert ledger.net == {"Alpha @ a": Decimal(-1), "Beta @ b": Decimal(1)}
    assert [a.kind for a in ledger.actions] == ["small blind", "big blind", "fold", "return", "collect"]


def test_all_in_and_uncalled_return():
    ledger = validate_pokernow_ledger(block([
        TWO, *POSTS, '"Alpha @ a" raises to 10 and go all in',
        '"Beta @ b" raises to 20 and go all in', 'Uncalled bet of 10 returned to "Beta @ b"',
        "Flop: [J♥, 6♣, 7♣]", "Turn: J♥, 6♣, 7♣ [10♦]", "River: J♥, 6♣, 7♣, 10♦ [A♠]",
        '"Alpha @ a" collected 20 from pot with a pair',
    ]))
    assert ledger.net == {"Alpha @ a": Decimal(10), "Beta @ b": Decimal(-10)}
    assert ledger.board == ("J♥", "6♣", "7♣", "T♦", "A♠")


def test_split_main_and_side_pot():
    seats = 'Player stacks: #1 "Alpha @ a" (5) | #2 "Beta @ b" (10) | #3 "Alpha @ c" (10)'
    ledger = validate_pokernow_ledger(block([
        seats, *POSTS, '"Alpha @ c" raises to 10 and go all in',
        '"Alpha @ a" calls 5 and go all in', '"Beta @ b" calls 10 and go all in',
        "Flop: [J♥, 6♣, 7♣]", "Turn: J♥, 6♣, 7♣ [10♦]", "River: J♥, 6♣, 7♣, 10♦ [A♠]",
        '"Beta @ b" collected 10 from pot', '"Alpha @ a" collected 7.5 from pot',
        '"Alpha @ c" collected 7.5 from pot',
    ]))
    assert ledger.net == {"Alpha @ a": Decimal("2.5"), "Beta @ b": Decimal(0), "Alpha @ c": Decimal("-2.5")}


@pytest.mark.parametrize(
    ("events", "reason"),
    [
        ([TWO, *POSTS, '"Alpha @ a" folds', '"Alpha @ a" collected 3 from pot'], "folded_player_award"),
        ([TWO, *POSTS, '"Alpha @ a" folds', '"Beta @ b" collected 3 from pot'], "unreturned_excess"),
        ([TWO, *POSTS, '"Alpha @ a" calls 1.5'], "incomplete_call"),
        ([TWO, *POSTS, '"Alpha @ a" raises to 100'], "invalid_commitment"),
        ([TWO, *POSTS, '"Alpha @ other" folds'], "unknown_or_changed_identity"),
        ([TWO, *POSTS, '"Alpha @ a" goes away'], "unrecognized_action"),
        ([TWO, *POSTS, "Flop: [J♥, J♥, 7♣]"], "invalid_board"),
        ([TWO, *POSTS, '"Alpha @ a" calls 2', '"Beta @ b" collected 4 from pot'], "incomplete_showdown"),
    ],
)
def test_invalid_ledgers_are_rejected_without_private_text(events, reason):
    with pytest.raises(LedgerError, match=reason) as error:
        validate_pokernow_ledger(block(events))
    assert "Alpha" not in str(error.value)


def test_missing_call_cannot_be_hidden_by_later_bets():
    events = [
        TWO, *POSTS, "Flop: [J♥, 6♣, 7♣]", '"Alpha @ a" bets 1',
        '"Beta @ b" folds', '"Alpha @ a" collected 4 from pot',
    ]
    with pytest.raises(LedgerError, match="unresolved_street"):
        validate_pokernow_ledger(block(events))


def test_matched_chips_cannot_be_returned():
    events = [
        TWO, *POSTS, '"Alpha @ a" calls 2',
        'Uncalled bet of 1 returned to "Alpha @ a"',
    ]
    with pytest.raises(LedgerError, match="invalid_return"):
        validate_pokernow_ledger(block(events))
