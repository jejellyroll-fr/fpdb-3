import hashlib
import json

from fpdb_3_legacy.pokerstars_export import export_file
from fpdb_3_legacy.PokerStarsToFpdb import PokerStars
from tests.test_pokertracker_provenance_2164 import history as tracker_history
from tests.test_stars_room_boundaries_2163 import history


def test_generic_export_does_not_promote_format_to_source(tmp_path, legacy_config):
    source, output = tmp_path / "source.txt", tmp_path / "converted.txt"
    source.write_text(history("PokerStars", 1001), encoding="utf-8")
    manifest = export_file(source, output, legacy_config)
    assert manifest["source_room_basis"] == "parser_detection"
    assert manifest["source_room_declared"] is False
    decision = manifest["hands"][0]["source_provenance"]
    assert decision["reason"] == "format_compatibility"
    assert decision["id_namespace"] is None
    assert decision["certainty"] == "provisional"
    assert json.loads(output.with_name(output.name + ".provenance.json").read_text()) == manifest


def test_mixed_export_preserves_per_hand_evidence(tmp_path, legacy_config):
    source, output = tmp_path / "source.txt", tmp_path / "converted.txt"
    source.write_text("\n".join((history("PokerBros", 1001), history("PokerMaster", 1002))), encoding="utf-8")
    manifest = export_file(source, output, legacy_config)
    assert manifest["source_room_declared"] is False
    decisions = [hand["source_provenance"] for hand in manifest["hands"]]
    assert [d["room"] for d in decisions] == ["PokerBros", "PokerMaster"]
    assert all(d["reason"] == "explicit_header" and d["certainty"] == "explicit_marker" for d in decisions)


def test_tracker_export_keeps_network_evidence_without_certifying_a_room(tmp_path, legacy_config):
    source, output = tmp_path / "source.txt", tmp_path / "converted.txt"
    source.write_text(tracker_history().replace("12345678-9", "123456789"), encoding="utf-8")
    manifest = export_file(source, output, legacy_config)
    decision = manifest["hands"][0]["source_provenance"]
    assert (decision["room"], decision["network"], decision["producer"]) == (None, "iPoker", "PokerTracker")
    assert (decision["kind"], decision["reason"], decision["source_hand_id"]) == (
        "converted",
        "explicit_header",
        "123456789",
    )
    assert not manifest["source_room_declared"]
    assert manifest["sha256"] == hashlib.sha256(output.read_bytes()).hexdigest()
    assert json.loads(output.with_name(output.name + ".provenance.json").read_text()) == manifest
    parsed = PokerStars(legacy_config, in_path="synthetic.txt", autostart=False).processHand(output.read_text())
    assert not parsed.source_provenance.resolved
