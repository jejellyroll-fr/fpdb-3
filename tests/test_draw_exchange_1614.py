"""Draw evidence remains scoped to one hand, player and round."""

import pytest

from fpdb_3_legacy.draw_exchange import UNKNOWN, DrawExchangeKey, reconstruct_exchange
from fpdb_3_legacy.HandHistoryConverter import FpdbHandPartial
from fpdb_3_legacy.PokerStarsToFpdb import PokerStars

KEY = DrawExchangeKey("171", "27_3draw", "Aster", "DRAWONE")
OPENING = ("2c", "4d", "7h", "5s", "Jh")


def test_known_exchange_pairs_cards_and_allows_redraw():
    exchange = reconstruct_exchange(
        KEY,
        count=2,
        hand_size=5,
        previous=OPENING,
        discarded=("5s", "Jh"),
        replacements=("Jh", "Ac"),
        source_actions=(3, 5),
    )
    assert exchange.kept == ("2c", "4d", "7h")
    assert exchange.replacements == ("Jh", "Ac")
    assert exchange.source_actions == (3, 5)
    assert exchange.key == KEY
    assert OPENING[-2:] == ("5s", "Jh")


def test_partial_evidence_does_not_invent_kept_or_replacement_cards():
    exchange = reconstruct_exchange(KEY, count=2, hand_size=5, previous=OPENING, replacements=("Ac",))
    assert exchange.kept == (UNKNOWN,) * 3
    assert exchange.replacements == ("Ac", UNKNOWN)
    assert not exchange.explicit_pat
    missing = reconstruct_exchange(KEY, count=None, hand_size=5)
    pat = reconstruct_exchange(KEY, count=0, hand_size=5, previous=OPENING, explicit_pat=True)
    assert missing.count is None and not missing.explicit_pat
    assert pat.count == 0 and pat.explicit_pat and pat.kept == OPENING
    assert not reconstruct_exchange(KEY, count=0, hand_size=5).explicit_pat


@pytest.mark.parametrize("count,size", [(True, 5), (2.0, 5), (2, 5.0), (False, 4), ("2", 5)])
def test_noninteger_counts_cannot_create_exchange_evidence(count, size):
    with pytest.raises(ValueError, match="invalid_draw_count"):
        reconstruct_exchange(KEY, count=count, hand_size=size)


@pytest.mark.parametrize("actions", [(1, 1), (0,), (True,), (1.0,)])
def test_source_action_ids_must_be_distinct_positive_integers(actions):
    with pytest.raises(ValueError, match="invalid_draw_source_actions"):
        reconstruct_exchange(KEY, count=1, hand_size=5, source_actions=actions)


@pytest.mark.parametrize(
    "kwargs,reason",
    [
        ({"count": 6}, "invalid_draw_count"),
        ({"count": 1, "explicit_pat": True}, "conflicting_pat_count"),
        ({"count": 1, "discarded": ("Ac",), "previous": OPENING}, "discard_not_in_previous"),
        ({"count": 1, "replacements": ("Ac", "Kd")}, "draw_count_mismatch"),
        ({"count": 1, "replacements": ("2c",), "discarded": ("Jh",), "previous": OPENING}, "conflicting_kept_cards"),
        ({"count": 2, "replacements": ("Ac", "Ac")}, "invalid_draw_cards"),
        ({"count": None, "replacements": ("Ac",)}, "missing_draw_count"),
    ],
)
def test_conflicting_evidence_is_rejected(kwargs, reason):
    with pytest.raises(ValueError, match=reason):
        reconstruct_exchange(KEY, hand_size=5, **kwargs)


def test_badugi_uses_four_slots():
    exchange = reconstruct_exchange(
        DrawExchangeKey("1", "badugi", "P", "DRAWONE"),
        count=4,
        hand_size=4,
        discarded=("2c", "4d", "7h", "5s"),
        replacements=("Ac",),
    )
    assert not exchange.kept
    assert exchange.replacements == ("Ac", UNKNOWN, UNKNOWN, UNKNOWN)


def test_stars_explicit_draw_uses_the_same_validation():
    class Hand:
        handid = "171"
        gametype = {"base": "draw", "category": "27_3draw"}

        def __init__(self):
            self.drawReplacementEvidence = {}  # pylint: disable=invalid-name

    assert PokerStars._draw_cards(Hand(), "DRAWONE", "Aster", ["2c", "4d", "7h"], ["Ac", "Kd"]) == (
        ["2c", "4d", "7h"],
        ["Ac", "Kd"],
    )
    with pytest.raises(FpdbHandPartial, match="Conflicting PokerStars draw cards"):
        PokerStars._draw_cards(Hand(), "DRAWONE", "Aster", ["2c", "4d", "7h"], ["2c", "Kd"])
