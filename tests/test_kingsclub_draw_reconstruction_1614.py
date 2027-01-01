"""KingsClub known exchanges use the shared reconstruction contract."""

import hashlib
import importlib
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


@pytest.mark.parametrize("replacement", [
    "Hero discards [Ac] draws [8c] [Qs]",
    "Hero discards [Th] draws [8c] [Qs 4c]",
])
@pytest.mark.usefixtures("fresh_db")
def test_run_twice_rejects_conflicting_discard_or_count(
    importer, legacy_config, tmp_path, monkeypatch, replacement
):
    source = SOURCE.parent / "NL-2-7-SD-USD-25-50-202108.2.RIT.txt"
    raw = source.read_bytes()
    assert hashlib.sha256(raw).hexdigest() == "611b5909eb9f7e88a265a91c98ebd0cee58ffce2d3e9509b26675aa1d0dd82c3"
    original = raw.decode("utf-8-sig")
    line = "Hero discards [Th] draws [8c] [Qs]"
    assert line in original
    broken = tmp_path / "broken-rit.txt"
    broken.write_text(original.replace(line, replacement), encoding="utf-8")
    importer.addImportFile(str(broken), "KingsClub")
    assert importer.runImport()[0] == 0

    module = importlib.import_module("fpdb_3_legacy.KingsClubToFpdb")
    reconstruct = module.reconstruct_exchange
    exchanges = []

    def capture(*args, **kwargs):
        exchange = reconstruct(*args, **kwargs)
        exchanges.append(exchange)
        return exchange

    monkeypatch.setattr(module, "reconstruct_exchange", capture)
    parsed, = KingsClub(config=legacy_config, in_path=str(source), autostart=True).getProcessedHands()
    assert len(exchanges) == 2
    assert exchanges[0].source_actions == exchanges[1].source_actions
    assert parsed.actions["DRAWONE"][0][:2] == ("Hero", "discards")
    assert exchanges[0].source_actions == (1,)
    importer.addImportFile(str(source), "KingsClub")
    assert importer.runImport()[0] == 1
