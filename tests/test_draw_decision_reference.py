"""Independent identity controls and targeted input mutations for Draw navigation."""

from copy import deepcopy
from types import SimpleNamespace as NS

import pytest

from fpdb_3_legacy.draw_decision_reference import (
    DrawDecisionReference,
    reference_from_row,
    verified_draw_frame,
)


def control(action_type="checks", action_id=11, kind=None, opponent=None):
    ref = DrawDecisionReference(
        81,
        "PokerStars",
        90001,
        "27_3draw",
        "Hero",
        2,
        2,
        1,
        8,
        action_type,
        (8, 2, 2, "Hero", 10, action_id, 0, 0, None, False),
        kind,
        opponent,
    )
    row = {
        "database_hand_id": 81,
        "hand_id": 90001,
        "site_name": "PokerStars",
        "variant": "27_3draw",
        "player_id": "Hero",
        "draw_number": 2,
        "action_no": 8,
        "action_type": action_type,
        "street": 2,
        "draw_reference": ref.as_dict(),
        "decision_id": list(ref.decision_id),
    }
    if kind:
        row.update(transition_kind=kind, decision_id=[81, "Hero", 2, 8])
    if opponent:
        row.update(opponent_id=opponent, decision_id=[*ref.decision_id, 2])
    return ref, row


def replay_control(ref):
    hand = NS(
        handid_selected=81,
        handid=90001,
        sitename="PokerStars",
        gametype={"category": "27_3draw"},
        _persisted_action_identities=(ref.source_identity,),
    )
    action = NS(action_no=8, actor="Hero", street_index=2, street_action_no=2, street="DRAWTWO", word=ref.action_type)
    frame = NS(
        frame_index=0,
        phase="pre_action",
        db_hand_id=81,
        site_hand_no="90001",
        actions_applied=7,
        history=tuple(range(7)),
        next_action=NS(action_no=8, actor="Hero", street_index=2, street_action_no=2, street="DRAWTWO"),
        seat=lambda name: NS(status="in_hand") if name == "Villain" else None,
    )
    contexts = NS(
        hand=hand,
        consistent=True,
        stream=tuple([None] * 7 + [action]),
        steps=(NS(kind="phase", actions_applied=7), NS(kind="action", actions_applied=8)),
        at=lambda index: frame if index == 0 else None,
    )
    return hand, contexts


@pytest.mark.parametrize(
    "mutant",
    [
        "M01",
        "M02",
        "M03",
        "M04",
        "M05",
        "M06",
        "M07",
        "M08",
        "M09",
        "M10",
        "M11",
        "M12",
        "M13",
        "M16",
        "M17",
        "M21",
        "M22",
    ],
)
def test_identity_mutations(mutant):
    kind = "break_pat" if mutant == "M16" else "call_then_pat" if mutant == "M17" else None
    action, number = ("stands pat", 9) if kind == "break_pat" else ("calls", 6) if kind else ("checks", 11)
    opponent = "Villain" if mutant == "M21" else None
    ref, row = control(action, number, kind, opponent)
    surface = "transition" if kind else "matrix" if opponent else "ledger"
    assert reference_from_row(row, surface=surface) == ref
    bad = deepcopy(row)
    changes = {
        "M01": ("database_hand_id", 90001),
        "M02": ("database_hand_id", 82),
        "M03": ("action_no", 13),
        "M04": ("draw_number", 1),
        "M05": ("action_type", "calls"),
        "M06": ("player_id", "Other"),
        "M07": ("street", 1),
        "M16": ("action_type", "discards"),
        "M17": ("action_type", "bets"),
        "M21": ("opponent_id", "Other"),
    }
    if mutant in changes:
        field, value = changes[mutant]
        bad[field] = value
    elif mutant in {"M08", "M09"}:
        bad["draw_reference"]["street_action_index"] += 1 if mutant == "M08" else -1
    elif mutant == "M10":
        del bad["draw_reference"]["action_no"]
    elif mutant == "M11":
        bad["draw_reference"]["action_no"] = True
    elif mutant == "M12":
        bad["decision_id"][1] = "Other"
    elif mutant == "M13":
        bad["decision_id"].pop()
    elif mutant == "M22":
        bad["draw_reference"]["draw_number"] = 1
    assert reference_from_row(bad, surface=surface) is None, mutant


@pytest.mark.parametrize("mutant", ["M14", "M15", "M24"])
def test_stale_persisted_identity_mutations(mutant):
    ref, _ = control()
    hand, contexts = replay_control(ref)
    assert verified_draw_frame(ref, hand, contexts) == 0
    if mutant == "M15":
        hand._persisted_action_identities = ()
    else:
        identity = list(ref.source_identity)
        identity[1] = 3 if mutant == "M14" else 12
        hand._persisted_action_identities = (tuple(identity),)
    assert verified_draw_frame(ref, hand, contexts) is None


def test_replay_rejects_relabelled_round_even_when_row_is_consistent():
    ref, _ = control()
    hand, contexts = replay_control(ref)
    assert verified_draw_frame(ref, hand, contexts) == 0
    from dataclasses import replace

    assert verified_draw_frame(replace(ref, draw_number=1), hand, contexts) is None
