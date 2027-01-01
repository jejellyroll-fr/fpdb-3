"""Measure decision-context CPU and peak allocations on synthetic histories."""

import argparse
import json
import statistics
import time
import tracemalloc
from pathlib import Path
from types import SimpleNamespace

from fpdb_3_legacy.Configuration import Config
from fpdb_3_legacy.player_situations import decision_contexts
from fpdb_3_legacy.PokerStarsToFpdb import PokerStars

FIXTURES = ("holdem/cash_nl_6max.txt", "draw/5card_draw.txt", "draw/triple_draw.txt", "stud/7stud.txt")


def measure(hand, players, actions, iterations):
    reference = decision_contexts(hand, players, actions)
    timings = []
    for _ in range(iterations):
        start = time.process_time_ns()
        contexts = decision_contexts(hand, players, actions)
        timings.append((time.process_time_ns() - start) / 1e6)
        if contexts != reference:
            raise RuntimeError("Decision contexts changed between iterations")
    tracemalloc.start()
    try:
        decision_contexts(hand, players, actions)
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    return {"actions": len(actions), "decisions": len(reference),
            "median_cpu_ms": statistics.median(timings), "peak_bytes": peak}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--iterations", type=int, default=30)
    parser.add_argument("--stress-actions", type=int, nargs="+", default=[],
                        help="Also measure synthetic repeated checks at these action counts")
    args = parser.parse_args()
    if args.iterations < 1 or any(n < 1 for n in args.stress_actions):
        parser.error("iterations and stress action counts must be positive")
    root = Path(__file__).resolve().parents[1]
    config = Config(file=str(root / "HUD_config.xml.example"))
    results = []
    for fixture in FIXTURES:
        path = root / "tests/fixtures/hands/pokerstars" / fixture
        hand, = PokerStars(config=config, in_path=str(path), autostart=True).getProcessedHands()
        hand.stats.getStats(hand)
        players, actions = hand.stats.getHandsPlayers(), hand.stats.getHandsActions()
        results.append({"fixture": fixture, **measure(hand, players, actions, args.iterations)})
    for count in args.stress_actions:
        hand = SimpleNamespace(handid=1611, sitename="synthetic", gametype={"category": "holdem", "limitType": "nl"},
                               maxseats=3, hero="A", board={}, actionStreets=["BLINDSANTES", "PREFLOP", "FLOP"])
        players = {name: {"position": index} for index, name in enumerate("ABC")}
        actions = [{"actionNo": i + 1, "street": 0, "player": "ABC"[i % 3], "actionType": "checks"}
                   for i in range(count)]
        results.append({"fixture": "synthetic repeated checks (stress only)",
                        **measure(hand, players, actions, args.iterations)})
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
