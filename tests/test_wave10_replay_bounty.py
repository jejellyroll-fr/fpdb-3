"""Database reconstruction preserves absent and present bounty values."""

import shutil
from decimal import Decimal
from pathlib import Path

import pytest

from fpdb_3_legacy.Hand import hand_factory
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
    status, _ = _replay(replay_hand, lambda text: text)
    assert status == "ok"
