"""Tests for the native parser coverage matrix tool (#386) and manifest schema v2."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from tools.corpus import coverage, fetch


def _write_manifest(path: Path, schema_version: int, extra: str = "") -> Path:
    path.write_text(
        f"""schema_version = {schema_version}

[[corpus]]
id = "test-corpus"
title = "Test corpus"
kind = "raw-room-hh"
format = "native-room-hand-history"
source_urls = ["repository:fixtures"]
upstream = "tests"
version = "1"
sha256 = ""
compressed_size = 0
unpacked_size = 0
approximate_hand_count = 0
cash_tournament_coverage = "test"
games = ["Hold'em"]
expected_adapter = "native"
site = "multiple"
anonymized = true
license = "Repository license"
terms = "tests only"
citation = "tests"
extract = "none"
caveats = "tests"
tags = ["local"]
archive_format = "none"
{extra}
""",
        encoding="utf-8",
    )
    return path


def test_manifest_v1_still_loads(tmp_path: Path) -> None:
    registry = fetch.load_registry(_write_manifest(tmp_path / "manifest.toml", 1))
    entry = registry["test-corpus"]
    assert entry.expected_parser == ""
    assert entry.languages == ()
    assert entry.eras == ()


def test_manifest_v2_reads_parser_languages_and_eras(tmp_path: Path) -> None:
    extra = """expected_parser = "PokerStarsToFpdb"
languages = ["en", "fr"]

[[corpus.eras]]
id = "legacy-2008-2012"
label = "Legacy client"
date_range = "2008-2012"
notes = "pre-rebrand format"

[[corpus.eras]]
id = "modern-2013-plus"
label = "Modern client"
date_range = "2013+"
"""
    registry = fetch.load_registry(_write_manifest(tmp_path / "manifest.toml", 2, extra))
    entry = registry["test-corpus"]
    assert entry.expected_parser == "PokerStarsToFpdb"
    assert entry.languages == ("en", "fr")
    assert [era.id for era in entry.eras] == ["legacy-2008-2012", "modern-2013-plus"]
    assert entry.eras[0].label == "Legacy client"
    assert entry.eras[0].date_range == "2008-2012"


def test_manifest_rejects_duplicate_era_ids(tmp_path: Path) -> None:
    extra = """[[corpus.eras]]
id = "legacy"
label = "One"

[[corpus.eras]]
id = "legacy"
label = "Two"
"""
    with pytest.raises(fetch.CorpusError, match="duplicate era id"):
        fetch.load_registry(_write_manifest(tmp_path / "manifest.toml", 2, extra))


def test_manifest_rejects_invalid_era_id(tmp_path: Path) -> None:
    extra = """[[corpus.eras]]
id = "Legacy Era"
label = "Bad id"
"""
    with pytest.raises(fetch.CorpusError, match="era ids must match"):
        fetch.load_registry(_write_manifest(tmp_path / "manifest.toml", 2, extra))


def test_manifest_rejects_unnamed_era(tmp_path: Path) -> None:
    extra = """[[corpus.eras]]
id = "legacy"
"""
    with pytest.raises(fetch.CorpusError, match="every era needs a label"):
        fetch.load_registry(_write_manifest(tmp_path / "manifest.toml", 2, extra))


def test_manifest_rejects_unknown_schema_version(tmp_path: Path) -> None:
    with pytest.raises(fetch.CorpusError, match="schema_version"):
        fetch.load_registry(_write_manifest(tmp_path / "manifest.toml", 3))


def test_shipped_manifest_loads() -> None:
    registry = fetch.load_registry()
    assert registry["fpdb-native-fixtures"].kind == "raw-room-hh"
    assert registry["phh-dataset-v4"].languages == ("en",)


def _record(**kwargs: object) -> coverage.HandRecord:
    defaults = {
        "corpus": "c",
        "file": "f.txt",
        "index": 1,
        "parser": "PokerStars",
        "room": "PokerStars",
        "status": "read",
        "variant": "holdem",
        "base": "hold",
        "limit": "nl",
        "kind": "ring",
        "currency": "USD",
        "date": "2010-05-01",
    }
    defaults.update(kwargs)
    return coverage.HandRecord(**defaults)  # type: ignore[arg-type]


def test_build_matrix_aggregates_per_parser() -> None:
    records = [
        _record(),
        _record(index=2, kind="tour", currency="T$", date="2020-01-01", variant="omahahi"),
        _record(index=3, file="f2.txt", status="rejected", category="parse-error"),
        _record(index=None, file="f3.txt", status="rejected", category="crash"),
        _record(index=None, file="f4.txt", status="skipped", category="no-hands"),
        _record(file="other.txt", parser="Fulltilt", room="Fulltilt"),
        _record(file="unknown.txt", parser="", room=""),
    ]
    matrix = coverage.build_matrix(records)
    stars = matrix["parsers"]["PokerStars"]
    assert stars["files"] == 4
    assert stars["hands"] == 3
    assert stars["accepted"] == 2
    # A file-level crash is a rejection, not a skip; a file-level skip stays a skip.
    assert stars["rejected"] == {"crash": 1, "parse-error": 1}
    assert stars["skipped"] == {"no-hands": 1}
    assert stars["variants"] == {"holdem": 1, "omahahi": 1}
    assert stars["kinds"] == {"ring": 1, "tour": 1}
    assert stars["currencies"] == ["T$", "USD"]
    assert stars["first_hand_date"] == "2010-05-01"
    assert stars["last_hand_date"] == "2020-01-01"
    assert stars["years"] == {"2010": 1, "2020": 1}
    assert matrix["parsers"]["Fulltilt"]["accepted"] == 1
    assert matrix["unattributed_files"] == ["c:unknown.txt"]


def test_find_gaps_flags_weak_and_narrow_parsers() -> None:
    matrix = coverage.build_matrix(
        [
            _record(parser="PokerStars", variant="holdem", kind="ring"),
            _record(parser="PokerStars", index=2, variant="holdem", kind="ring"),
        ]
    )
    registered = {"PokerStars": "PokerStars", "Boss": "Boss", "Fulltilt": "Fulltilt"}
    gaps = coverage.find_gaps(matrix, registered, min_hands=20)
    assert not any("no local fixture" in gap for gap in gaps)
    assert any("PokerStars" in gap and "weak coverage" in gap for gap in gaps)
    assert any("PokerStars" in gap and "no tournament hand" in gap for gap in gaps)
    assert any("PokerStars" in gap and "Hold'em only" in gap for gap in gaps)


def test_missing_parsers_lists_registered_parsers_without_fixtures() -> None:
    matrix = coverage.build_matrix([_record(parser="PokerStars")])
    assert coverage.missing_parsers(matrix, {"PokerStars": "PokerStars"}) == []
    assert coverage.missing_parsers(matrix, {"Boss": "Boss", "PokerStars": "PokerStars"}) == ["Boss"]


def test_registered_parsers_include_dispatched_ipoker_skins() -> None:
    registered = coverage.registered_parsers()
    assert registered["WinnerIPoker"] == "Winner Poker"
    assert registered["ChampionPokerIPoker"] == "ChampionPoker"


def test_find_gaps_stays_quiet_on_a_well_covered_parser() -> None:
    records = [
        _record(parser="PokerStars", index=index, kind="tour" if index % 2 else "ring", variant="omahahi" if index % 3 else "holdem")
        for index in range(1, 41)
    ]
    matrix = coverage.build_matrix(records)
    assert coverage.find_gaps(matrix, {"PokerStars": "PokerStars"}, min_hands=20) == []


def test_parser_aliases_accept_class_and_module_names() -> None:
    aliases = coverage.parser_aliases()
    assert aliases["PokerStars"] == "PokerStars"
    assert aliases["PokerStarsToFpdb"] == "PokerStars"
    assert aliases["FulltiltToFpdb"] == "Fulltilt"
    assert "base" not in aliases


def test_parser_aliases_accept_dispatched_ipoker_skin_classes() -> None:
    aliases = coverage.parser_aliases()
    assert aliases["WinnerIPoker"] == "WinnerIPoker"
    assert aliases["ChampionPokerIPoker"] == "ChampionPokerIPoker"


def test_emit_selections_filters_by_parser_alias(capsys: pytest.CaptureFixture[str]) -> None:
    assert coverage.main(["--emit-selections", "--parser", "PokerStarsToFpdb"]) == 0
    lines = capsys.readouterr().out.strip().splitlines()
    assert lines
    assert all(line.startswith("fpdb-native-fixtures:") for line in lines)


def test_emit_selections_filters_by_dispatched_skin_class(capsys: pytest.CaptureFixture[str]) -> None:
    assert coverage.main(["--emit-selections", "--parser", "WinnerIPoker"]) == 0
    lines = capsys.readouterr().out.strip().splitlines()
    assert lines
    assert all(line.startswith("fpdb-native-fixtures:") for line in lines)


def test_emit_selections_rejects_an_unknown_parser(capsys: pytest.CaptureFixture[str]) -> None:
    assert coverage.main(["--emit-selections", "--parser", "NoSuchParser"]) == 2
    assert "unknown parser" in capsys.readouterr().err


def test_scan_of_real_fixtures_produces_a_matrix(tmp_path: Path) -> None:
    """A bounded scan of the shipped fixtures exercises the whole pipeline."""
    output = tmp_path / "matrix.json"
    assert coverage.main(["--limit", "10", "--output", str(output)]) == 0
    report = json.loads(output.read_text(encoding="utf-8"))
    assert report["tool"] == "tools.corpus.coverage"
    assert report["corpora"] == ["fpdb-native-fixtures"]
    assert report["parsers"], "no parser was scanned"
    for entry in report["parsers"].values():
        assert entry["files"] >= 1
        assert set(entry) >= {"room", "hands", "accepted", "variants", "kinds", "currencies", "years"}
    assert isinstance(report["gaps"], list)


def test_scan_filters_by_site(tmp_path: Path) -> None:
    output = tmp_path / "matrix.json"
    assert coverage.main(["--site", "winamax", "--output", str(output)]) == 0
    report = json.loads(output.read_text(encoding="utf-8"))
    assert set(report["parsers"]) == {"Winamax"}


def test_private_directory_coverage_uses_anonymous_file_references(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    root = tmp_path / "private-player-folder"
    room = root / "PokerStars"
    room.mkdir(parents=True)
    (room / "account-name.txt").write_bytes(
        (Path(__file__).resolve().parents[1] / "tests/fixtures/hands/pokerstars/holdem/walk.txt").read_bytes()
    )
    output = tmp_path / "private-coverage.json"

    assert coverage.main(["--directory", str(root), "--output", str(output)]) == 0
    serialized = output.read_text(encoding="utf-8") + capsys.readouterr().out

    assert "account-name" not in serialized
    assert str(root) not in serialized
    report = json.loads(output.read_text(encoding="utf-8"))
    assert report["corpora"] == ["local-private"]
    assert report["parsers"]


def test_private_site_filter_excludes_unknown_room_files(tmp_path: Path) -> None:
    root = tmp_path / "private-player-folder"
    stars = root / "PokerStars"
    unknown = root / "unknown-room"
    stars.mkdir(parents=True)
    unknown.mkdir()
    hand = (Path(__file__).resolve().parents[1] / "tests/fixtures/hands/pokerstars/holdem/walk.txt").read_bytes()
    (stars / "stars.txt").write_bytes(hand)
    (unknown / "other.txt").write_bytes(hand)
    output = tmp_path / "site-filtered.json"

    assert coverage.main(["--directory", str(root), "--site", "PokerStars", "--output", str(output)]) == 0

    report = json.loads(output.read_text(encoding="utf-8"))
    assert report["unattributed_files"] == []
    assert set(report["parsers"]) == {"PokerStars"}
