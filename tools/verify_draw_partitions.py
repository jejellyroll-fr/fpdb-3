"""Verify the published Draw partition samples without rebuilding their databases."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import statistics
from collections import Counter, defaultdict
from pathlib import Path

from tools.draw_benchmark_population import expected_identity

METRICS = ("setup_ms", "summary_ms", "first_page_ms", "enumeration_ms", "cpu_ms")
TIMING_METRICS = ("summary_ms", "first_page_ms", "enumeration_ms", "cpu_ms")
REPETITION_FIELDS = {"runs", "warmups", "partition_time_sums_ms", "partition_sum_medians_ms",
                     "partition_sum_p95_ms", "p95_label"}
DIMENSIONS = ("variant", "rounds", "seats", "action_length")


def _require(condition, message):
    if not condition:
        raise ValueError(message)


def verify(raw_path: Path, summary_path: Path) -> dict:
    """Check identities, reference digests, distributions and reported statistics."""
    published = json.loads(summary_path.read_text(encoding="utf-8"))
    summary = published["summary"]
    size = summary["partition_size"]
    _require(isinstance(size, int) and not isinstance(size, bool) and size > 0, "invalid partition size")
    repetitions = _repetition_count(summary)
    sums = None
    raw_hash = hashlib.sha256()
    chain = hashlib.sha256()
    distributions = defaultdict(Counter)
    samples = defaultdict(list)
    total = partitions = max_rss = max_spool = 0
    final = None
    fixture_hashes = None
    with raw_path.open("rb") as stream:
        for line in stream:
            raw_hash.update(line)
            row = json.loads(line)
            _require(final is None, "rows after summary")
            if row["type"] == "summary":
                final = row
                continue
            _require(row["type"] == "partition", "unexpected row type")
            count = row["count"]
            _require(
                row["start"] == total and count == min(size, summary["hands"] - total) and count > 0,
                "noncontiguous partition",
            )
            _, expected = expected_identity(total, count)
            _require(row["identity_sha256"] == expected, "partition identity mismatch")
            chain.update(bytes.fromhex(expected))
            fixture_hashes = _check_manifest(
                row["manifest"], total, count, summary["seed"], fixture_hashes, distributions
            )
            bounded = row["bounded"]
            sums = _record_timing(sums, repetitions, row, bounded)
            digest = bounded["digest"]
            _require(
                isinstance(digest, str) and re.fullmatch(r"[0-9a-f]{64}", digest) and row["reference_digest"] == digest,
                "reference digest mismatch",
            )
            instrumentation = bounded["instrumentation"]
            max_rss = max(max_rss, instrumentation["peak_rss_bytes"])
            max_spool = max(max_spool, instrumentation["spool_bytes"])
            if count == size:
                for metric in METRICS:
                    samples[metric].append(row[metric] if metric == "setup_ms" else bounded[metric])
            total += count
            partitions += 1
    _require(final == summary and final is not None, "summary mismatch")
    _require(summary["reference_checked"] is True, "reference was not checked")
    _require(total == summary["hands"] and partitions == published["partitions"], "population count mismatch")
    _require(chain.hexdigest() == summary["identity_chain_sha256"], "identity chain mismatch")
    _require(raw_hash.hexdigest() == published["raw_sha256"], "raw checksum mismatch")
    _require(dict(distributions) == published["distribution"], "distribution summary mismatch")
    _require(
        max_rss == published["max_process_rss_bytes"] and max_spool == published["max_spool_bytes"],
        "resource summary mismatch",
    )
    _check_statistics(samples, published, size)
    if repetitions is not None:
        _require(sums is not None, "no timing samples")
        _check_repeated_summary(summary, sums)
    return {"hands": total, "partitions": partitions, "raw_sha256": raw_hash.hexdigest()}


def _time(value):
    try:
        valid = isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and value >= 0
    except OverflowError:
        valid = False
    _require(valid, "invalid timing value")
    return value


def _same_time(actual, expected):
    # JSON stores milliseconds as floating point. Allow one nanosecond absolute
    # error and a 1e-12 relative error for accumulated floating-point rounding.
    return math.isclose(_time(actual), _time(expected), rel_tol=1e-12, abs_tol=1e-6)


def _repetition_count(summary):
    present = REPETITION_FIELDS.intersection(summary)
    if not present:
        return None
    _require(present == REPETITION_FIELDS, "incomplete repetition summary")
    runs, warmups = summary["runs"], summary["warmups"]
    _require(
        isinstance(runs, int) and not isinstance(runs, bool) and runs > 0
        and isinstance(warmups, int) and not isinstance(warmups, bool) and warmups >= 0,
        "invalid repetition count",
    )
    _require(summary["p95_label"] == ("nearest rank" if runs >= 20 else "exploratory until at least 20 samples"),
             "invalid p95 label")
    return runs


def _add_timing_samples(sums, samples, bounded):
    _require(isinstance(samples, list) and len(samples) == len(sums), "timing sample count mismatch")
    for index, sample in enumerate(samples):
        _require(isinstance(sample, dict) and set(sample) == set(TIMING_METRICS), "invalid timing sample fields")
        for metric in TIMING_METRICS:
            value = _time(sample[metric])
            if index == 0:
                _require(metric in bounded and _same_time(value, bounded[metric]), "first timing sample mismatch")
            sums[index][metric] = _time(sums[index][metric] + value)


def _record_timing(sums, repetitions, row, bounded):
    if repetitions is None:
        _require("timing_samples" not in row, "unexpected timing samples")
        return sums
    samples = row.get("timing_samples")
    _require(isinstance(samples, list) and len(samples) == repetitions, "timing sample count mismatch")
    if sums is None:
        sums = [{metric: 0.0 for metric in TIMING_METRICS} for _ in range(repetitions)]
    _add_timing_samples(sums, samples, bounded)
    return sums


def _check_repeated_summary(summary, sums):
    reported = summary["partition_time_sums_ms"]
    _require(isinstance(reported, list) and len(reported) == len(sums), "timing sum count mismatch")
    for actual, expected in zip(reported, sums, strict=True):
        _require(isinstance(actual, dict) and set(actual) == set(TIMING_METRICS), "invalid timing sum fields")
        for metric in TIMING_METRICS:
            _require(_same_time(actual[metric], expected[metric]), "partition timing sum mismatch")
    for field in ("partition_sum_medians_ms", "partition_sum_p95_ms"):
        values = summary[field]
        _require(isinstance(values, dict) and set(values) == set(TIMING_METRICS), "invalid timing summary fields")
        for metric in TIMING_METRICS:
            ordered = sorted(row[metric] for row in sums)
            expected = statistics.median(ordered) if field == "partition_sum_medians_ms" else ordered[
                (95 * len(ordered) + 99) // 100 - 1
            ]
            _require(_same_time(values[metric], expected), "repeated timing summary mismatch")


def _check_manifest(manifest, total, count, seed, fixture_hashes, distributions):
    _require(
        manifest["hands"] == count and manifest.get("start", 0) == total and manifest["seed"] == seed,
        "partition manifest mismatch",
    )
    hashes = manifest["fixture_sha256"]
    _require(
        bool(hashes) and all(re.fullmatch(r"[0-9a-f]{64}", value) for value in hashes.values()),
        "invalid fixture hashes",
    )
    if fixture_hashes is None:
        fixture_hashes = hashes
    _require(hashes == fixture_hashes, "fixture provenance mismatch")
    for dimension in DIMENSIONS:
        values = manifest["distribution"][dimension]
        _require(
            all(isinstance(n, int) and n >= 0 for n in values.values()) and sum(values.values()) == count,
            "invalid distribution",
        )
        distributions[dimension].update(values)
    return fixture_hashes


def _check_statistics(samples, published, size):
    for metric in METRICS:
        values = sorted(samples[metric])
        _require(bool(values), "no full partitions")
        expected = {
            "n": len(values),
            "median": statistics.median(values),
            "p95": values[math.ceil(0.95 * len(values)) - 1],
        }
        _require(published[f"metrics_{size}_hand_partitions"][metric] == expected, f"{metric} summary mismatch")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("raw", type=Path)
    parser.add_argument("summary", type=Path)
    args = parser.parse_args()
    print(json.dumps(verify(args.raw, args.summary), sort_keys=True))


if __name__ == "__main__":
    main()
