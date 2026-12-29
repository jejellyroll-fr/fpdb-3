"""Compare forced posts at the native seat boundary before voluntary betting."""

from copy import copy
from decimal import Decimal
from types import SimpleNamespace

import pytest

from fpdb_3_legacy.native_settlement_evidence import compare_forced_seat_contributions
from fpdb_3_legacy.WinamaxToFpdb import Winamax
from tests.test_winamax_blind_accounting_1591 import CASES, ROOT, Config, reorder_posts

# Independently read from each native seat list and its blind lines.
# Values are (live, common) in euro cents, including seats with no post.
EXPECTED = (
    {1: (0, 0), 2: (0, 200), 3: (0, 0), 4: (200, 0), 5: (400, 0)},
    {1: (400, 0), 2: (0, 0), 3: (0, 0), 4: (0, 200), 5: (0, 0), 6: (200, 0)},
    {1: (0, 0), 2: (0, 0), 3: (100, 0), 4: (200, 0), 5: (200, 100)},
)


@pytest.mark.parametrize("index", range(len(CASES)))
@pytest.mark.parametrize("reordered", [False, True], ids=["native", "synthetic"])
def test_winamax_forced_posts_by_source_seat(tmp_path, monkeypatch, index, reordered):
    text = (ROOT / CASES[index][0]).read_text(encoding="utf-8").split("\n\n")[0] + "\n"
    if reordered:
        text = reorder_posts(text)
    path = tmp_path / "hand.txt"
    path.write_text(text, encoding="utf-8")
    read_blinds = Winamax.readBlinds
    snapshots = []

    def capture(parser, hand):
        read_blinds(parser, hand)
        snapshot = copy(hand)
        snapshot.pot = SimpleNamespace(committed=dict(hand.pot.committed), common=dict(hand.pot.common))
        snapshot._source_seats = tuple(hand._source_seats)
        snapshot._verified_source_seats = dict(hand._verified_source_seats)
        snapshots.append(snapshot)

    monkeypatch.setattr(Winamax, "readBlinds", capture)
    list(Winamax(config=Config(), in_path=str(path), autostart=True).getProcessedHands())
    (snapshot,) = snapshots
    expected = EXPECTED[index]
    source = "Winamax cash EUR"
    result = compare_forced_seat_contributions(snapshot, expected, source=source)
    assert (result.status, result.residual, result.component_differences) == ("balanced", 0, ())

    if index == 0:
        # Move the out-of-position SB to the other SB without changing the pot.
        snapshot.pot.common["Incognito 2"] -= Decimal(2)
        snapshot.pot.committed["Incognito 4"] += Decimal(2)
        result = compare_forced_seat_contributions(snapshot, expected, source=source)
        assert (result.status, result.reason, result.residual) == ("conflicting", "forced_seat_mismatch", 0)
        assert result.component_differences == ((2, 0, 0, 200, 0), (4, 200, 400, 0, 0))
        snapshot.pot.common["Incognito 2"] += Decimal(2)
        snapshot.pot.committed["Incognito 4"] -= Decimal(2)
        assert compare_forced_seat_contributions(snapshot, expected, source=source).status == "balanced"
        snapshot._verified_source_seats["Incognito 2"] = None
        assert compare_forced_seat_contributions(snapshot, expected, source=source).reason == "unverified_seat"


def test_same_seat_live_common_split_is_checked():
    hand = SimpleNamespace(
        _source_seats=((1, "A", "100", False),),
        _verified_source_seats={"A": 1},
        pot=SimpleNamespace(committed={"A": Decimal("2")}, common={"A": Decimal("1")}),
    )
    result = compare_forced_seat_contributions(hand, {1: (100, 200)}, source="synthetic")
    assert (result.reason, result.residual) == ("forced_seat_mismatch", 0)
    assert result.component_differences == ((1, 100, 200, 200, 100),)
    hand.pot.committed["A"] = Decimal("-1")
    hand.pot.common["A"] = Decimal("4")
    assert compare_forced_seat_contributions(hand, {1: (100, 200)}, source="synthetic").reason == "invalid_amount"


@pytest.mark.parametrize("expected,scale", [({1: (True, 0)}, 100), ({1: (0, -1)}, 100), ({1: (0, 0)}, 0)])
def test_invalid_forced_evidence_is_rejected(expected, scale):
    with pytest.raises(ValueError):
        compare_forced_seat_contributions(None, expected, source="synthetic", scale=scale)
