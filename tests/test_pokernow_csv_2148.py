"""Synthetic PokerNow CSV boundaries and ordering."""

import csv
from datetime import UTC, datetime
from io import StringIO

import pytest

from fpdb_3_legacy.pokernow_csv import read_pokernow_csv


def start(number=1, source="source1", game="No Limit Texas Hold'em"):
    return f'-- starting hand #{number} (id: {source}) ({game}) (dealer: "Alpha") --'


STACKS = 'Player stacks: #1 "Alpha @ a1" (100) | #2 "Bêta, B @ b2" (100)'


def csv_stream(entries, *, ordered=False, reverse=False):
    stream = StringIO(newline="")
    writer = csv.writer(stream)
    writer.writerow(["entry", "at", "order"] if ordered else ["entry"])
    rows = [
        [entry, "2026-01-15T23:30:00-02:00", str(index)] if ordered else [entry]
        for index, entry in enumerate(entries)
    ]
    writer.writerows(reversed(rows) if reverse else rows)
    stream.seek(0)
    return stream


def test_ordered_csv_preserves_events_and_utc_without_chat():
    entries = [
        start(), STACKS, '"Alpha @ a1" posts a small blind of 1',
        'Chat: private message', '"Bêta, B @ b2" posts a big blind of 2',
        '"Alpha @ a1" folds', '"Bêta, B @ b2" collected 3 from pot', '-- ending hand #1 --',
    ]
    result = read_pokernow_csv(csv_stream(entries, ordered=True, reverse=True))
    assert len(result.hands) == 1
    hand = result.hands[0]
    assert hand.started_at == datetime(2026, 1, 16, 1, 30, tzinfo=UTC)
    assert hand.dealer == "Alpha"
    assert len(hand.events) == 5
    assert hand.unrecognized == 1
    assert all("private message" not in event.entry for event in hand.events)
    assert "Bêta" not in repr(hand)


def test_one_column_reverse_and_unknown_time():
    entries = [start(), STACKS, '"Alpha @ a1" checks', '-- ending hand #1 --']
    result = read_pokernow_csv(csv_stream(entries, reverse=True))
    assert result.hands[0].started_at is None
    assert result.hands[0].events[-1].entry.endswith("checks")


def test_missing_end_and_wrong_end_never_absorb_next_hand():
    entries = [
        start(), STACKS, start(2, "source2"), STACKS, "-- ending hand #99 --",
        start(3, "source3"), STACKS, "-- ending hand #3 --",
        start(4, "source4"), STACKS,
    ]
    result = read_pokernow_csv(csv_stream(entries, ordered=True))
    assert [hand.number for hand in result.hands] == [3]
    assert result.incomplete == 3


def test_duplicate_and_conflicting_source_ids_are_separate():
    first = [start(), STACKS, '"Alpha @ a1" folds', "-- ending hand #1 --"]
    conflict = [start(), STACKS, '"Alpha @ a1" checks', "-- ending hand #1 --"]
    result = read_pokernow_csv(csv_stream(first + first + conflict, ordered=True))
    assert not result.hands
    assert (result.duplicates, result.conflicts) == (1, 1)


def test_unsupported_game_and_missing_stacks_are_rejected():
    entries = [
        start(game="Pot Limit Omaha"), STACKS, "-- ending hand #1 --",
        start(2, "source2"), '"Alpha @ a1" checks', "-- ending hand #2 --",
    ]
    result = read_pokernow_csv(csv_stream(entries))
    assert not result.hands
    assert (result.unsupported, result.incomplete) == (1, 1)


@pytest.mark.parametrize(
    "contents",
    [
        "name,value\\nA,1\\n",
        "entry,entry\\na,b\\n",
        "entry,order\\na,1\\nb,1\\n",
        "entry,order\\na,nope\\n",
        "entry\\na,b\\n",
    ],
)
def test_invalid_csv_is_rejected(contents):
    with pytest.raises(ValueError):
        read_pokernow_csv(StringIO(contents.replace("\\n", "\n")))


def test_unzoned_clock_is_never_assumed_utc():
    stream = StringIO(newline="")
    writer = csv.writer(stream)
    writer.writerow(["entry", "at"])
    for entry in [start(), STACKS, "-- ending hand #1 --"]:
        writer.writerow([entry, "2026-01-15T21:00:00"])
    stream.seek(0)
    assert read_pokernow_csv(stream).hands[0].started_at is None


def test_duplicate_seats_do_not_establish_a_hand():
    entries = [start(), 'Player stacks: #1 "Alpha" (100) | #1 "Beta" (100)', "-- ending hand #1 --"]
    result = read_pokernow_csv(csv_stream(entries))
    assert not result.hands
    assert result.incomplete == 1


@pytest.mark.parametrize("reverse", [False, True])
def test_partial_edge_hand_does_not_reverse_complete_hands(reverse):
    entries = ["-- ending hand #1 --", start(2, "source2"), STACKS, "-- ending hand #2 --", start(3, "source3"), STACKS]
    result = read_pokernow_csv(csv_stream(entries, reverse=reverse))
    assert [hand.number for hand in result.hands] == [2]
    assert result.incomplete == 1


def test_ambiguous_boundary_direction_is_rejected():
    with pytest.raises(ValueError, match="Ambiguous"):
        read_pokernow_csv(csv_stream([start(), STACKS, "-- ending hand #1 --", start()]))
