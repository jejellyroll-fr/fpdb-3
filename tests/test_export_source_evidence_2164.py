import json

from fpdb_3_legacy.pokerstars_export import export_file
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
