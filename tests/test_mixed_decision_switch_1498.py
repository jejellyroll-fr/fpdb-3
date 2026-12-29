"""Decision facts must remain local when a mixed session switches game families."""

from copy import deepcopy

from test_27_razz_public_cards_1498 import SOURCE as STUD_SOURCE
from test_phenom_converter import HISTORY

from fpdb_3_legacy.KingsClubToFpdb import KingsClub
from fpdb_3_legacy.PhenomToFpdb import Phenom
from fpdb_3_legacy.player_situations import decision_contexts
from fpdb_3_legacy.raise_eligibility import hand_decision_timeline


def _snapshot(hand):
    hand.stats.getStats(hand)
    timeline = hand_decision_timeline(hand)
    return decision_contexts(hand, legal_decisions=timeline.decisions)


def test_stud_draw_stud_switch_preserves_independent_prefixes(legacy_config, tmp_path):
    (stud,) = KingsClub(config=legacy_config, in_path=str(STUD_SOURCE), autostart=True).getProcessedHands()
    path = tmp_path / "draw.txt"
    path.write_text(HISTORY, encoding="utf-8")
    (draw,) = Phenom(config=legacy_config, in_path=str(path), autostart=True).getProcessedHands()
    stud_alone, draw_alone = _snapshot(deepcopy(stud)), _snapshot(deepcopy(draw))
    assert stud_alone and draw_alone
    assert all(c.variant == "27_razz" and c.draw_number is None for c in stud_alone)
    assert any(c.exposed_upcards for c in stud_alone)
    assert all(c.variant == "27_3draw" and c.exposed_upcards is None for c in draw_alone)
    assert all(not c.draw_observations for c in draw_alone if c.draw_number is None)
    assert any(c.draw_number == 3 and c.previous_cards_drawn is not None for c in draw_alone)

    # Interleave the same independently parsed hands, including a return to Stud.
    assert _snapshot(stud) == stud_alone
    assert _snapshot(draw) == draw_alone
    assert _snapshot(stud) == stud_alone
    assert _snapshot(draw) == draw_alone
