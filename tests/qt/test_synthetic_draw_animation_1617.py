"""Render discard and arrival frames from the offline synthetic draw sample."""

import pytest

from fpdb_3_legacy.Hand import hand_factory
from fpdb_3_legacy.hh_samples import EIGHT_GAME
from fpdb_3_legacy.replay_context import STEP_ACTION
from fpdb_3_legacy.replay_render import RenderOptions, build_replay_model, frame_from_state, render_frame_image
from fpdb_3_legacy.replay_scene import ReplayScenePainter

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows]


@pytest.mark.usefixtures("qapp")
def test_synthetic_draw_animation_is_deterministic_for_visible_and_hidden_cards(
    importer, fresh_db, legacy_config, tmp_path
):
    source = tmp_path / "synthetic.txt"
    source.write_text(EIGHT_GAME, encoding="utf-8")
    assert importer.addImportFile(str(source), "PokerStars")
    assert importer.runImport()[0] == 2
    cursor = fresh_db.get_cursor()
    cursor.execute("SELECT id FROM Hands ORDER BY siteHandNo")
    hand_id = cursor.fetchone()[0]
    cursor.close()
    hand = hand_factory(hand_id, legacy_config, fresh_db)
    model = build_replay_model(hand, info="")

    for actor in ("Bob", "Charlie"):
        index = next(i for i, step in enumerate(model.steps)
                     if step.kind == STEP_ACTION and step.actor == actor and (step.action or "").startswith("discards"))
        frame = frame_from_state(hand, model.states[index])
        player = next(player for player in frame.players if player.name == actor)
        assert player.discard_count == 1
        if actor == "Bob":
            assert not any(card not in {"0", "0x"} for card in (*player.holecards, *player.discard_cards))
        else:
            assert any(card not in {"0", "0x"} for card in player.holecards)

        def image(progress, actor=actor, index=index):
            options = RenderOptions(logical_width=960, logical_height=640, locale="",
                                    discard_progress={actor: progress})
            return render_frame_image(hand, index, options).image

        start, middle, landed = (image(progress) for progress in (0.0, 0.7, 1.0))
        still = render_frame_image(hand, index, RenderOptions(logical_width=960, logical_height=640, locale="")).image
        assert ReplayScenePainter.arrival_progress(0.0) == 0.0
        assert 0.0 < ReplayScenePainter.arrival_progress(0.7) < 1.0
        assert middle not in (start, landed)
        assert image(0.7) == middle
        assert landed == still
