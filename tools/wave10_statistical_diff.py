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
# Each tuple gives opening unknown, opening excluded, observed folds,
# other fold exclusions, check-raise unknown, check-raise exclusions.
# The opening rights are unknown in the absence of an approved room profile.
ROUND_COUNTS = {
    "KingsClub": ((2, 2, 0, 4, 3, 1), (2, 3, 0, 5, 2, 3), (2, 1, 1, 2, 3, 0)),
    "Merge": ((2, 0, 0, 2, 2, 0), (2, 1, 0, 3, 2, 1), (2, 1, 0, 3, 2, 1)),
}


def expected(site, draw, metric):
    opening_unknown, opening_excluded, folds, fold_excluded, check_unknown, check_excluded = ROUND_COUNTS[site][
        draw - 1
    ]
    if metric == "fold_vs_pat":
        return folds, folds, 0, fold_excluded
    if metric == "check_raise_draw_disadvantage":
        if site == "Merge" and draw == 3:
            return 0, 0, 3, 0
        return 0, 0, check_unknown, check_excluded
    if metric == "raise_pat_vs_draw" and site == "Merge" and draw == 3:
        return 0, 0, 3, 0
    return 0, 0, opening_unknown, opening_excluded


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    fields = ("numerator", "denominator", "unknown", "unsupported")
    rows = []
    for site, hand_parser, source in SOURCES:
        config = Configuration.Config(file=str(ROOT / "HUD_config.xml.example"))
        (hand,) = hand_parser(config=config, in_path=str(ROOT / source), autostart=True).getProcessedHands()
        report = analyze_draw_advantage_hands({1: hand})
        actual = {(rate.draw_number, rate.metric): rate for rate in report.rates}
        for draw in (1, 2, 3):
            for metric in METRICS:
                rate = actual[draw, metric]
                want = expected(site, draw, metric)
                got = tuple(getattr(rate, field) for field in fields)
                row = {
                    "site": site,
                    "variant": "a5_3draw",
                    "draw": draw,
                    "metric": metric,
                    "rule_version": rate.rule_version,
                    "state": rate.state,
                    "rate": "" if rate.rate is None else rate.rate,
                    "result": "PASS" if want == got else "FAIL",
                }
                row.update({"expected_" + field: value for field, value in zip(fields, want)})
                row.update({"actual_" + field: value for field, value in zip(fields, got)})
                rows.append(row)
    with args.output.open("w", newline="", encoding="utf-8") as out:
        writer = csv.DictWriter(out, fieldnames=rows[0].keys(), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    return int(any(row["result"] != "PASS" for row in rows))


if __name__ == "__main__":
    raise SystemExit(main())
