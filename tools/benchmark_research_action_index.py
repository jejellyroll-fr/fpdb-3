"""Measure retained street prefixes on synthetic histories without database access."""

import argparse
import json
import statistics
import time
import tracemalloc
from bisect import bisect_left
from collections import defaultdict

from fpdb_3_legacy.draw_response_advantage import DrawBettingAction
from fpdb_3_legacy.research_action_index import PrefixView, ResearchActionIndex


def legacy(rows):
    streets = defaultdict(list)
    for row in sorted(rows, key=lambda row: row["actionNo"]):
        streets[row["street"]].append(DrawBettingAction(row["actionNo"], row["player"], row["actionType"]))
    indexed = {street: (tuple(a.action_no for a in actions), tuple(actions)) for street, actions in streets.items()}
    return [indexed[r["street"]][1][:bisect_left(indexed[r["street"]][0], r["actionNo"])] for r in rows]


def indexed(rows):
    index = ResearchActionIndex(1, rows)
    actions = {
        street: tuple(DrawBettingAction(e.action_no, e.player, e.source["actionType"]) for e in events)
        for street, events in index.streets.items()
    }
    return [
        PrefixView(actions[event.street], range(index.cutoff(
            (1, event.player, event.street, event.street_index, event.action_no)
        ).street_end))
        for event in index.events
    ]


def measure(function, rows, runs):
    durations = []
    for _ in range(runs):
        start = time.process_time()
        prefixes = function(rows)
        durations.append(time.process_time() - start)
        del prefixes
    tracemalloc.start()
    try:
        prefixes = function(rows)
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    return {"median_cpu_seconds": round(statistics.median(durations), 6),
            "peak_bytes": peak, "prefix_items": sum(map(len, prefixes))}


def history(size, streets):
    """Generate ordered events with non-contiguous source numbers and street resets."""
    return [
        {"actionNo": i * 2 + 1, "street": min(streets - 1, i * streets // size),
         "player": ("A", "B", "C")[i % 3],
         "actionType": ("checks", "bets", "calls", "discards", "stands pat")[i % 5]}
        for i in range(size)
    ]


def verify(rows):
    """Compare actual prefixes at street boundaries and representative cutoffs."""
    expected, actual = legacy(rows), indexed(rows)
    if len(expected) != len(actual):
        raise RuntimeError("Indexed and legacy decision counts differ")
    positions = {0, len(rows) - 1, len(rows) // 2}
    positions.update(i for i in range(1, len(rows)) if rows[i]["street"] != rows[i - 1]["street"])
    if len(rows) <= 100:
        positions.update(range(len(rows)))
    if any(tuple(expected[i]) != tuple(actual[i]) for i in positions):
        raise RuntimeError("Indexed and legacy prefixes differ")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sizes", nargs="+", type=int, default=[30, 1500, 5000])
    parser.add_argument("--streets", type=int, default=4)
    parser.add_argument("--runs", type=int, default=5)
    args = parser.parse_args()
    if args.streets < 1 or args.runs < 1:
        parser.error("streets and runs must be positive")
    results = {}
    for size in args.sizes:
        if size < 1:
            parser.error("sizes must be positive")
        rows = history(size, args.streets)
        verify(rows)
        results[size] = {"legacy": measure(legacy, rows, args.runs), "indexed": measure(indexed, rows, args.runs)}
        if results[size]["legacy"]["prefix_items"] != results[size]["indexed"]["prefix_items"]:
            raise RuntimeError("Indexed and legacy prefix counts differ")
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
