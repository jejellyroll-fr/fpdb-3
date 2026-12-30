"""Measure retained street prefixes on synthetic histories without database access."""

import argparse
import json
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
        PrefixView(actions[row["street"]], range(index.cutoff(key).street_end))
        for row in rows
        for key in [(1, row["player"], row["street"], row["actionNo"] - 1, row["actionNo"])]
    ]


def measure(function, rows):
    tracemalloc.start()
    start = time.process_time()
    prefixes = function(rows)
    elapsed = time.process_time() - start
    _, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    return {"cpu_seconds": round(elapsed, 6), "peak_bytes": peak, "prefix_items": sum(map(len, prefixes))}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sizes", nargs="+", type=int, default=[30, 1500])
    args = parser.parse_args()
    results = {}
    for size in args.sizes:
        if size < 1:
            parser.error("sizes must be positive")
        rows = [{"actionNo": i, "street": 1, "player": "A", "actionType": "checks"} for i in range(1, size + 1)]
        results[size] = {"legacy": measure(legacy, rows), "indexed": measure(indexed, rows)}
        if results[size]["legacy"]["prefix_items"] != results[size]["indexed"]["prefix_items"]:
            raise RuntimeError("Indexed and legacy prefix counts differ")
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
