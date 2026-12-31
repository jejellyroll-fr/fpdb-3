"""Checked cross-room PokerStars text exports."""

import copy
import hashlib
import json
import subprocess
import sys
from pathlib import Path

import pytest

from fpdb_3_legacy.Configuration import Config
from fpdb_3_legacy.pokerstars_export import ExportError, export_file, export_hand
from fpdb_3_legacy.PokerStarsToFpdb import PokerStars

ROOT = Path(__file__).resolve().parents[1]
WINAMAX = ROOT / "regression-test-files/cash/Winamax/Flop"


@pytest.mark.parametrize("filename", [
    "NLHE-2max-EUR-2-4-201704.go.fast.txt",
    "5-Card-PLO-6max-EUR-5.00-10.00-201703.format2.txt",
])
def test_winamax_export_roundtrips_with_provenance(tmp_path, filename):
    config = Config()
    destination = tmp_path / "stars.txt"
    manifest = export_file(WINAMAX / filename, destination, config)
    assert manifest["source_room"] == "Winamax"
    assert manifest["kind"] == "converted"
    assert manifest["sha256"] == hashlib.sha256(destination.read_bytes()).hexdigest()
    sidecar = destination.with_name(destination.name + ".provenance.json")
    assert json.loads(sidecar.read_text()) == manifest
    parser = PokerStars(config, in_path=str(destination), autostart=True)
    assert len(parser.getProcessedHands()) == len(manifest["hands"]) == 1
    assert not parser.getProcessedHands()[0].source_provenance.resolved
    if "go.fast" in filename:
        assert parser.getProcessedHands()[0].gametype["fast"] is True
    with pytest.raises(ExportError, match="already exists"):
        export_file(WINAMAX / filename, destination, config)


def test_rejects_unrepresentable_game_and_drift(tmp_path, monkeypatch):
    from fpdb_3_legacy.WinamaxToFpdb import Winamax

    config = Config()
    source = WINAMAX / "NLHE-2max-EUR-2-4-201704.go.fast.txt"
    (hand,) = Winamax(config, in_path=str(source), autostart=True).getProcessedHands()
    unsupported = copy.copy(hand)
    unsupported.gametype = {**hand.gametype, "type": "tour"}
    with pytest.raises(ExportError, match="Only complete"):
        export_hand(unsupported, config)

    original = hand.writeHand

    def corrupt(stream):
        from io import StringIO

        buffer = StringIO()
        original(buffer)
        stream.write(buffer.getvalue().replace("PokerStars Game #", "Invalid #", 1))

    monkeypatch.setattr(hand, "writeHand", corrupt)
    with pytest.raises(ExportError):
        export_hand(hand, config)


def test_cli_refuses_incomplete_input_without_creating_outputs(tmp_path):
    source, destination = tmp_path / "bad.txt", tmp_path / "out.txt"
    source.write_text("not a hand history", encoding="utf-8")
    result = subprocess.run(
        [sys.executable, str(ROOT / "tools/export_pokerstars.py"), str(source), str(destination)],
        capture_output=True, text=True, check=False,
    )
    assert result.returncode == 1
    assert "Export refused" in result.stderr
    assert not destination.exists()
    assert not destination.with_name(destination.name + ".provenance.json").exists()


def test_refuses_truncated_next_hand(tmp_path):
    source, destination = tmp_path / "source.txt", tmp_path / "out.txt"
    original = WINAMAX / "NLHE-2max-EUR-2-4-201704.go.fast.txt"
    source.write_text(original.read_text(encoding="utf-8").rstrip() + "\n\nWinamax Poker - ", encoding="utf-8")
    with pytest.raises(ExportError, match="unconsumed|incomplete"):
        export_file(source, destination, Config(), "Winamax")
    assert not destination.exists()
    assert not destination.with_name(destination.name + ".provenance.json").exists()
