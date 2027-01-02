"""Synthetic Draw and Hold'em rotation, including SQL reload and direct seeks."""

import copy

import pytest

from fpdb_3_legacy.Hand import hand_factory
from fpdb_3_legacy.hand_provenance import SourceDeclaration, SourceKind
from fpdb_3_legacy.PokerStarsToFpdb import PokerStars
from fpdb_3_legacy.replay_context import STEP_ACTION
from fpdb_3_legacy.replay_draw_exchanges import hand_exchanges
from fpdb_3_legacy.replay_render import RenderOptions, build_replay_model, frame_from_state, render_frame_image
from tests.test_stars_draw_replacement_storage_1614 import _history
from tests.test_stars_room_boundaries_2163 import history


def signature(hand):
    model = build_replay_model(hand, info="")
    exchanges = [
        (e.round, e.actor, e.seat, e.action_no, e.status, e.count, e.discarded, e.replacements)
        for e in hand_exchanges(model.states)
    ]
    frames = []
    for step, state in zip(model.steps, model.states, strict=True):
        frame = frame_from_state(hand, state)
        badges = sorted((p.name, p.draw_badge) for p in frame.players if p.draw_badge)
        frames.append((step.kind, step.action_street, step.actor, step.action, badges))
    return exchanges, frames


@pytest.mark.qt
def test_draw_holdem_rotation_matches_direct_and_reloaded(tmp_path, importer, fresh_db, legacy_config, qapp):
    draw = _history(True)
    holdem = history("PokerStars", 991000001615)
    source = tmp_path / "rotation.txt"
    source.write_text(draw + "\n" + holdem, encoding="utf-8")
    parsed = PokerStars(config=legacy_config, in_path=str(source), autostart=True).getProcessedHands()
    assert len(parsed) == 2
    assert importer.addImportFile(
        str(source), source_declaration=SourceDeclaration("PokerStars.COM", SourceKind.NATIVE)
    )
    assert importer.runImport()[:2] == (2, 0)
    cursor = fresh_db.get_cursor()
    try:
        cursor.execute("SELECT id FROM Hands ORDER BY siteHandNo")
        restored = [hand_factory(row[0], legacy_config, fresh_db) for row in cursor.fetchall()]
    finally:
        cursor.close()
    assert len(restored) == 2
    for original, reloaded in zip(parsed, restored, strict=True):
        assert signature(original) == signature(reloaded)

    draw_model = build_replay_model(restored[0], info="")
    draw_steps = [
        (step, state)
        for step, state in zip(draw_model.steps, draw_model.states, strict=True)
        if step.kind == STEP_ACTION
    ]
    hero_draw = next(i for i, (step, _) in enumerate(draw_steps) if step.action == "discards")
    pat = draw_steps[hero_draw + 1][0]
    assert (pat.actor, pat.action) == ("Beta", "stands pat")
    next_wager = draw_steps[hero_draw + 2][0]
    assert (next_wager.actor, next_wager.action) == ("Hero", "bets")
    changed = copy.copy(restored[0])
    changed.holecards = copy.deepcopy(restored[0].holecards)
    changed.holecards.setdefault("DRAWONE", {})["Beta"] = [[], ["As", "Ks", "Qs", "Js", "Ts"]]
    changed_model = build_replay_model(changed, info="")
    wager_frame = next(i for i, step in enumerate(draw_model.steps) if step is next_wager)
    for index in range(wager_frame + 1):
        assert frame_from_state(changed, changed_model.states[index]) == frame_from_state(
            restored[0], draw_model.states[index]
        )
    holdem_model = build_replay_model(restored[1], info="")
    assert not hand_exchanges(holdem_model.states)
    assert all(not p.draw_badge for state in holdem_model.states for p in frame_from_state(restored[1], state).players)
    # Seek directly to a draw, the subsequent wager, and a Hold'em action.
    draw_frame = next(i for i, step in enumerate(draw_model.steps) if step is draw_steps[hero_draw][0])
    holdem_frame = next(i for i, step in enumerate(holdem_model.steps) if step.kind == STEP_ACTION)
    options = RenderOptions(logical_width=800, logical_height=500, skin_from_env=False)
    for hand, frame_index in ((restored[0], draw_frame), (restored[0], wager_frame), (restored[1], holdem_frame)):
        first = render_frame_image(hand, frame_index, options).image
        second = render_frame_image(hand, frame_index, options).image
        assert not first.isNull() and first == second
    # Returning to the Draw hand must reconstruct the same frames.
    assert signature(restored[0]) == signature(parsed[0])
