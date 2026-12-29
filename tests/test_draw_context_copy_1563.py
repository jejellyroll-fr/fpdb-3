"""The context projection and canonical resolver agree on source copies."""

from types import SimpleNamespace

import pytest

from fpdb_3_legacy.draw_evidence import EvidenceState, resolve_hero_draw
from fpdb_3_legacy.player_situations import decision_contexts


def _context(draw_rows):
    hand = SimpleNamespace(
        handid=1563,
        sitename="synthetic",
        gametype={"category": "fivedraw", "limitType": "fl"},
        maxseats=2,
        hero="A",
        board={},
        actionStreets=["BLINDSANTES", "DRAWONE"],
    )
    rows = [*draw_rows, {"actionNo": 2, "street": 0, "player": "A", "actionType": "checks", "toCall": 0}]
    (context,) = decision_contexts(hand, {"A": {}, "B": {}}, rows)
    return context


def test_identical_source_copies_keep_one_known_pat():
    row = {"actionNo": 1, "street": 0, "player": "A", "actionType": "stands pat", "numDiscarded": 0}
    context = _context([row, dict(row)])
    assert context.cards_drawn == 0
    evidence = resolve_hero_draw(context)
    assert (evidence.state, evidence.count, evidence.source_action_no) == (EvidenceState.KNOWN, 0, 1)


@pytest.mark.parametrize("reported", [False, True])
def test_boolean_reported_count_cannot_prove_pat(reported):
    row = {"actionNo": 1, "street": 0, "player": "A", "actionType": "stands pat", "numDiscarded": reported}
    context = _context([row])
    assert context.cards_drawn is None
    assert resolve_hero_draw(context).state != EvidenceState.KNOWN


def test_conflicting_source_copies_remain_unknown_in_either_order():
    pat = {"actionNo": 1, "street": 0, "player": "A", "actionType": "stands pat", "numDiscarded": 0}
    discard = {"actionNo": 1, "street": 0, "player": "A", "actionType": "discards", "numDiscarded": 1}
    for rows in ([pat, discard], [discard, pat]):
        context = _context(rows)
        assert context.cards_drawn is None
        assert resolve_hero_draw(context).state == EvidenceState.AMBIGUOUS
