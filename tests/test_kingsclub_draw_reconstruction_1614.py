"""KingsClub known exchanges use the shared reconstruction contract."""

import hashlib
import re
from pathlib import Path

import pytest

from fpdb_3_legacy.KingsClubToFpdb import KingsClub

SOURCE = Path(__file__).resolve().parents[1] / (
    "regression-test-files/cash/KingsClub/Draw/2-7 Triple Draw Lowball-FL-USD-40-80-202101.txt"
)
SHA256 = "5e3b496de1e94d29498679bcf3291d06f7642b554eb03b921449f2b35b59793e"


def first_hand():
    raw = SOURCE.read_bytes()
    assert hashlib.sha256(raw).hexdigest() == SHA256
    return re.split(r"(?m)(?=^#\d+:)", raw.decode("utf-8-sig"))[1]


@pytest.mark.parametrize("before,after", [("Hero discards [Ts Jh]", "Hero discards [2s Jh]"),
                                           ("draws [3c 6c]", "draws [3c]")])
def test_known_kingsclub_exchange_and_conflict(importer, fresh_db, legacy_config, tmp_path, before, after):
    text = first_hand()
    assert before in text
    broken = tmp_path / "broken.txt"
    broken.write_text(text.replace(before, after, 1), encoding="utf-8")
    importer.addImportFile(str(broken), "KingsClub")
    assert importer.runImport()[0] == 0
    cursor = fresh_db.get_cursor()
    try:
        cursor.execute("SELECT COUNT(*) FROM Hands")
        assert cursor.fetchone()[0] == 0
    finally:
        cursor.close()

    valid = tmp_path / "valid.txt"
    valid.write_text(text, encoding="utf-8")
    parsed, = KingsClub(config=legacy_config, in_path=str(valid), autostart=True).getProcessedHands()
    assert set(parsed.join_holecards("Hero", True, "DRAWONE")) == set("3c 6c 8h 4c 6h".split())
    assert len([a for a in parsed.actions["DRAWONE"] if a[:2] == ("Hero", "discards")]) == 1
    importer.addImportFile(str(valid), "KingsClub")
    assert importer.runImport()[0] == 1
    fresh_db.rebuild_cache(None, None, "HudCache")
    importer.addImportFile(str(valid), "KingsClub")
    assert importer.runImport()[0] == 0
