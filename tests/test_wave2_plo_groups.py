"""Local grouping and disclosure-boundary tests for checked-through rivers."""
from fpdb_3_legacy import plo_checkthrough_research as study
from fpdb_3_legacy.research_export import _checkthrough_flow
from tests import test_wave2_plo_semantics as semantics

synthetic_db = semantics.synthetic_db


def test_currency_separates_equal_numeric_stakes(monkeypatch):
    base = study.LocalExposure(1, 8, 2, 3, "R1", 17, 6, 100, "25_to_50", "2026-01", "pot", "folds", "USD")
    monkeypatch.setattr(study, "checkthrough_analysis", lambda *a, **k: (
        {"denominators": {}, "lines": {}}, (base, base._replace(hand=2, currency="EUR")),
    ))
    groups = study.grouped_summary(object())["groups"]
    assert {row["currency"] for row in groups} == {"USD", "EUR"}


def test_flow_withholds_small_check_complement():
    stages = {f"D{i:02}": 700 for i in range(1, 9)}
    r1 = dict(D09=500, D10=500, D11=500, D12=0, D13=0, sizing={"pot": 500, "other_size": 199})
    r2 = dict(D09=0, D10=0, D11=0, D12=0, D13=0, sizing={})
    totals = {"R1": dict(decisions=500, folds=500, calls=0, raises=0, censored=0),
              "R2": dict(decisions=0, folds=0, calls=0, raises=0, censored=0)}
    assert _checkthrough_flow({"denominators": stages, "lines": {"R1": r1, "R2": r2}}, totals, 5) is None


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
        base._replace(hand=2, player=None, session=None, response="calls"),
        base._replace(hand=3, line="R2", response=None),
        base._replace(hand=4, texture=None, month=None, response="raises"),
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
