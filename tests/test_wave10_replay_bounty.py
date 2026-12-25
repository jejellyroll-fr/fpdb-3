"""Database reconstruction preserves absent and present bounty values."""

import json
import shutil
from decimal import Decimal
from pathlib import Path

import pytest

from fpdb_3_legacy.GuiReplayer import GuiReplayer
from fpdb_3_legacy.Hand import hand_factory
from fpdb_3_legacy.replay_context import ReplayContexts, replay_handsplayers
from tools.corpus.run import _replay

ROOT = Path(__file__).resolve().parents[1]
SOURCES = (
    ("KingsClub", ROOT / "regression-test-files/cash/KingsClub/Draw/A5-3-Draw-Limit-USD-44-88-202010.txt"),
    ("Merge", ROOT / "regression-test-files/cash/Merge/Draw/A5-3-Draw-Limit-USD-0.50-1-201105.Sample.txt"),
)


@pytest.mark.parametrize(("site", "source"), SOURCES)
@pytest.mark.parametrize("bounty_cents", [None, 0, 1250])
def test_reconstructed_cash_hand_preserves_bounty_and_builds_replay(
    importer, fresh_db, legacy_config, tmp_path, site, source, bounty_cents
):
    copy = tmp_path / source.name
    shutil.copy(source, copy)
    importer.addImportFile(str(copy), site)
    assert importer.runImport()[0] == 1
    cursor = fresh_db.get_cursor()
    cursor.execute("SELECT id FROM Hands")
    ((hand_id,),) = cursor.fetchall()
    if bounty_cents is not None:
        cursor.execute(
            "UPDATE HandsPlayers SET startBounty = ?, endBounty = ? WHERE handId = ?",
            (bounty_cents, bounty_cents, hand_id),
        )
        fresh_db.commit()
    restored = hand_factory(hand_id, legacy_config, fresh_db)
    if bounty_cents is None:
        assert all(player[4] is None for player in restored.players)
    else:
        assert all(Decimal(player[4]) == Decimal(bounty_cents) / 100 for player in restored.players)
    restored.totalPot()
    restored.stats.getStats(restored)
    replay_hand = hand_factory(hand_id, legacy_config, fresh_db)
    status, details = _replay(replay_hand, lambda text: text)
    assert status == "ok"
    diagnostics = json.loads(details)["diagnostics"]
    assert diagnostics["draw_action_not_modelled"] == (8 if site == "KingsClub" else 6)
    assert diagnostics["variant_not_positional:a5_3draw"] == (42 if site == "KingsClub" else 26)
    replayer = GuiReplayer.__new__(GuiReplayer)
    replayer._format_hand_info = lambda hand: ""
    model = replayer._build_replay_model(replay_hand)
    frames = ReplayContexts(replay_hand, model.states, model.steps, replay_handsplayers(replay_hand), None).all()
    actions = {
        frame.last_action.action_no: (frame.last_action.street, frame.last_action.actor, frame.last_action.action)
        for frame in frames
        if frame.last_action
        and frame.last_action.street in {"DRAWONE", "DRAWTWO", "DRAWTHREE"}
        and frame.last_action.action in {"checks", "bets", "calls", "raises", "folds"}
    }
    expected = (
        [
            ("DRAWONE", "Player2", "checks"),
            ("DRAWONE", "Player3", "bets"),
            ("DRAWONE", "Hero", "calls"),
            ("DRAWONE", "Player2", "calls"),
            ("DRAWTWO", "Player2", "checks"),
            ("DRAWTWO", "Player3", "bets"),
            ("DRAWTWO", "Hero", "raises"),
            ("DRAWTWO", "Player2", "folds"),
            ("DRAWTWO", "Player3", "calls"),
            ("DRAWTHREE", "Player3", "checks"),
            ("DRAWTHREE", "Hero", "bets"),
            ("DRAWTHREE", "Player3", "folds"),
        ]
        if site == "KingsClub"
        else [
            ("DRAWONE", "Player3", "checks"),
            ("DRAWONE", "Hero", "checks"),
            ("DRAWTWO", "Player3", "checks"),
            ("DRAWTWO", "Hero", "bets"),
            ("DRAWTWO", "Player3", "calls"),
            ("DRAWTHREE", "Player3", "checks"),
            ("DRAWTHREE", "Hero", "bets"),
            ("DRAWTHREE", "Player3", "calls"),
        ]
    )
    assert [action for _, action in sorted(actions.items())] == expected
