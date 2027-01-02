"""Resume a verified Draw partition benchmark from a partial JSONL file."""

import argparse
import hashlib
import json
import platform
import shutil
import sqlite3
import sys
import time
from pathlib import Path
from tempfile import gettempdir

sys.path.insert(0, str(Path.cwd()))
from tools.benchmark_draw_partitions import (  # noqa: E402  # pylint: disable=wrong-import-position
    checkout_revision,
    ensure_capacity,
    run_worker,
)
from tools.draw_benchmark_population import expected_identity  # noqa: E402  # pylint: disable=wrong-import-position


class PartitionChain:
    """Validate consecutive identities and reference digests before accepting rows."""

    def __init__(self, hands, size, seed):
        self.hands = hands
        self.size = size
        self.seed = seed
        self.total = 0
        self.digest = hashlib.sha256()

    def accept(self, row):
        length = min(self.size, self.hands - self.total)
        if length <= 0:
            raise ValueError("too many partitions")
        count, digest = expected_identity(self.total, length)
        reference = row["reference_digest"]
        if not (
            row["type"] == "partition"
            and row["start"] == self.total
            and row["count"] == count
            and row["identity_sha256"] == digest
            and row["manifest"].get("start", 0) == self.total
            and row["manifest"]["hands"] == count
            and row["manifest"]["seed"] == self.seed
            and isinstance(reference, str)
            and reference == row["bounded"]["digest"]
        ):
            raise ValueError("invalid partition")
        self.digest.update(bytes.fromhex(digest))
        self.total += count


def wait_for_capacity(count, reserve_mib, wait_seconds):
    deadline = time.monotonic() + wait_seconds
    while True:
        try:
            ensure_capacity(count, reserve_mib, shutil.disk_usage(gettempdir()).free)
            return
        except RuntimeError:
            if time.monotonic() >= deadline:
                raise
            time.sleep(min(30, max(0, deadline - time.monotonic())))


def resume(args, revision):
    chain = PartitionChain(args.hands, args.partition_size, args.seed)
    rows = [json.loads(line) for line in args.partial.read_text().splitlines()]
    for row in rows:
        chain.accept(row)
    with args.output.open("x") as out:

        def emit(row):
            out.write(json.dumps(row, sort_keys=True) + "\n")
            out.flush()

        for row in rows:
            emit(row)
        while chain.total < args.hands:
            length = min(args.partition_size, args.hands - chain.total)
            wait_for_capacity(length, args.reserve_mib, args.wait_seconds)
            row = {"type": "partition", **run_worker(chain.total, length, args.seed, True, False)}
            chain.accept(row)
            emit(row)
        if checkout_revision() != revision:
            raise RuntimeError("checkout changed during profiling")
        emit(
            {
                "type": "summary",
                "hands": chain.total,
                "partition_size": args.partition_size,
                "identity_chain_sha256": chain.digest.hexdigest(),
                "seed": args.seed,
                "reference_checked": True,
                "revision": revision,
                "python": platform.python_version(),
                "sqlite": sqlite3.sqlite_version,
                "platform": platform.platform(),
                "machine": platform.machine(),
                "reserve_mib": args.reserve_mib,
                "scope": "independent partitions; not a full-population latency or memory measurement",
            }
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--partial", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--source-revision", required=True)
    parser.add_argument("--hands", type=int, default=100000)
    parser.add_argument("--partition-size", type=int, default=1000)
    parser.add_argument("--seed", type=int, default=920)
    parser.add_argument("--reserve-mib", type=int, default=1024)
    parser.add_argument("--wait-seconds", type=int, default=900)
    args = parser.parse_args()
    revision = checkout_revision()
    if revision != {"dirty": False, "sha": args.source_revision}:
        parser.error("resume requires the original clean source revision")
    if min(args.hands, args.partition_size) < 1 or min(args.reserve_mib, args.wait_seconds) < 0:
        parser.error("invalid size or reserve")
    if args.partial.resolve() == args.output.resolve():
        parser.error("input and output must differ")
    resume(args, revision)


if __name__ == "__main__":
    main()
