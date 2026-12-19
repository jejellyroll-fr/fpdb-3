"""Tests for the per-category capability matrix tool (#380)."""

from __future__ import annotations

import json
from pathlib import Path

from tools import capability_matrix


def test_matrix_covers_every_canonical_category() -> None:
    from fpdb_3_legacy.Card import games

    matrix = capability_matrix.build_matrix(scan_native=False)
    assert set(matrix["categories"]) == set(games)
    assert len(matrix["categories"]) == 29


def test_phh_import_column_comes_from_games_mappings() -> None:
    matrix = capability_matrix.build_matrix(scan_native=False)
    categories = matrix["categories"]
    assert [item["variant"] for item in categories["holdem"]["phh_import"]] == ["FT", "NT"]
    assert [item["variant"] for item in categories["6_holdem"]["phh_import"]] == ["NS"]
    assert categories["badacey"]["phh_import"] == []


def test_phh_export_refusals_carry_their_explicit_reason() -> None:
    matrix = capability_matrix.build_matrix(scan_native=False)
    categories = matrix["categories"]
    five_omaha = categories["5_omahahi"]["phh_export"]
    assert all(not capability["lossless"] for capability in five_omaha.values())
    reasons = {capability["reason"] for capability in five_omaha.values()}
    assert reasons == {"PHH's Omaha mapping has exactly four hole cards"}
    fivedraw = categories["fivedraw"]["phh_export"]
    assert {capability["reason"] for capability in fivedraw.values()} == {"PHH has no five-card draw mapping"}


def test_phh_export_lossless_for_mapped_pairs() -> None:
    matrix = capability_matrix.build_matrix(scan_native=False)
    holdem = matrix["categories"]["holdem"]["phh_export"]
    assert holdem["nl"]["lossless"] is True
    assert holdem["fl"]["lossless"] is True
    assert holdem["nl"]["variant"] == "NT"


def test_round_trip_requires_lossless_on_both_sides() -> None:
    matrix = capability_matrix.build_matrix(scan_native=False)
    categories = matrix["categories"]
    assert categories["holdem"]["round_trip"] == ["FT", "NT"]
    assert categories["studhi"]["round_trip"] == ["F7S"]
    assert categories["fivedraw"]["round_trip"] == []
    assert categories["5_omahahi"]["round_trip"] == []


def test_pokerkit_column_maps_fixtures_to_categories() -> None:
    matrix = capability_matrix.build_matrix(scan_native=False)
    categories = matrix["categories"]
    assert "nl_holdem_dwan_ivey" in categories["holdem"]["pokerkit_fixtures"]
    assert "ns_short_deck" in categories["6_holdem"]["pokerkit_fixtures"]
    assert categories["holdem"]["pokerkit_fixtures"]
    assert categories["badacey"]["pokerkit_fixtures"] == []
    assert categories["fivedraw"]["pokerkit_fixtures"] == []


def test_replay_and_stats_cells_name_the_model_evidence() -> None:
    matrix = capability_matrix.build_matrix(scan_native=False)
    categories = matrix["categories"]
    assert categories["holdem"]["replay"] == "model-level (HoldemOmahaHand)"
    assert categories["studhi"]["replay"] == "model-level (StudHand)"
    assert categories["badugi"]["replay"] == "model-level (DrawHand)"
    assert all(entry["stats"].startswith("model-level") for entry in categories.values())


def test_native_scan_counts_accepted_hands_per_category() -> None:
    matrix = capability_matrix.build_matrix(limit=30)
    categories = matrix["categories"]
    scanned = {name: entry for name, entry in categories.items() if entry["native_hands"]}
    assert scanned, "the bounded scan accepted no hand"
    for entry in scanned.values():
        assert entry["native_parsers"]
        assert entry["native_hands"] > 0


def test_markdown_renders_every_category() -> None:
    matrix = capability_matrix.build_matrix(scan_native=False)
    text = capability_matrix.render_markdown(matrix, command="python -m tools.capability_matrix")
    rows = [line for line in text.splitlines() if line.startswith("| ") and not line.startswith("| Category") and not line.startswith("|---")]
    assert len(rows) == 29
    assert "PHH's Omaha mapping has exactly four hole cards" in text
    assert "model-level (HoldemOmahaHand)" in text


def test_main_writes_json_and_markdown(tmp_path: Path) -> None:
    output = tmp_path / "matrix.json"
    markdown = tmp_path / "matrix.md"
    assert capability_matrix.main(["--no-native-scan", "--output", str(output), "--markdown", str(markdown)]) == 0
    report = json.loads(output.read_text(encoding="utf-8"))
    assert report["tool"] == "tools.capability_matrix"
    assert len(report["categories"]) == 29
    assert markdown.read_text(encoding="utf-8").startswith("# Capability matrix per game category")


def test_regeneration_command_preserves_the_scan_options(tmp_path: Path) -> None:
    """Replaying the embedded command must reproduce the scan that produced the doc."""
    markdown = tmp_path / "matrix.md"
    assert capability_matrix.main(["--no-native-scan", "--limit", "7", "--markdown", str(markdown)]) == 0
    text = markdown.read_text(encoding="utf-8")
    assert "--no-native-scan --limit 7 --markdown" in text


def test_bounded_scan_is_labelled_in_markdown_and_json(tmp_path: Path) -> None:
    output = tmp_path / "matrix.json"
    markdown = tmp_path / "matrix.md"
    assert capability_matrix.main(["--limit", "7", "--output", str(output), "--markdown", str(markdown)]) == 0
    report = json.loads(output.read_text(encoding="utf-8"))
    assert report["scan"] == {"native": True, "limit": 7}
    assert "BOUNDED scan (--limit 7)" in markdown.read_text(encoding="utf-8")


def test_skipped_scan_is_labelled_in_markdown_and_json(tmp_path: Path) -> None:
    output = tmp_path / "matrix.json"
    markdown = tmp_path / "matrix.md"
    assert capability_matrix.main(["--no-native-scan", "--output", str(output), "--markdown", str(markdown)]) == 0
    report = json.loads(output.read_text(encoding="utf-8"))
    assert report["scan"] == {"native": False, "limit": None}
    assert "scan SKIPPED (--no-native-scan)" in markdown.read_text(encoding="utf-8")
