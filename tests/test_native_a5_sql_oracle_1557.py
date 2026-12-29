"""Compare the published native A-5 decision oracle after SQLite reload."""

import csv
import shutil
from pathlib import Path

import pytest
from test_wave10_native_a5 import SOURCES

from fpdb_3_legacy.Hand import hand_factory
from fpdb_3_legacy.Importer import Importer
from fpdb_3_legacy.research_draw_advantage import analyze_draw_advantage_hands
from tools.wave10_statistical_diff import decision_diff


@pytest.mark.parametrize(("parser", "path", "external_id", "_digest"), SOURCES)
def test_native_decision_oracle_survives_reload(
    importer, fresh_db, legacy_config, tmp_path, parser, path, external_id, _digest
):
    oracle = Path(__file__).resolve().parents[1] / "docs/wave10-a5-decision-diff.csv"
    with oracle.open(newline="", encoding="utf-8") as source:
        published = list(csv.DictReader(source))
    assert len(published) == 140
    expected = [row for row in published if row["site"] == parser.__name__]
    assert len(expected) == (84 if parser.__name__ == "KingsClub" else 56)
    copy = tmp_path / path.name
    shutil.copyfile(path, copy)
    importer.addImportFile(str(copy), parser.__name__)
    assert importer.runImport()[0] == 1
    cursor = fresh_db.get_cursor()
    cursor.execute("SELECT id, siteHandNo FROM Hands")
    ((database_id, site_id),) = cursor.fetchall()
    assert int(site_id) == external_id

    def normalized(rows):
        return [{key: "" if value is None else str(value) for key, value in row.items() if key != "analysis_key"}
                for row in rows]

    def check_restored():
        restored = hand_factory(database_id, legacy_config, fresh_db)
        restored.stats.getStats(restored)
        actual = decision_diff(parser.__name__, analyze_draw_advantage_hands({database_id: restored}), restored)
        assert len(actual) == len(expected)
        assert normalized(actual) == normalized(expected)

    check_restored()
    duplicate = tmp_path / ("duplicate-" + path.name)
    shutil.copyfile(path, duplicate)
    second = Importer(caller=None, settings={"testData": False, "threads": 1}, config=legacy_config, sql=None)
    second.database.disconnect()
    second.database = fresh_db
    try:
        second.addImportFile(str(duplicate), parser.__name__)
        assert second.runImport()[:2] == (0, 1)
    finally:
        second.database = None
        second.close()
    fresh_db.rebuild_cache(None, None, "HudCache")
    check_restored()

    # A changed wager must fail the source oracle even if metric totals agree.
    action_no = 21 if parser.__name__ == "KingsClub" else 14
    cursor.execute("UPDATE HandsActions SET amount = amount + 1 WHERE handId = ? AND actionNo = ?",
                   (database_id, action_no))
    fresh_db.commit()
    with pytest.raises(ValueError, match="wager or draw mismatch"):
        check_restored()
