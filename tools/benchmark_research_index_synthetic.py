"""Measure the Research action index on generated, in-memory events only."""

import argparse
import statistics
import time
import tracemalloc

from fpdb_3_legacy.research_action_index import ResearchActionIndex


def synthetic_rows(count):
    """Generate labelled events without reading hand histories or databases."""
    return [
        {
            "actionNo": 2 * i + 1,
            "street": min(3, i * 4 // count),
            "player": ("A", "B", "C")[i % 3],
            "actionType": ("checks", "bets", "calls")[i % 3],
        }
        for i in range(count)
    ]


def decision_keys(rows):
    street_counts = {}
    keys = []
    for row in rows:
        street = row["street"]
        local = street_counts.get(street, 0)
        keys.append((42, row["player"], street, local, row["actionNo"]))
        street_counts[street] = local + 1
    return keys


def linear_prefix_lengths(rows, keys):
    """Independent scan over the labelled source for each decision."""
    results = []
    for _, player, street, local, number in keys:
        hand_count = street_count = 0
        for row in rows:
            if row["actionNo"] == number and row["player"] == player and row["street"] == street:
                if street_count != local:
                    raise AssertionError("Synthetic street index mismatch")
                results.append((hand_count, street_count))
                break
            hand_count += 1
            street_count += row["street"] == street
        else:
            raise AssertionError("Synthetic decision missing")
    return results


def measure(count, runs):
    rows = synthetic_rows(count)
    keys = decision_keys(rows)
    build_ms, lookup_ms, scan_ms = [], [], []
    for _ in range(runs):
        start = time.process_time_ns()
        index = ResearchActionIndex(42, rows)
        built = time.process_time_ns()
        lengths = [(len(index.before_hand(key)), len(index.before_street(key))) for key in keys]
        looked_up = time.process_time_ns()
        expected = linear_prefix_lengths(rows, keys)
        scanned = time.process_time_ns()
        if lengths != expected:
            raise AssertionError("Research index differs from the linear scan")
        build_ms.append((built - start) / 1e6)
        lookup_ms.append((looked_up - built) / 1e6)
        scan_ms.append((scanned - looked_up) / 1e6)
    tracemalloc.start()
    try:
        index = ResearchActionIndex(42, rows)
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    return {
        "actions": count,
        "runs": runs,
        "median_build_cpu_ms": round(statistics.median(build_ms), 3),
        "median_lookup_cpu_ms": round(statistics.median(lookup_ms), 3),
        "median_linear_cpu_ms": round(statistics.median(scan_ms), 3),
        "peak_index_traced_bytes": peak,
        "cutoffs_verified": len(index.events),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--actions", nargs="+", type=int, default=[12, 120, 600])
    parser.add_argument("--runs", type=int, default=3)
    args = parser.parse_args()
    if min(args.actions) < 1 or args.runs < 1:
        parser.error("actions and runs must be positive")
    import json

    print(json.dumps([measure(count, args.runs) for count in args.actions], indent=2))


if __name__ == "__main__":
    main()
