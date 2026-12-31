"""Measure decision-context CPU and peak allocations on synthetic histories."""

import argparse
import json
import statistics
import time
import tracemalloc
from pathlib import Path

from fpdb_3_legacy.Configuration import Config
from fpdb_3_legacy.player_situations import decision_contexts
from fpdb_3_legacy.PokerStarsToFpdb import PokerStars

FIXTURES = ("holdem/cash_nl_6max.txt", "draw/5card_draw.txt", "draw/triple_draw.txt", "stud/7stud.txt")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--iterations", type=int, default=30)
    args = parser.parse_args()
    if args.iterations < 1:
        parser.error("iterations must be positive")
    root = Path(__file__).resolve().parents[1]
    config = Config(file=str(root / "HUD_config.xml.example"))
    results = []
    for fixture in FIXTURES:
        path = root / "tests/fixtures/hands/pokerstars" / fixture
        hand, = PokerStars(config=config, in_path=str(path), autostart=True).getProcessedHands()
        hand.stats.getStats(hand)
        players, actions = hand.stats.getHandsPlayers(), hand.stats.getHandsActions()
        reference = decision_contexts(hand, players, actions)
        timings = []
        for _ in range(args.iterations):
            start = time.process_time_ns()
            contexts = decision_contexts(hand, players, actions)
            timings.append((time.process_time_ns() - start) / 1e6)
            if contexts != reference:
                raise RuntimeError("Decision contexts changed between iterations")
        tracemalloc.start()
        decision_contexts(hand, players, actions)
        _, peak = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        results.append({"fixture": fixture, "actions": len(actions), "decisions": len(reference),
                        "median_cpu_ms": statistics.median(timings), "peak_bytes": peak})
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
