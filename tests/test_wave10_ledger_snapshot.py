"""Compare all native A-5 decisions with the recorded Wave 10 baseline.

The CSV's actual columns are a regression snapshot, not an independent
adjudication of room rules. The source-fact columns provide separate checks.
"""

import csv

import pytest
from test_wave10_native_a5 import ROOT, SOURCES, _hand, _source_digest

from fpdb_3_legacy.research_draw_advantage import DRAW_METRICS, analyze_draw_advantage_hands


@pytest.mark.parametrize(("parser", "path", "external_id", "digest"), SOURCES)
def test_native_decision_ledger_matches_recorded_snapshot(parser, path, external_id, digest):
    with (ROOT / "docs/wave10-decision-ledger.csv").open(newline="", encoding="utf-8") as stream:
        rows = [row for row in csv.DictReader(stream) if row["site"] == parser.__name__]
    assert _source_digest(path) == digest
    report = analyze_draw_advantage_hands({1: _hand(parser, path)})
    actual = {(row["action_no"], row["metric"]): row for row in report.decision_ledger}
    assert len(actual) == len(rows) * len(DRAW_METRICS)
    assert len({int(row["action_index"]) for row in rows}) == len(rows)

    for row in rows:
        assert row["source_hash"] == digest
        # Merge's source ID contains a hyphen; the parser stores its numeric form.
        assert int(row["external_hand_id"].replace("-", "")) == external_id
        action = int(row["action_index"])
        opponents = {}
        for item in row["opponent_counts"].split("|"):
            if item:
                name, count = item.split(":")
                opponents[name] = None if count == "?" else int(count)
        for metric in DRAW_METRICS:
            result = actual[action, metric]
            location = f"{parser.__name__} action {action} {metric}"
            assert result["site_hand_id"] == external_id, location
            assert (result["player_id"], result["draw_number"], result["action_type"]) == (
                row["player"],
                int(row["round"]),
                row["action"],
            ), location
            assert result["cards_drawn"] == (int(row["draw_count"]) if row["draw_count"] else None), location
            assert {item["opponent_id"]: item["count"] for item in result["opponent_evidence"]} == opponents, location
            assert (result["state"], str(int(result["numerator"])), str(int(result["state"] == "eligible"))) == tuple(
                row[f"{metric}_actual_{field}"] for field in ("state", "numerator", "denominator")
            ), location
