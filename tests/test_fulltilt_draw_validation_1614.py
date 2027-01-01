"""Full Tilt draw evidence is validated before it enters the hand ledger."""

import hashlib
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from fpdb_3_legacy.FulltiltToFpdb import Fulltilt
from fpdb_3_legacy.HandHistoryConverter import FpdbHandPartial

SOURCE = Path(__file__).resolve().parents[1] / (
    "regression-test-files/cash/FTP/Draw/Badugi-FL-USD-0.10-0.20-201305.New.to.the.Game.txt"
)
SHA256 = "90deae42897d6af9e7430a84d753b2627db3085d3cb59f6337f95d6dbdbef449"


@pytest.mark.parametrize(("count", "cards"), [("1", "7s"), ("2", None), ("4", "As Kh Qd Jc")])
def test_valid_fulltilt_discard(count, cards):
    hand = SimpleNamespace(handid=1, gametype={"category": "badugi"})
    Fulltilt._validate_draw_discard(hand, "DRAWONE", "player", count, cards)


@pytest.mark.parametrize(("count", "cards"), [(None, None), ("5", None), ("2", "7s"),
                                              ("2", "7s 7s"), ("1", "XX")])
def test_invalid_fulltilt_discard(count, cards):
    hand = SimpleNamespace(handid=1, gametype={"category": "badugi"})
    with pytest.raises(FpdbHandPartial, match="Conflicting Full Tilt draw discard"):
        Fulltilt._validate_draw_discard(hand, "DRAWONE", "player", count, cards)


def test_native_badugi_exchange_and_corrupt_count(importer, fresh_db, legacy_config, tmp_path):
    raw = SOURCE.read_bytes()
    assert hashlib.sha256(raw).hexdigest() == SHA256
    text = raw.decode("utf-8-sig")
    first = re.split(r"(?m)(?=^Full Tilt Poker Game #)", text)[1]
    valid = tmp_path / "valid.txt"
    valid.write_text(first, encoding="utf-8")
    parsed, = Fulltilt(config=legacy_config, in_path=str(valid), autostart=True).getProcessedHands()
    assert [a[2] for a in parsed.actions["DRAWONE"] if a[1] == "discards"] == [1, 2]
    broken = tmp_path / "broken.txt"
    broken.write_text(first.replace("Hero discards 1 card [7s]", "Hero discards 2 cards [7s]"), encoding="utf-8")
    importer.addImportFile(str(broken), "Fulltilt")
    assert importer.runImport()[0] == 0
    importer.addImportFile(str(valid), "Fulltilt")
    assert importer.runImport()[0] == 1
    fresh_db.rebuild_cache(None, None, "HudCache")
    repeated = tmp_path / "repeated.txt"
    repeated.write_text(first, encoding="utf-8")
    importer.addImportFile(str(repeated), "Fulltilt")
    assert importer.runImport()[0] == 0


@pytest.mark.parametrize("replacement", [
    "Hero discards 1 card [7s", "Hero discards 1 card [As]",
    "Hero discards 1 card [7s]\nHero discards 1 card [7s]",
])
def test_native_invalid_discard_evidence(legacy_config, tmp_path, replacement):
    text = re.split(r"(?m)(?=^Full Tilt Poker Game #)", SOURCE.read_text(encoding="utf-8-sig"))[1]
    path = tmp_path / "invalid.txt"
    path.write_text(text.replace("Hero discards 1 card [7s]", replacement), encoding="utf-8")
    assert not Fulltilt(config=legacy_config, in_path=str(path), autostart=True).getProcessedHands()
