"""The versioned longitudinal export format (#1062, third tranche).

The corpus is the shared hand-checked one from
``tests/test_research_longitudinal.py``: day 1 is 8 hands in two sessions
(5 and 3 hands) at one stake, day 2 plus is 6 hands over two stakes
(4 at bb 200, 2 at bb 100), and the whole history carries dated stake
transitions. Every name is synthetic.
"""

from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest

from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.research_export import REDACTED, ExportConfig, verify_manifest
from fpdb_3_legacy.research_longitudinal import Window
from fpdb_3_legacy.research_longitudinal_export import (
    KIND_LONGITUDINAL_STUDY,
    LONGITUDINAL_JSON_SCHEMA,
    LongitudinalExport,
    export_longitudinal_study,
    load_longitudinal_export,
    validate_longitudinal_document,
)
from tests.helpers import analytics_golden as golden
from tests.helpers import research_export_validator as validator
from tests.test_research_longitudinal import DAY1, DAY2_PLUS, HERO, seed_longitudinal_corpus


@pytest.fixture(scope="module")
def export_db(tmp_path_factory: pytest.TempPathFactory) -> Database:
    """A throwaway SQLite database holding only the synthetic corpus."""
    tmp = tmp_path_factory.mktemp("research-longitudinal-export")
    config = golden.build_config(tmp)
    database = Database(config)
    database.recreate_tables()
    seed_longitudinal_corpus(database.get_cursor(), "?")
    database.commit()
    return database


def _walk_keys(value: Any) -> set[str]:
    """Every key anywhere in a JSON-shaped document."""
    keys: set[str] = set()
    if isinstance(value, dict):
        for key, item in value.items():
            keys.add(key)
            keys |= _walk_keys(item)
    elif isinstance(value, list):
        for item in value:
            keys |= _walk_keys(item)
    return keys


# ---------------------------------------------------------------------------
# Round-trip, determinism and the independent validator.
# ---------------------------------------------------------------------------


def test_the_export_round_trips_through_files_and_the_independent_validator(export_db: Database, tmp_path: Any) -> None:
    export = export_longitudinal_study(export_db, HERO, DAY1)
    paths = export.write(tmp_path / "out")

    assert load_longitudinal_export(paths["document"]) == export.document
    assert json.loads(paths["manifest"].read_text(encoding="utf-8")) == export.manifest
    # #1061's own verifier works unchanged on the longitudinal manifest.
    assert verify_manifest(export.manifest, export.document)
    # The independent validator shares no code with the writer.
    assert not validator.validate_against_schema(export.document, LONGITUDINAL_JSON_SCHEMA)
    assert validator.independent_content_hash(export.document) == export.manifest["content_hash"]
    validate_longitudinal_document(export.document)


def test_the_export_is_deterministic(export_db: Database, tmp_path: Any) -> None:
    first = export_longitudinal_study(export_db, HERO, DAY1)
    second = export_longitudinal_study(export_db, HERO, DAY1)

    assert first.hash == second.hash
    assert json.dumps(first.document, sort_keys=True) == json.dumps(second.document, sort_keys=True)
    first_paths = first.write(tmp_path / "a")
    second_paths = second.write(tmp_path / "b")
    assert first_paths["document"].read_bytes() == second_paths["document"].read_bytes()
    assert first_paths["manifest"].read_bytes() == second_paths["manifest"].read_bytes()


def test_the_manifest_describes_the_question_from_the_redacted_criteria(export_db: Database) -> None:
    export = export_longitudinal_study(export_db, HERO, DAY1, study_id="demo-study")

    assert export.document["study_id"] == "demo-study"
    description = export.manifest["query_description"]
    assert KIND_LONGITUDINAL_STUDY in description
    assert "Hero" not in description
    assert REDACTED in description
    assert export.manifest["counts"]["redactions"] == len(export.document["redactions"])


# ---------------------------------------------------------------------------
# The privacy boundary: no raw identifiers, permissions honored.
# ---------------------------------------------------------------------------


def test_no_raw_identifiers_reach_the_document_by_default(export_db: Database) -> None:
    export = export_longitudinal_study(export_db, HERO, Window())
    text = json.dumps(export.document)

    # No hand ids, no exact hand timestamps, no screen names, anywhere.
    keys = _walk_keys(export.document)
    assert "hand_ids" not in keys
    assert "actual_start" not in keys
    assert "actual_end" not in keys
    assert "hand_id" not in keys
    assert "Hero" not in text
    assert "Villain" not in text
    # The identity filter is redacted, and the redaction is recorded.
    assert export.document["population"]["criteria"]["player"] == REDACTED
    assert any(entry["field"] == "filters.player" for entry in export.document["redactions"])
    assert export.document["disclosure_review"]["reviewed"] is False


def test_rake_is_withheld_unless_permitted(export_db: Database) -> None:
    default = export_longitudinal_study(export_db, HERO, DAY1)
    assert default.document["report"]["rake_minor"] is None
    assert default.document["report"]["rake_per_100_hands"] is None
    assert default.document["disclosure_review"]["rake_included"] is False
    assert any(entry["field"] == "report.rake_minor" for entry in default.document["redactions"])

    permitted = export_longitudinal_study(export_db, HERO, DAY1, config=ExportConfig(include_rake=True))
    # Day 1 is 8 hands at 5 cents of rake each.
    assert permitted.document["report"]["rake_minor"] == 40.0
    assert permitted.document["disclosure_review"]["rake_included"] is True
    for permitted_rake in (False, True):
        config = ExportConfig(include_rake=permitted_rake, small_cell_threshold=0)
        report = export_longitudinal_study(export_db, HERO, DAY1, config=config).document["report"]
        assert report["rake_minor"] == (40 if permitted_rake else None)
        assert report["ev"]["calculated_hands"] == 2
        assert report["ev"]["bb_calculated_hands"] == 2
        assert report["rewards_status"] == "not_recorded"
    small = export_longitudinal_study(export_db, HERO, DAY1, config=ExportConfig(small_cell_threshold=10))
    assert small.document["report"]["ev"]["ev_bb_per_100"] is None
    assert small.document["report"]["rake_minor"] is None


def test_stake_sections_follow_the_stake_permission(export_db: Database) -> None:
    withheld = export_longitudinal_study(export_db, HERO, Window(), config=ExportConfig(include_stakes=False))
    assert withheld.document["report"]["stake_exposure"] == []
    assert withheld.document["transitions"] == []
    assert "report.stake_exposure" in withheld.document["suppression"]["withheld_sections"]
    assert "transitions" in withheld.document["suppression"]["withheld_sections"]
    assert withheld.document["disclosure_review"]["stakes_disclosed"] is False

    permitted = export_longitudinal_study(export_db, HERO, Window())
    assert permitted.document["report"]["stake_exposure"]
    assert permitted.document["transitions"]
    assert permitted.document["disclosure_review"]["stakes_disclosed"] is True
    # The dated events keep their date and their stakes, never their hand id.
    for event in permitted.document["transitions"]:
        assert "hand_id" not in event
        assert "at" in event
        assert "direction" in event


def test_the_uncertainty_interval_follows_its_permission(export_db: Database) -> None:
    default = export_longitudinal_study(export_db, HERO, DAY1)
    uncertainty = default.document["report"]["uncertainty"]
    assert uncertainty["status"] == "cluster_bootstrap"
    assert uncertainty["low"] is not None and uncertainty["high"] is not None

    withheld = export_longitudinal_study(export_db, HERO, DAY1, config=ExportConfig(include_intervals=False))
    uncertainty = withheld.document["report"]["uncertainty"]
    assert uncertainty["low"] is None and uncertainty["high"] is None
    assert uncertainty["status"] == "cluster_bootstrap"
    assert uncertainty["unit"] == "session"


# ---------------------------------------------------------------------------
# Small-cell suppression.
# ---------------------------------------------------------------------------


def test_the_quote_series_is_withheld_whole_when_a_session_is_small(export_db: Database) -> None:
    # Day 1's sessions hold 5 and 3 hands: under the default threshold of 5
    # the second session is a small cell, so the chained series is withheld
    # whole rather than punched full of holes a reader could subtract out.
    export = export_longitudinal_study(export_db, HERO, DAY1)
    assert export.document["quotes"] == []
    assert "quotes" in export.document["suppression"]["withheld_sections"]
    assert export.document["suppression"]["suppressed_cells"] == 2
    assert export.quotes_csv is None
    assert any("withheld whole" in note for note in export.document["notes"])


def test_the_quote_series_travels_when_every_session_meets_the_threshold(export_db: Database, tmp_path: Any) -> None:
    export = export_longitudinal_study(export_db, HERO, DAY1, config=ExportConfig(small_cell_threshold=3))
    quotes = export.document["quotes"]
    assert len(quotes) == 2
    # The hand-checked day-1 candles, chained.
    assert (quotes[0]["open_bb"], quotes[0]["close_bb"]) == (0.0, 5.0)
    assert (quotes[1]["open_bb"], quotes[1]["close_bb"]) == (5.0, 3.5)
    assert export.quotes_csv is not None
    assert export.quotes_csv.splitlines()[0].startswith("number,start,end,hands")
    paths = export.write(tmp_path / "quotes-out")
    assert paths["quotes"].name == "quotes.csv"
    assert paths["quotes"].read_text(encoding="utf-8") == export.quotes_csv


def test_stake_rows_under_the_threshold_are_withheld_one_by_one(export_db: Database) -> None:
    # Day 2 plus holds 4 hands at bb 200 and 2 at bb 100: both rows are under
    # the default threshold of 5.
    export = export_longitudinal_study(export_db, HERO, DAY2_PLUS)
    assert export.document["report"]["stake_exposure"] == []
    assert export.document["suppression"]["suppressed_cells"] >= 2

    permitted = export_longitudinal_study(export_db, HERO, DAY2_PLUS, config=ExportConfig(small_cell_threshold=2))
    rows = permitted.document["report"]["stake_exposure"]
    assert [row["hands"] for row in rows] == [2, 4]
    assert [row["big_blind_minor"] for row in rows] == [100.0, 200.0]


# ---------------------------------------------------------------------------
# Windows, including the hand-count kind #1061's population export refuses.
# ---------------------------------------------------------------------------


def test_a_hand_count_window_exports_without_naming_any_hand(export_db: Database) -> None:
    window = Window(end=datetime(2026, 3, 4), hand_count=5)
    export = export_longitudinal_study(export_db, HERO, window)

    assert export.document["population"]["window"]["hand_count"] == 5
    assert export.document["sample"]["hands"] == 5
    assert "hand_ids" not in _walk_keys(export.document)
    assert verify_manifest(export.manifest, export.document)


def test_an_empty_window_exports_its_zeros(export_db: Database) -> None:
    export = export_longitudinal_study(export_db, HERO, Window(start=datetime(2027, 1, 1)))

    assert export.document["sample"] == {"hands": 0, "sessions": 0, "distinct_days": 0, "players": 0}
    assert export.document["transitions"] == []
    assert export.document["quotes"] == []
    assert verify_manifest(export.manifest, export.document)
    validate_longitudinal_document(export.document)


# ---------------------------------------------------------------------------
# The version gate.
# ---------------------------------------------------------------------------


def test_the_version_gate_refuses_what_it_cannot_read(export_db: Database) -> None:
    document = export_longitudinal_study(export_db, HERO, DAY1).document

    with pytest.raises(ValueError, match="unknown export schema"):
        validate_longitudinal_document({**document, "schema": "some.other-schema"})
    with pytest.raises(ValueError, match="newer than"):
        validate_longitudinal_document({**document, "schema_version": 999})
    with pytest.raises(ValueError, match="unknown export kind"):
        validate_longitudinal_document({**document, "kind": "aggregate_population_observations"})
    with pytest.raises(ValueError, match="missing 'report'"):
        validate_longitudinal_document({key: value for key, value in document.items() if key != "report"})
    with pytest.raises(ValueError, match="non-negative integer"):
        validate_longitudinal_document({**document, "sample": {**document["sample"], "hands": -1}})
    with pytest.raises(ValueError, match="must be an object"):
        validate_longitudinal_document([1, 2, 3])


def test_the_independent_validator_catches_a_broken_document(export_db: Database) -> None:
    document = export_longitudinal_study(export_db, HERO, DAY1).document
    broken = {**document, "kind": "something_else"}

    assert validator.validate_against_schema(broken, LONGITUDINAL_JSON_SCHEMA)
    with pytest.raises(ValueError, match="unknown export kind"):
        validate_longitudinal_document(broken)


def test_the_export_object_exposes_its_hash(export_db: Database) -> None:
    export: LongitudinalExport = export_longitudinal_study(export_db, HERO, DAY1)

    assert export.hash == export.manifest["content_hash"]
    assert export.hash.startswith("sha256:")


# ---------------------------------------------------------------------------
# The small-window boundary: a small cell cannot expose a single hand.
# ---------------------------------------------------------------------------


def test_a_small_window_withholds_its_results(export_db: Database) -> None:
    # The last hand before day 2 is hand 8 (2026-03-01 11:10, -50 cents at
    # bb 100): a one-hand window must not export that hand's result through
    # the window-level fields.
    export = export_longitudinal_study(export_db, HERO, Window(end=datetime(2026, 3, 2), hand_count=1))
    report = export.document["report"]

    assert export.document["sample"]["hands"] == 1
    assert report["profit_minor"] is None
    assert report["profit_bb"] is None
    assert report["bb_per_100"] is None
    assert report["max_drawdown_minor"] is None
    assert report["max_drawdown_bb"] is None
    assert report["ev"]["ev_bb_per_100"] is None
    assert report["uncertainty"]["low"] is None and report["uncertainty"]["high"] is None
    # Counts and composition stay: they are the document-level sample.
    assert report["hands"] == 1
    assert report["games"] == ["holdem"]
    assert "report.results" in export.document["suppression"]["withheld_sections"]
    assert any(entry["field"] == "report.results" for entry in export.document["redactions"])
    assert verify_manifest(export.manifest, export.document)
    validate_longitudinal_document(export.document)


def test_a_small_window_withholds_its_events(export_db: Database) -> None:
    # Hands 8 and 9 straddle a stake change (bb 100 -> bb 200): the bound sits
    # at hand 10's timestamp (10:05), which the strict cutoff excludes, so the
    # last two hands inside the window are exactly 8 (11:10 day 1) and 9
    # (10:00 day 2). A two-hand window must not export the dated event either.
    window = Window(end=datetime(2026, 3, 2, 10, 5), hand_count=2)
    export = export_longitudinal_study(export_db, HERO, window)

    assert export.document["sample"]["hands"] == 2
    assert export.document["transitions"] == []
    assert "transitions" in export.document["suppression"]["withheld_sections"]

    # A threshold of 0 disables suppression explicitly: the event travels,
    # date-coarsened.
    permitted = export_longitudinal_study(export_db, HERO, window, config=ExportConfig(small_cell_threshold=0))
    events = permitted.document["transitions"]
    assert len(events) == 1
    assert events[0]["at"] == "2026-03-02"
    assert events[0]["direction"] == "up"
    assert (events[0]["from_big_blind_minor"], events[0]["to_big_blind_minor"]) == (100.0, 200.0)


def test_a_normal_window_still_exports_its_results(export_db: Database) -> None:
    # Day 1 holds 8 hands, above the default threshold: nothing changes.
    export = export_longitudinal_study(export_db, HERO, DAY1)
    report = export.document["report"]

    assert report["profit_minor"] == 350.0
    assert report["profit_bb"] == pytest.approx(3.5)
    assert report["bb_per_100"] == pytest.approx(43.75)
    assert report["max_drawdown_minor"] == 200.0
    assert report["ev"]["ev_bb_per_100"] == pytest.approx(300.0)
    assert report["uncertainty"]["low"] is not None and report["uncertainty"]["high"] is not None
    assert "report.results" not in export.document["suppression"]["withheld_sections"]


# ---------------------------------------------------------------------------
# Observed timestamps are coarsened to dates.
# ---------------------------------------------------------------------------


def test_transition_dates_are_coarsened(export_db: Database) -> None:
    export = export_longitudinal_study(export_db, HERO, Window())
    events = export.document["transitions"]

    # The shared corpus changes stake three times: up at hand 9, down at
    # hand 13, and a USD -> EUR change at hand 15.
    assert len(events) == 3
    for event in events:
        assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", event["at"])
        assert "hand_id" not in event
    assert events[0]["at"] == "2026-03-02"
    assert events[0]["direction"] == "up"
    assert (events[0]["from_big_blind_minor"], events[0]["to_big_blind_minor"]) == (100.0, 200.0)
    assert events[2]["at"] == "2026-03-05"
    assert events[2]["direction"] == "incomparable"


def test_quote_bounds_are_coarsened_to_dates(export_db: Database, tmp_path: Any) -> None:
    export = export_longitudinal_study(export_db, HERO, DAY1, config=ExportConfig(small_cell_threshold=3))
    quotes = export.document["quotes"]

    assert len(quotes) == 2
    for quote in quotes:
        assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", quote["start"])
        assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", quote["end"])
    assert quotes[0]["start"] == "2026-03-01"
    assert quotes[1]["end"] == "2026-03-01"
    # The CSV carries the same coarsened bounds: no exact hand time anywhere.
    assert export.quotes_csv is not None
    assert ":" not in export.quotes_csv
    paths = export.write(tmp_path / "coarsened")
    assert paths["quotes"].read_text(encoding="utf-8") == export.quotes_csv


# ---------------------------------------------------------------------------
# A re-write never leaves a stale quotes file behind.
# ---------------------------------------------------------------------------


def test_a_rewrite_removes_a_stale_quotes_file(export_db: Database, tmp_path: Any) -> None:
    target = tmp_path / "shared-dir"
    with_quotes = export_longitudinal_study(export_db, HERO, DAY1, config=ExportConfig(small_cell_threshold=3))
    paths = with_quotes.write(target)
    assert (target / "quotes.csv").exists()

    # A subsequent export to the same directory withholds the quote series:
    # the stale file must go, and the manifest must say so.
    without_quotes = export_longitudinal_study(export_db, HERO, DAY1)
    paths = without_quotes.write(target)
    assert not (target / "quotes.csv").exists()
    assert "quotes" not in paths
    assert without_quotes.manifest["files"]["quotes"] is None
    assert load_longitudinal_export(paths["document"]) == without_quotes.document
    assert verify_manifest(without_quotes.manifest, without_quotes.document)

    # And the reverse direction still writes the file when the series travels.
    paths = with_quotes.write(target)
    assert (target / "quotes.csv").read_text(encoding="utf-8") == with_quotes.quotes_csv


@pytest.mark.parametrize("failure", ["prepare", "install"])
def test_failed_export_preserves_existing_files(tmp_path, monkeypatch, failure):
    target = tmp_path / "export"
    target.mkdir()
    originals = {name: f"previous {name}" for name in ("longitudinal.json", "manifest.json", "quotes.csv")}
    for name, content in originals.items():
        (target / name).write_text(content, encoding="utf-8")
    write_text, replace = Path.write_text, Path.replace

    def fail_write(path, *args, **kwargs):
        if failure == "prepare" and path.name == "manifest.json":
            raise OSError("write failed")
        return write_text(path, *args, **kwargs)

    def fail_replace(path, destination):
        if failure == "install" and path.name == "manifest.json" and Path(destination) == target / path.name:
            raise OSError("rename failed")
        return replace(path, destination)

    monkeypatch.setattr(Path, "write_text", fail_write)
    monkeypatch.setattr(Path, "replace", fail_replace)
    export = LongitudinalExport(document={"new": True}, manifest={}, quotes_csv="new quotes")
    with pytest.raises(OSError):
        export.write(target)
    assert {path.name: path.read_text(encoding="utf-8") for path in target.iterdir()} == originals
