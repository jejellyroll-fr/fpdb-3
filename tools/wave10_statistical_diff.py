"""Compare native Research totals with manually counted Wave 10 expectations.

Run from the repository root with the isolated environment. The expected
counts below were counted from the two pinned source sequences. Production
is used only to obtain the actual result.
"""

import argparse
import csv
from pathlib import Path

from fpdb_3_legacy import Configuration
from fpdb_3_legacy.KingsClubToFpdb import KingsClub
from fpdb_3_legacy.MergeToFpdb import Merge
from fpdb_3_legacy.research_draw_advantage import analyze_draw_advantage_hands

ROOT = Path(__file__).resolve().parents[1]
METRICS = (
    "bet_draw_advantage",
    "bet_draw_disadvantage",
    "bet_equal_draw",
    "bet_pat_vs_draw",
    "fold_vs_pat",
    "raise_pat_vs_draw",
    "check_raise_draw_disadvantage",
)
SOURCES = (
    ("KingsClub", KingsClub, "regression-test-files/cash/KingsClub/Draw/A5-3-Draw-Limit-USD-44-88-202010.txt"),
    ("Merge", Merge, "regression-test-files/cash/Merge/Draw/A5-3-Draw-Limit-USD-0.50-1-201105.Sample.txt"),
)
LEDGER = ROOT / "docs/wave10-decision-ledger.csv"


def expected(site, draw, metric):
    """Sum independently annotated decision contributions, never production output."""
    with LEDGER.open(newline="", encoding="utf-8") as source:
        rows = [row for row in csv.DictReader(source) if row["site"] == site and int(row["round"]) == draw]
    if not rows:
        raise ValueError(f"No native ledger rows for {site} round {draw}")
    numerator = denominator = unknown = unsupported = 0
    for row in rows:
        state = row[metric + "_state"]
        n, d = int(row[metric + "_numerator"]), int(row[metric + "_denominator"])
        if state not in {"eligible", "unknown", "unsupported"} or not 0 <= n <= d <= 1:
            raise ValueError("Invalid native metric annotation")
        if (state == "eligible") != (d == 1):
            raise ValueError("Inconsistent native metric eligibility")
        numerator += n
        denominator += d
        unknown += state == "unknown"
        unsupported += state == "unsupported"
    return numerator, denominator, unknown, unsupported


def expected_metadata(counts):
    numerator, denominator, unknown, unsupported = counts
    state = "ok" if denominator else "unknown" if unknown else "unsupported" if unsupported else "no_data"
    return state, numerator / denominator if denominator else None, "UNKNOWN"


def rate_matches(rate, counts):
    actual = tuple(getattr(rate, field) for field in ("numerator", "denominator", "unknown", "unsupported"))
    return actual == counts and (rate.state, rate.rate, rate.rule_version) == expected_metadata(counts)


def native_site_hand_id(site, external_id):
    """Require the exact source spelling for each pinned native fixture."""
    pinned = {"KingsClub": "37581342", "Merge": "33997611-33"}
    if site not in pinned or external_id != pinned[site]:
        raise ValueError(f"Invalid native decision metadata ID for {site}")
    return int(pinned[site].replace("-", ""))


def reconcile_decisions(site, report):
    """Match every actual decision and metric to the independent annotations."""
    with LEDGER.open(newline="", encoding="utf-8") as source:
        rows = [row for row in csv.DictReader(source) if row["site"] == site]
    actual = {(row["action_no"], row["metric"]): row for row in report.decision_ledger}
    expected_keys = {(int(row["action_index"]), metric) for row in rows for metric in METRICS}
    if set(actual) != expected_keys or len(actual) != len(report.decision_ledger):
        missing = sorted(expected_keys - set(actual))
        extra = sorted(set(actual) - expected_keys)
        raise ValueError(f"Native decision identities differ for {site}: missing={missing[:1]}, extra={extra[:1]}, "
                         f"rows={len(report.decision_ledger)}, unique={len(actual)}")
    for row in rows:
        action_index = int(row["action_index"])
        for metric in METRICS:
            result = actual[action_index, metric]
            observed = (
                result["site_name"],
                result["site_hand_id"],
                result["variant"],
                result["player_id"],
                result["draw_number"],
                result["action_type"],
                result["cards_drawn"],
                result["facing_player"],
            )
            annotated = (
                row["site"],
                native_site_hand_id(site, row["external_hand_id"]),
                row["variant"],
                row["player"],
                int(row["round"]),
                row["action"],
                int(row["draw_count"]) if row["draw_count"] else None,
                row["facing_player"] or None,
            )
            if observed != annotated:
                raise ValueError(f"Native decision metadata mismatch for {site} action {action_index}")
            state = result["state"]
            numerator = result["numerator"]
            if state != "eligible":
                # The legacy ledger uses False as a sentinel outside the
                # eligible population. The export preserves the missing value.
                if numerator is not False and numerator is not None:
                    raise ValueError(f"Invalid noneligible numerator for {site} action {action_index} {metric}")
                numerator = None
            row[metric + "_actual_state"] = state
            row[metric + "_actual_numerator"] = int(numerator) if numerator is not None else None
            row[metric + "_actual_denominator"] = int(state == "eligible")
            # The legacy CSV stores zero for non-eligible rows. Compare its
            # explicit state first and preserve missing numerators in the report.
            expected_state = row[metric + "_state"]
            csv_numerator = int(row[metric + "_numerator"])
            expected_numerator = csv_numerator if expected_state == "eligible" else None
            if expected_state != "eligible" and csv_numerator != 0:
                raise ValueError(f"Invalid native annotation for {site} action {row['action_index']} {metric}")
            if (
                row[metric + "_actual_state"],
                row[metric + "_actual_numerator"],
                row[metric + "_actual_denominator"],
            ) != (expected_state, expected_numerator, int(row[metric + "_denominator"])):
                raise ValueError(
                    f"Native decision mismatch for {site} action {row['action_index']} {metric}: "
                    f"expected={(expected_state, expected_numerator, row[metric + '_denominator'])}, "
                    f"actual={(state, numerator, int(state == 'eligible'))}, reason={result['reason']}"
                )
    return rows


def decision_diff(site, report):
    """Expand the independently annotated ledger to one row per decision and metric."""
    annotations = reconcile_decisions(site, report)
    actual = {(row["action_no"], row["metric"]): row for row in report.decision_ledger}
    result = []
    for annotation in annotations:
        action = int(annotation["action_index"])
        for metric in METRICS:
            row = actual[action, metric]
            state = annotation[metric + "_state"]
            numerator = int(annotation[metric + "_numerator"])
            result.append({
                "fixture_id": annotation["fixture_id"],
                "source_hash": annotation["source_hash"],
                "external_hand_id": annotation["external_hand_id"],
                "normalized_site_hand_id": native_site_hand_id(site, annotation["external_hand_id"]),
                "report_database_hand_id": row["database_hand_id"],
                "site": site,
                "action_index": action,
                "player": annotation["player"],
                "round": annotation["round"],
                "metric": metric,
                "expected_state": state,
                "expected_numerator": numerator if state == "eligible" else "",
                "expected_denominator": annotation[metric + "_denominator"],
                "actual_state": row["state"],
                "actual_numerator": int(row["numerator"]) if row["state"] == "eligible" else "",
                "actual_denominator": int(row["state"] == "eligible"),
                "actual_reason": row["reason"] or "",
                "result": "PASS",
            })
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--ledger-output", type=Path)
    parser.add_argument("--decision-diff-output", type=Path)
    args = parser.parse_args()
    fields = ("numerator", "denominator", "unknown", "unsupported")
    rows = []
    decisions = []
    diffs = []
    for site, hand_parser, source in SOURCES:
        config = Configuration.Config(file=str(ROOT / "HUD_config.xml.example"))
        (hand,) = hand_parser(config=config, in_path=str(ROOT / source), autostart=True).getProcessedHands()
        report = analyze_draw_advantage_hands({1: hand})
        decisions.extend(reconcile_decisions(site, report))
        if args.decision_diff_output:
            diffs.extend(decision_diff(site, report))
        actual = {(rate.draw_number, rate.metric): rate for rate in report.rates}
        for draw in (1, 2, 3):
            for metric in METRICS:
                rate = actual[draw, metric]
                want = expected(site, draw, metric)
                got = tuple(getattr(rate, field) for field in fields)
                want_state, want_rate, want_version = expected_metadata(want)
                row = {
                    "site": site,
                    "variant": "a5_3draw",
                    "draw": draw,
                    "metric": metric,
                    "expected_rule_version": want_version,
                    "rule_version": rate.rule_version,
                    "expected_state": want_state,
                    "expected_rate": "" if want_rate is None else want_rate,
                    "state": rate.state,
                    "rate": "" if rate.rate is None else rate.rate,
                    "result": "PASS" if rate_matches(rate, want) else "FAIL",
                }
                row.update({"expected_" + field: value for field, value in zip(fields, want)})
                row.update({"actual_" + field: value for field, value in zip(fields, got)})
                rows.append(row)
    with args.output.open("w", newline="", encoding="utf-8") as out:
        writer = csv.DictWriter(out, fieldnames=rows[0].keys(), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    if args.ledger_output:
        with args.ledger_output.open("w", newline="", encoding="utf-8") as out:
            writer = csv.DictWriter(out, fieldnames=decisions[0].keys(), lineterminator="\n")
            writer.writeheader()
            writer.writerows(decisions)
    if args.decision_diff_output:
        with args.decision_diff_output.open("w", newline="", encoding="utf-8") as out:
            writer = csv.DictWriter(out, fieldnames=diffs[0].keys(), lineterminator="\n")
            writer.writeheader()
            writer.writerows(diffs)
    return int(any(row["result"] != "PASS" for row in rows))


if __name__ == "__main__":
    raise SystemExit(main())
