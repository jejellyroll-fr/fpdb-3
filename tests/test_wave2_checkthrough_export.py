"""Synthetic disclosure and uncertainty tests for the PLO4 check-through export."""

import copy
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from fpdb_3_legacy.analytics_query import Query
from fpdb_3_legacy.plo_checkthrough_research import grouped_summary
from fpdb_3_legacy.research_export import (
    ExportConfig,
    _checkthrough_evidence,
    _collect_breakdown,
    _observation,
    build_checkthrough_export,
    build_export,
)
from fpdb_3_legacy.research_export_manifest import checkthrough_manifest, verify_manifest
from fpdb_3_legacy.research_uncertainty import clustered_interval, wilson_interval
from tests import test_wave2_plo_semantics as semantics

synthetic_db = semantics.synthetic_db


def summary(population="U"):
    counts = {"U": ((80, 15, 5), (320, 60, 20)), "H": ((40, 45, 15), (360, 30, 10))}[population]
    groups = []
    for line in ("R1", "R2"):
        for texture, (folds, calls, raises) in enumerate(counts, 1):
            n = folds + calls + raises
            groups.append(
                dict(
                    line=line,
                    texture=texture,
                    seats=6,
                    stake_cents=200,
                    depth="100_to_200",
                    month="2026-01",
                    sizing="pot",
                    currency="USD",
                    decisions=n,
                    hands=n,
                    players=20,
                    sessions=20,
                    folds=folds,
                    calls=calls,
                    raises=raises,
                    censored=0,
                )
            )
    totals = {
        line: dict(decisions=500, hands=500, players=30, sessions=30, folds=400, calls=75, raises=25, censored=0)
        for line in ("R1", "R2")
    }
    stages = dict(zip((f"D{i:02}" for i in range(1, 9)), (1500, 1400, 1300, 1200, 1200, 1200, 700, 700), strict=True))
    lines = {line: dict(D09=500, D10=500, D11=400, D12=75, D13=25, sizing={"pot": 500}) for line in ("R1", "R2")}
    return dict(
        schema="fpdb-plo4-checkthrough-groups/v1",
        window={"from": None, "to": None},
        groups=groups,
        line_totals=totals,
        denominators=stages,
        lines=lines,
    )


@pytest.mark.parametrize("population,folds", [("U", [0.8, 0.8]), ("H", [0.4, 0.9])])
def test_conditional_rates_and_weighted_totals(population, folds):
    source = summary(population)
    result = build_checkthrough_export(source)
    assert result == build_checkthrough_export(copy.deepcopy(source))
    assert verify_manifest(checkthrough_manifest(result), result)
    assert result["suppression"]["withheld"] is False
    r1 = [row for row in result["groups"] if row["line"] == "R1"]
    assert [row["responses"]["fold"]["rate"] for row in r1] == folds
    assert result["line_totals"]["R1"]["responses"]["fold"]["rate"] == 0.8
    assert result["line_totals"]["R1"]["players"] == 30
    assert result["uncertainty"]["icc_source"] == "declared_assumption"
    assert sum(folds) / 2 == pytest.approx(0.8 if population == "U" else 0.65)


def test_complementary_suppression_hides_all_projections_and_totals():
    source = summary()
    row = source["groups"][0]
    row.update(decisions=3, hands=3, players=3, sessions=3, folds=1, calls=1, raises=1)
    source["line_totals"]["R1"].update(
        decisions=403, hands=403, players=22, sessions=22, folds=321, calls=61, raises=21
    )
    result = build_checkthrough_export(source)
    assert result["groups"] == []
    assert result["line_totals"] is None
    assert result["suppression"]["withheld"] is True


def test_rare_outcome_and_unknown_player_clusters_are_withheld():
    for changes in ({"folds": 96, "calls": 3, "raises": 1}, {"players": None}):
        source = summary()
        source["groups"][0].update(changes)
        source["line_totals"]["R1"].update(
            folds=sum(x["folds"] for x in source["groups"] if x["line"] == "R1"),
            calls=sum(x["calls"] for x in source["groups"] if x["line"] == "R1"),
            raises=sum(x["raises"] for x in source["groups"] if x["line"] == "R1"),
            players=None if "players" in changes else 30,
        )
        assert build_checkthrough_export(source)["suppression"]["withheld"] is True


def test_identifiers_are_never_copied_and_free_text_fields_are_refused():
    source = summary()
    source["groups"][0].update(player_name="private-person", hand_id=123, raw_history="private-history")
    source["raw_history"] = "private-history"
    rendered = json.dumps(build_checkthrough_export(source))
    assert "private-person" not in rendered and "private-history" not in rendered
    assert "hand_id" not in rendered
    source["groups"][0]["depth"] = "private-person"
    with pytest.raises(ValueError, match="depth"):
        build_checkthrough_export(source)


def test_duplicate_groups_illegal_sizing_and_bad_reconciliation_are_refused():
    source = summary()
    source["groups"].append(source["groups"][0])
    with pytest.raises(ValueError, match="duplicate"):
        build_checkthrough_export(source)
    source = summary()
    source["groups"][0]["sizing"] = "pot_no_raise_rights"
    with pytest.raises(ValueError, match="raise"):
        build_checkthrough_export(source)
    source = summary()
    source["line_totals"]["R1"]["folds"] = 399
    with pytest.raises(ValueError, match="reconcile"):
        build_checkthrough_export(source)


def test_unknown_sessions_and_empty_lines_remain_unknown():
    source = summary()
    for row in source["groups"]:
        row["sessions"] = None
    for row in source["line_totals"].values():
        row["sessions"] = None
    result = build_checkthrough_export(source)
    assert result["groups"][0]["sessions"] is None
    assert result["line_totals"]["R1"]["sessions"] is None
    empty = dict(
        schema=source["schema"],
        window=source["window"],
        groups=[],
        line_totals={
            line: dict(decisions=0, hands=0, players=0, sessions=0, folds=0, calls=0, raises=0, censored=0)
            for line in ("R1", "R2")
        },
    )
    assert build_checkthrough_export(empty)["line_totals"]["R1"]["responses"]["fold"]["rate"] is None


def test_clustered_wilson_uses_fractional_effective_sample_and_declared_icc():
    plain = wilson_interval(2, 7)
    same = clustered_interval(2, 7, 7, icc=0.05)
    assert same.low == pytest.approx(plain.low)
    assert same.high == pytest.approx(plain.high)
    clustered = clustered_interval(2, 7, 2, icc=0.05)
    assert clustered.low < plain.low and clustered.high > plain.high
    assert "assumed ICC" in clustered.method
    assert clustered_interval(0, 0, 0) is None
    with pytest.raises(ValueError):
        clustered_interval(9, 7, 2)


def test_published_synthetic_example_and_digest_are_reproducible():
    path = Path(__file__).resolve().parents[1] / "docs/examples/plo4-checkthrough-observations-v1.json"
    raw = path.read_bytes()
    assert path.with_suffix(".json.sha256").read_text().split()[0] == hashlib.sha256(raw).hexdigest()
    example = json.loads(raw)
    for population in ("U", "H"):
        expected = build_checkthrough_export(summary(population))
        assert example["populations"][population]["observations"] == expected
        assert verify_manifest(example["populations"][population]["manifest"], expected)


def test_native_history_summary_obeys_export_disclosure_boundary(synthetic_db):
    source = grouped_summary(synthetic_db)
    result = build_checkthrough_export(source)
    # This small native-history corpus cannot establish the minimum sample.
    assert result["suppression"]["withheld"] is True
    assert result["groups"] == [] and result["line_totals"] is None


def test_funnel_preserves_opportunities_and_withholds_small_differences():
    source = summary()
    source["denominators"] = dict(
        zip((f"D{i:02}" for i in range(1, 9)), (1500, 1400, 1300, 1200, 1200, 1200, 700, 700), strict=True)
    )
    source["lines"] = {
        line: dict(D09=500, D10=500, D11=400, D12=75, D13=25, sizing={"pot": 500}) for line in ("R1", "R2")
    }
    result = build_checkthrough_export(source)
    assert result["opportunity_flow"]["lines"]["R1"]["D09"] == 500
    source["denominators"]["D01"] = 1402
    assert build_checkthrough_export(source)["opportunity_flow"] is None


def test_general_export_protects_checkthrough_response_cells(monkeypatch):
    line = "srp_btn_checks_through_bb_checked_btn_bet"
    query = Query(metric="fold_frequency", filters={"action_line": line}, group_by=("position",))
    with pytest.raises(ValueError, match="threshold"):
        build_export(None, query, config=ExportConfig(small_cell_threshold=0))
    evidence = SimpleNamespace(
        sample=SimpleNamespace(decisions=100, hands=100, players=20, sessions=20),
        actor_states_known=0,
        facing_states_known=0,
        responses=[SimpleNamespace(opportunities=100, actions=n) for n in (80, 19, 1)],
    )
    assert _checkthrough_evidence(evidence, 5)
    observation = _observation(
        "fold_frequency", "observed_frequency", 100, 80, config=ExportConfig(), force_suppressed=True
    )
    assert observation["actions"] is None and observation["suppressed"]
    row = SimpleNamespace(group={"position": 1}, opportunities=100, actions=2, unit="bp", frequency_bp=200)
    monkeypatch.setattr("fpdb_3_legacy.research_export.run_query", lambda *args: SimpleNamespace(rows=[row]))
    breakdown, suppressed = _collect_breakdown(None, query, ExportConfig(), checkthrough=True)
    assert breakdown["rows"] == [] and suppressed == 1
