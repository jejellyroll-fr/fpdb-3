"""Merge draw counts remain distinct from missing and duplicate events."""

import hashlib
import re
from pathlib import Path

import pytest

from fpdb_3_legacy.MergeToFpdb import Merge

SOURCE = Path(__file__).resolve().parents[1] / "regression-test-files/cash/Merge/Draw/Badugi-HPL-USD-0.50-0.50-201104.Sample.txt"
SHA256 = "9ace537e9302cb30163c33171fabe43277120c6b4f98b8dfa025727032e15f33"
DRAW = re.compile(r'<event sequence="\d+" type="DRAW"[^>]+/>')


def source_text():
    raw = SOURCE.read_bytes()
    assert hashlib.sha256(raw).hexdigest() == SHA256
    return raw.decode("utf-8-sig").split("</game>", 1)[0] + "</game>\n"


@pytest.mark.parametrize("mutation", ["oversized", "missing", "duplicate"])
def test_invalid_merge_draw_refused_before_import(importer, fresh_db, tmp_path, mutation):
    text = source_text()
    event = DRAW.search(text).group()
    if mutation == "oversized":
        altered = re.sub(r'text="\d+"', 'text="5"', event)
    elif mutation == "missing":
        altered = re.sub(r' text="\d+"', "", event)
    else:
        altered = event + "\n" + event
    path = tmp_path / "invalid.txt"
    path.write_text(text.replace(event, altered, 1), encoding="utf-8")
    importer.addImportFile(str(path), "Merge")
    assert importer.runImport()[0] == 0
    cursor = fresh_db.get_cursor()
    try:
        cursor.execute("SELECT COUNT(*) FROM Hands")
        assert cursor.fetchone()[0] == 0
    finally:
        cursor.close()


def test_merge_badugi_counts_survive_import_and_rebuild(importer, fresh_db, legacy_config, tmp_path):
    path = tmp_path / "valid.txt"
    path.write_text(source_text(), encoding="utf-8")
    parsed, = Merge(config=legacy_config, in_path=str(path), autostart=True).getProcessedHands()
    assert parsed.gametype["category"] == "badugi"
    assert sorted(int(a[2]) for a in parsed.actions["DRAWONE"] if a[1] == "discards") == [2, 3, 3]
    importer.addImportFile(str(path), "Merge")
    assert importer.runImport()[0] == 1
    fresh_db.rebuild_cache(None, None, "HudCache")
    importer.addImportFile(str(path), "Merge")
    assert importer.runImport()[0] == 0
