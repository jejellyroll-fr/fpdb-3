"""Compare Draw Research situation reuse on independently written synthetic hands."""

from __future__ import annotations

import argparse
import hashlib
import json
import platform
import shutil
import statistics
import time
import tracemalloc
from contextlib import ExitStack
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from fpdb_3_legacy import DerivedStats, player_situations
from fpdb_3_legacy import research_draw_advantage as research
from fpdb_3_legacy.Configuration import Config
from fpdb_3_legacy.PokerStarsToFpdb import PokerStars

SYNTHETIC = """PokerStars Hand #1301: 5 Card Draw Limit ($0.50/$1.00 USD) - 2026/01/01 12:00:00 ET
Table 'Synthetic' 2-max Seat #1 is the button
Seat 1: Aster ($10.00 in chips)
Seat 2: Beryl ($10.00 in chips)
Aster: posts small blind $0.50
Beryl: posts big blind $1.00
*** DEALING HANDS ***
Dealt to Aster [As Kc Qh Jd 2c]
Aster: calls $0.50
Beryl: checks
*** DRAW ***
Aster: stands pat
Beryl: discards 3 cards
Beryl: checks
Aster: bets $1.00
Beryl: folds
Uncalled bet ($1.00) returned to Aster
Aster collected $2.00 from pot
*** SUMMARY ***
Total pot $2.00 | Rake $0.00
Seat 1: Aster collected ($2.00)
Seat 2: Beryl folded
"""


def digest(report):
    return hashlib.sha256(json.dumps(report.as_dict(), sort_keys=True, default=str).encode()).hexdigest()


def measure(analyze, runs, memory, previous):
    calls = []
    ordered = player_situations._ordered_rows
    original_inputs = research.transition_inputs

    def previous_inputs(hand, players, actions, *, situations=None):
        del situations
        return original_inputs(hand, players, actions)

    def count(rows):
        calls.append(1)
        return ordered(rows)

    with ExitStack() as stack:
        if previous:
            stack.enter_context(patch.object(research, "transition_inputs", previous_inputs))
        with patch.object(player_situations, "_ordered_rows", count), patch.object(DerivedStats, "_ordered_rows", count):
            report = analyze()
        reference = digest(report)
        decisions = len(report.decision_ledger)
        if not decisions:
            raise RuntimeError("Synthetic workload produced no decisions")
        cpu = []
        for _ in range(runs):
            start = time.process_time_ns()
            report = analyze()
            cpu.append((time.process_time_ns() - start) / 1e6)
            if digest(report) != reference:
                raise RuntimeError("Report changed between runs")
        peak = None
        if memory:
            tracemalloc.start()
            try:
                report = analyze()
                _, peak = tracemalloc.get_traced_memory()
            finally:
                tracemalloc.stop()
            if digest(report) != reference:
                raise RuntimeError("Traced report changed")
    return {"report_sha256": reference, "decisions": decisions,
            "normalizations": len(calls), "median_cpu_ms": round(statistics.median(cpu), 3),
            "peak_traced_bytes": peak}


def compare(hands, runs=3, memory=False):
    """Compare complete reports and preparation counts without database access."""
    rules = research.DrawRuleProfile("synthetic-v1", {0: Decimal("1"), 1: Decimal("1")}, 4)

    def analyze():
        return research.analyze_draw_advantage_hands(hands, rule_profile_for_hand=lambda _: rules)

    current = measure(analyze, runs, memory, False)
    previous = measure(analyze, runs, memory, True)
    if current["report_sha256"] != previous["report_sha256"]:
        raise RuntimeError("Situation reuse changed the report")
    return {"hands": len(hands), "current": current, "previous": previous}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--hands", type=int, nargs="+", default=[1, 40, 128])
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--memory", action="store_true")
    args = parser.parse_args()
    if min(args.hands) < 1 or args.runs < 1:
        parser.error("hands and runs must be positive")
    root = Path(__file__).resolve().parents[1]
    with TemporaryDirectory(prefix="fpdb-synthetic-") as directory:
        config_path = Path(directory) / "HUD_config.xml"
        shutil.copyfile(root / "HUD_config.xml.example", config_path)
        config = Config(file=str(config_path))
        hands = {}
        for index in range(max(args.hands)):
            source = SYNTHETIC.replace("#1301", f"#{1301 + index}", 1)
            hands[index + 1] = PokerStars(config, in_path="synthetic.txt", autostart=False).processHand(source)
        results = [compare(dict(list(hands.items())[:count]), args.runs, args.memory) for count in args.hands]
    print(json.dumps({"python": platform.python_version(), "machine": platform.machine(), "results": results}, indent=2))


if __name__ == "__main__":
    main()
