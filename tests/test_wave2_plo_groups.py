"""Local grouping and disclosure-boundary tests for checked-through rivers."""
from dataclasses import replace

from fpdb_3_legacy import plo_checkthrough_research as study
from tests import test_wave2_plo_semantics as semantics

synthetic_db = semantics.synthetic_db


def test_grouped_native_history_reconciles_without_identifiers(synthetic_db):
    summary, local = study.checkthrough_analysis(synthetic_db)
    grouped = study.grouped_summary(synthetic_db)
    for line in ("R1", "R2"):
        rows = [row for row in grouped["groups"] if row["line"] == line]
        assert sum(row["decisions"] for row in rows) == summary["lines"][line]["D10"]
        for field in ("folds", "calls", "raises"):
            index = {"folds": "D11", "calls": "D12", "raises": "D13"}[field]
            assert sum(row[field] for row in rows) == summary["lines"][line][index]
    assert len({(e.hand, e.response_action) for e in local}) == len(local)
    assert all("hand" not in row and "player" not in row and "session" not in row
               for row in grouped["groups"])


def test_grouping_preserves_unknown_clusters_and_separates_scope(monkeypatch):
    base = study.LocalExposure(1, 8, 2, 3, "R1", 17, 6, 100, "25_to_50", "2026-09", "pot", "folds")
    local = (
        base,
        replace(base, hand=2, player=None, session=None, response="calls"),
        replace(base, hand=3, line="R2", response=None),
        replace(base, hand=4, texture=None, month=None, response="raises"),
    )
    monkeypatch.setattr(study, "checkthrough_analysis", lambda *args, **kwargs: (
        {"denominators": {}, "lines": {}}, local,
    ))
    groups = study.grouped_summary(object())["groups"]
    first = next(row for row in groups if row["line"] == "R1" and row["texture"] == 17)
    assert (first["decisions"], first["hands"], first["folds"], first["calls"]) == (2, 2, 1, 1)
    assert first["players"] is None and first["sessions"] is None
    censored = next(row for row in groups if row["line"] == "R2")
    assert censored["decisions"] == 0 and censored["censored"] == 1
    assert any(row["texture"] is None and row["month"] is None for row in groups)


def test_cash_depth_boundaries():
    assert [study.CASH_DEPTHS.bucket_of(n) for n in (None, 2500, 2501, 5000, 10000, 20000, 20001)] == [
        "unknown", "under_25", "25_to_50", "25_to_50", "50_to_100", "100_to_200", "over_200",
    ]
