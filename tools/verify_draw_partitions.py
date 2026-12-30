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
DIMENSIONS = ("variant", "rounds", "seats", "action_length")


def _require(condition, message):
    if not condition:
        raise ValueError(message)


def verify(raw_path: Path, summary_path: Path) -> dict:
    """Check identities, reference digests, distributions and reported statistics."""
    published = json.loads(summary_path.read_text(encoding="utf-8"))
    summary = published["summary"]
    size = summary["partition_size"]
    _require(isinstance(size, int) and size > 0, "invalid partition size")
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
    return {"hands": total, "partitions": partitions, "raw_sha256": raw_hash.hexdigest()}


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
