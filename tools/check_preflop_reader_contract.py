"""Check a local FPDB export with an explicitly supplied PreflopAdvisor checkout."""

import argparse
import json
import sys
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reader-root", type=Path, required=True)
    parser.add_argument("--export", type=Path, required=True)
    args = parser.parse_args()
    sys.path.insert(0, str(args.reader_root.resolve()))
    from preflop_advisor.hand_review import NodeMatcher
    from preflop_advisor.observed_opportunities import load_opportunities

    report = load_opportunities(args.export, NodeMatcher([]))
    print(json.dumps({
        "candidate_hands": report.candidate_hands,
        "eligible_hands": report.eligible_hands,
        "eligible_decisions": report.eligible_decisions,
        "exported_decisions": report.exported_decisions,
        "unavailable": report.unavailable,
        "exclusions": dict(report.exclusions),
        "matched": report.matched,
        "priced": report.priced,
        "spots": {spot.spot: spot.exported for spot in report.by_spot},
    }, sort_keys=True))


if __name__ == "__main__":
    main()
