"""Tests for the revision-neutral Hand Review measurement harness (#976)."""

from __future__ import annotations

import csv
import json
import sqlite3
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from tools.hand_review_certification.fixture import build_fixture, sha256_file
from tools.hand_review_certification.recorder import ConnectionRecorder, QueryRecorder, statement_label
from tools.hand_review_certification.report import combine_runs, compare_runs, summarize, write_run

REPO = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def small_fixture(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, dict[str, Any]]:
    out_dir = tmp_path_factory.mktemp("hand-review-fixture")
    manifest = build_fixture(REPO, out_dir, cash_hands=30, tournament_hands=6, seed=976)
    return out_dir, manifest


def test_fixture_manifest_records_schema_counts_and_hashes(small_fixture: tuple[Path, dict[str, Any]]) -> None:
    out_dir, manifest = small_fixture

    assert manifest["seed"] == 976
    assert manifest["distributions"] == {
        "cash_hands": 30,
        "tournament_hands": 6,
        "reviewed": 3,
        "unreviewed": 4,
        "notes": 2,
        "overflow_bookmarks": 0,
    }
    assert manifest["row_counts"]["Hands"] == 36
    assert manifest["row_counts"]["HandTags"] == 20
    assert manifest["database_sha256"] == sha256_file(out_dir / "fixture.sqlite3")
    assert manifest["schema_sha256"] == sha256_file(out_dir / "schema.sql")
    assert len(manifest["database_sha256"]) == 64
    assert set(manifest["source_files"]) == {
        "regression-test-files/cash/Stars/Flop/NLHE-6max-EUR-0.05-0.10-200911.txt",
        "regression-test-files/tour/Stars/Flop/NLHE-6max-MTT-USD-125-201505.old.converted.tourney.txt",
    }


def test_fixture_rows_are_live_and_relational(small_fixture: tuple[Path, dict[str, Any]]) -> None:
    out_dir, _manifest = small_fixture
    connection = sqlite3.connect(out_dir / "fixture.sqlite3")
    try:
        assert connection.execute("SELECT COUNT(*) FROM Hands").fetchone()[0] == 36
        assert (
            connection.execute(
                "SELECT COUNT(*) FROM Hands h WHERE NOT EXISTS (SELECT 1 FROM HandsPlayers hp WHERE hp.handId = h.id)",
            ).fetchone()[0]
            == 0
        )
        assert (
            connection.execute(
                "SELECT COUNT(*) FROM Hands h WHERE NOT EXISTS (SELECT 1 FROM HandsActions ha WHERE ha.handId = h.id)",
            ).fetchone()[0]
            == 0
        )
        live = connection.execute(
            """
            SELECT COUNT(*) FROM HandBookmarks b
            WHERE EXISTS (
                SELECT 1 FROM Hands h JOIN Gametypes g ON g.id = h.gametypeId
                WHERE h.id = b.handId AND g.siteId = b.siteId AND h.siteHandNo = b.siteHandNo
            )
            """,
        ).fetchone()[0]
        assert live == connection.execute("SELECT COUNT(*) FROM HandBookmarks").fetchone()[0]
        names = {row[0] for row in connection.execute("SELECT name FROM HandTags")}
        assert "unicode-√" in names and "\ufeffBOM tag" in names and "é tude" in names
    finally:
        connection.close()


def test_the_seed_changes_the_fixture_not_just_its_manifest(tmp_path: Path) -> None:
    first = build_fixture(REPO, tmp_path / "first", cash_hands=5, tournament_hands=1, seed=976)
    second = build_fixture(REPO, tmp_path / "second", cash_hands=5, tournament_hands=1, seed=977)

    assert first["database_sha256"] != second["database_sha256"]
    first_db = sqlite3.connect(tmp_path / "first" / "fixture.sqlite3")
    second_db = sqlite3.connect(tmp_path / "second" / "fixture.sqlite3")
    try:
        first_number = first_db.execute("SELECT siteHandNo FROM Hands WHERE id = 1").fetchone()[0]
        second_number = second_db.execute("SELECT siteHandNo FROM Hands WHERE id = 1").fetchone()[0]
        assert first_number != second_number
    finally:
        first_db.close()
        second_db.close()


def test_recorder_counts_rows_phases_and_normalized_labels() -> None:
    raw = sqlite3.connect(":memory:")
    recorder = QueryRecorder()
    connection = ConnectionRecorder(raw, recorder)
    with recorder.scope("setup"):
        connection.cursor().execute("CREATE TABLE Hands (id INTEGER PRIMARY KEY, heroSeat INT)")
        connection.cursor().execute("INSERT INTO Hands VALUES (1, 2)")
    recorder.reset()
    with recorder.scope("population"):
        rows = connection.cursor().execute("SELECT heroSeat FROM Hands WHERE id = ?", (1,)).fetchall()
    with recorder.scope("paint"):
        pass

    assert rows == [(2,)]
    assert recorder.summary()["statements"] == 1
    assert recorder.summary()["rows"] == 1
    assert [scope.name for scope in recorder.scopes] == ["population", "paint"]
    assert statement_label("select heroseat from Hands where id = 1") == statement_label(
        "select heroseat from Hands where id = 999"
    )
    raw.close()


def _result(label: str, wall: float, *, workload: str = "cash_full_load", ids: str = "same") -> dict[str, Any]:
    return {
        "revision": f"{label}-sha",
        "label": label,
        "fixture_clone": "test-clone",
        "workload": workload,
        "viewer": "cash",
        "filter": "all",
        "filter_state": "all",
        "filter_tags": [],
        "filter_mode": "any",
        "connection": "warm",
        "cache": "fresh",
        "page_size": 100,
        "page": "first",
        "repeat": 0,
        "operation_ms": wall - 1,
        "paint_ms": 1.0,
        "wall_ms": wall,
        "model_rows": 100,
        "rendered_ids_match": True,
        "rendered_row_count": 100,
        "expected_row_count": 100,
        "population_count": 100,
        "ids_sha256": ids,
        "private_leaks": [],
        "value": {},
        "queries": [
            {
                "phase": "metadata",
                "label": "metadata_read",
                "statements": 2,
                "rows": 20,
                "execute_ms": 1.0,
                "fetch_ms": 1.0,
                "errors": 0,
                "sql_sample": "SELECT metadata",
            },
            {
                "phase": "paint",
                "label": "paint_read",
                "statements": 0,
                "rows": 0,
                "execute_ms": 0.0,
                "fetch_ms": 0.0,
                "errors": 0,
                "sql_sample": "",
            },
        ],
        "scopes": [],
        "statement_count": 2,
        "rows_fetched": 20,
        "execute_ms": 1.0,
        "fetch_ms": 1.0,
    }


def _write_summary(path: Path, label: str, results: list[dict[str, Any]]) -> None:
    path.mkdir(parents=True)
    payload = {"manifest": {"label": label, "revision": f"{label}-sha"}, "summaries": summarize(results)}
    (path / "summary.json").write_text(json.dumps(payload), encoding="utf-8")


def _write_raw_section(
    path: Path,
    fixture_root: Path,
    results: list[dict[str, Any]],
    *,
    suite: str,
    repeats: int = 1,
) -> None:
    fixture_root.mkdir(parents=True, exist_ok=True)
    (fixture_root / "fixture-manifest.json").write_text(
        json.dumps({"database_sha256": "fixture-hash"}), encoding="utf-8"
    )
    manifest = {
        "label": "candidate",
        "revision": "candidate-sha",
        "repo": "/repo",
        "fixture_path": str(fixture_root / "fixture.sqlite3"),
        "repeats": repeats,
        "suite": suite,
        "page_sizes": [100],
        "python": "test-python",
        "platform": "test-platform",
        "qt": "test-qt",
        "environment": {"QT_QPA_PLATFORM": "offscreen"},
        "results": len(results),
    }
    runner = SimpleNamespace(
        out_dir=path,
        fixture=fixture_root / "fixture.sqlite3",
        results=results,
        notes=[],
        work_root=path / "work",
        manifest=lambda: manifest,
    )
    write_run(runner)  # type: ignore[arg-type]


def test_combine_preserves_raw_samples_and_hashes_disjoint_sections(tmp_path: Path) -> None:
    fixture_root = tmp_path / "fixture"
    first = tmp_path / "first"
    second = tmp_path / "second"
    _write_raw_section(first, fixture_root, [_result("candidate", 100.0)], suite="cash_loads")
    _write_raw_section(
        second,
        fixture_root,
        [_result("candidate", 110.0, workload="cash_cached_page")],
        suite="cash_pages",
    )

    payload = combine_runs([first, second], tmp_path / "combined")

    assert len(payload["results"]) == 2
    assert payload["manifest"]["suite"] == "combined"
    assert payload["manifest"]["results"] == 2
    assert [section["suite"] for section in payload["manifest"]["sections"]] == ["cash_loads", "cash_pages"]
    assert all(len(section["measurements_sha256"]) == 64 for section in payload["manifest"]["sections"])
    assert (tmp_path / "combined" / "measurements.csv").exists()


def test_combine_rejects_duplicate_or_incomplete_sections(tmp_path: Path) -> None:
    fixture_root = tmp_path / "fixture"
    first = tmp_path / "first"
    second = tmp_path / "second"
    _write_raw_section(first, fixture_root, [_result("candidate", 100.0)], suite="cash_loads")
    _write_raw_section(second, fixture_root, [_result("candidate", 100.0)], suite="cash_loads_again")
    with pytest.raises(ValueError, match="duplicates workloads"):
        combine_runs([first, second], tmp_path / "combined-duplicate")

    incomplete = tmp_path / "incomplete"
    _write_raw_section(incomplete, fixture_root, [_result("candidate", 100.0)], suite="cash_loads", repeats=2)
    with pytest.raises(ValueError, match="incomplete repeat sets"):
        combine_runs([incomplete], tmp_path / "combined-incomplete")


def test_combine_rejects_duplicate_repeat_within_a_section(tmp_path: Path) -> None:
    fixture_root = tmp_path / "fixture"
    section = tmp_path / "section"
    _write_raw_section(
        section,
        fixture_root,
        [_result("candidate", 100.0), _result("candidate", 110.0)],
        suite="cash_loads",
    )

    with pytest.raises(ValueError, match="duplicate repeat"):
        combine_runs([section], tmp_path / "combined-duplicate-repeat")


def test_comparison_passes_within_budget_and_marks_candidate_only(tmp_path: Path) -> None:
    baseline = tmp_path / "baseline"
    candidate = tmp_path / "candidate"
    _write_summary(baseline, "baseline", [_result("baseline", 100.0)])
    _write_summary(
        candidate,
        "candidate",
        [_result("candidate", 105.0), _result("candidate", 110.0, workload="candidate_only")],
    )

    result = compare_runs({"baseline": baseline, "candidate": candidate}, tmp_path / "out")

    assert result["pass"]
    compared = next(row for row in result["comparisons"] if row["status"] == "compared")
    assert compared["median_delta_percent"] == pytest.approx(5.0)
    assert any(row["status"] == "candidate_only" for row in result["comparisons"])


def test_comparison_rejects_budget_and_id_regressions(tmp_path: Path) -> None:
    baseline = tmp_path / "baseline"
    candidate = tmp_path / "candidate"
    _write_summary(baseline, "baseline", [_result("baseline", 100.0)])
    _write_summary(candidate, "candidate", [_result("candidate", 120.0, ids="different")])

    result = compare_runs({"baseline": baseline, "candidate": candidate}, tmp_path / "out")

    assert not result["pass"]
    assert not result["hard_gates"]["latency_budget"]
    assert not result["hard_gates"]["equivalent_ids_match"]


def test_comparison_rejects_failed_rendered_rows(tmp_path: Path) -> None:
    baseline = tmp_path / "baseline"
    candidate = tmp_path / "candidate"
    _write_summary(baseline, "baseline", [_result("baseline", 100.0)])
    failed = _result("candidate", 100.0)
    failed["rendered_ids_match"] = False
    failed["rendered_row_count"] = 99
    _write_summary(candidate, "candidate", [failed])

    result = compare_runs({"baseline": baseline, "candidate": candidate}, tmp_path / "out")

    assert not result["pass"]
    assert not result["hard_gates"]["rendered_rows_match"]


def test_comparison_fails_closed_when_rendering_evidence_is_missing(tmp_path: Path) -> None:
    baseline = tmp_path / "baseline"
    candidate = tmp_path / "candidate"
    missing = _result("candidate", 100.0)
    del missing["rendered_ids_match"]
    _write_summary(baseline, "baseline", [_result("baseline", 100.0)])
    _write_summary(candidate, "candidate", [missing])

    result = compare_runs({"baseline": baseline, "candidate": candidate}, tmp_path / "out")

    assert not result["pass"]
    assert not result["hard_gates"]["rendered_rows_match"]


def test_non_plain_workload_is_reported_without_applying_the_page_budget(tmp_path: Path) -> None:
    baseline = tmp_path / "baseline"
    candidate = tmp_path / "candidate"
    _write_summary(baseline, "baseline", [_result("baseline", 100.0, workload="cash_population_metadata")])
    _write_summary(candidate, "candidate", [_result("candidate", 150.0, workload="cash_population_metadata")])

    result = compare_runs({"baseline": baseline, "candidate": candidate}, tmp_path / "out")

    compared = result["comparisons"][0]
    assert compared["median_delta_percent"] == pytest.approx(50.0)
    assert compared["budget_applicable"] is False
    assert compared["budget_pass"] is None
    assert result["hard_gates"]["latency_budget"]
    markdown = (tmp_path / "out" / "summary.md").read_text(encoding="utf-8")
    assert "50.00" in markdown and "n/a" in markdown


def test_candidate_only_row_keeps_its_measurements_and_a_missing_baseline(tmp_path: Path) -> None:
    baseline = tmp_path / "baseline"
    candidate = tmp_path / "candidate"
    _write_summary(baseline, "baseline", [_result("baseline", 100.0)])
    _write_summary(
        candidate,
        "candidate",
        [_result("candidate", 100.0), _result("candidate", 125.0, workload="edit_note")],
    )

    result = compare_runs({"baseline": baseline, "candidate": candidate}, tmp_path / "out")

    extra = next(row for row in result["comparisons"] if row["workload"] == "edit_note")
    assert extra["status"] == "candidate_only"
    assert extra["candidate_wall_p50_ms"] == 125.0
    assert "baseline_wall_p50_ms" not in extra
    assert extra["ids_match"] is None
    markdown = (tmp_path / "out" / "summary.md").read_text(encoding="utf-8")
    assert "edit_note" in markdown and "125.00" in markdown


def test_raw_csv_keeps_run_and_sql_labels_separate(tmp_path: Path) -> None:
    result = _result("candidate", 100.0)
    runner = SimpleNamespace(
        out_dir=tmp_path,
        fixture=tmp_path / "fixture.sqlite3",
        results=[result],
        notes=[],
        work_root=tmp_path / "work",
        manifest=lambda: {"label": "candidate", "revision": "candidate-sha"},
    )

    write_run(runner)  # type: ignore[arg-type]

    with (tmp_path / "queries.csv").open(encoding="utf-8", newline="") as stream:
        rows = list(csv.DictReader(stream))
    metadata = next(row for row in rows if row["phase"] == "metadata")
    assert metadata["run_label"] == "candidate"
    assert metadata["sql_label"] == "metadata_read"
    assert metadata["fixture_clone"] == "test-clone"
    assert (tmp_path / "measurements.json").exists()
    assert (tmp_path / "measurements.csv").exists()
