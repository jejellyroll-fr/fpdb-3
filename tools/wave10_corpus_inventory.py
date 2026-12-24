"""Inventory tracked draw/stud fixtures without claiming unverified parses.

Only repository fixture directories are scanned. This tool never opens a
user database or downloads data. The two native annotations are backed by
``tests/test_wave10_native_a5.py`` and ``docs/wave10-decision-ledger.csv``.
"""

import argparse
import csv
import hashlib
import os
import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FIELDS = (
    "path",
    "site",
    "variant",
    "limit",
    "format",
    "provenance",
    "sha256",
    "parsed_hands",
    "dealt_players",
    "draw_events",
    "verified_decisions",
    "verified_opportunities",
    "verified_comparisons",
    "statistics",
    "status",
    "exclusions",
)
NATIVE = {
    "regression-test-files/cash/KingsClub/Draw/A5-3-Draw-Limit-USD-44-88-202010.txt": (
        "KingsClub",
        "text",
        "4d273633337489bb4d243793509499bbcd0ca2918fb679eb33a8bbf2967fd77d",
        6,
        8,
        12,
        20,
    ),
    "regression-test-files/cash/Merge/Draw/A5-3-Draw-Limit-USD-0.50-1-201105.Sample.txt": (
        "Merge",
        "xml",
        "fbb2d1b34c9a67d544544785d001d7fc9133dc48d79bd1b8e4adc2c02ead92be",
        4,
        6,
        8,
        5,
    ),
}


def fixture_paths():
    git = shutil.which("git")
    if not git or not os.path.isabs(git) or not os.path.isfile(git) or not os.access(git, os.X_OK):
        raise RuntimeError("An absolute executable Git installation is required")
    result = subprocess.run(
        ["git", "ls-files", "-z", "--", "regression-test-files", "tests/fixtures/hands"],
        executable=str(Path(git).resolve()),
        cwd=ROOT,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        check=True,
        shell=False,
        timeout=30,
    )
    raw = result.stdout
    paths = raw.decode().split("\0")
    markers = ("/draw/", "/stud/", "/mixed/", "/mix/", "/badugi/", "/mixed games/")
    return sorted(
        path
        for path in paths
        if path
        and any(marker in path.lower() for marker in markers)
        and path.lower().endswith((".txt", ".xml", ".json", ".phh"))
        and not any(marker in path.lower() for marker in ("pokertracker", "pt4"))
    )


def inventory():
    seen = {}
    for path in fixture_paths():
        digest = hashlib.sha256((ROOT / path).read_bytes()).hexdigest()
        row = dict.fromkeys(FIELDS, "")
        parts = Path(path).parts
        site = parts[2] if parts[0] == "regression-test-files" else parts[3]
        row.update(
            path=path,
            site=site,
            variant="unverified",
            limit="unverified",
            format=Path(path).suffix.lstrip("."),
            provenance="repository fixture",
            sha256=digest,
        )
        row["status"] = "INSUFFICIENT_EVIDENCE"
        row["exclusions"] = "Not independently parsed and decision-verified in Wave 10"
        if path in NATIVE:
            site, fmt, expected, players, draws, decisions, comparisons = NATIVE[path]
            if digest != expected:
                raise ValueError(f"Native source changed: {path}")
            row.update(
                site=site,
                variant="a5_3draw",
                limit="fl cash",
                format=fmt,
                parsed_hands=1,
                dealt_players=players,
                draw_events=draws,
                verified_decisions=decisions,
                verified_comparisons=comparisons,
                statistics="seven draw metrics; see decision ledger",
                status="NATIVE_PARTIAL",
                exclusions="Room betting rights unknown; see statistical certification",
            )
        elif digest in seen:
            row.update(status="DUPLICATE", exclusions=f"Byte-identical to {seen[digest]}")
        seen.setdefault(digest, path)
        yield row


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    with args.output.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=FIELDS, lineterminator="\n")
        writer.writeheader()
        writer.writerows(inventory())


if __name__ == "__main__":
    main()
