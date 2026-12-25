"""Inventory tracked draw/stud fixtures without claiming unverified parses.

Only repository fixture directories are scanned. This tool never opens a
user database or downloads data. The two native annotations are backed by
``tests/test_wave10_native_a5.py`` and ``docs/wave10-decision-ledger.csv``.
"""

import argparse
import csv
import hashlib
import json
from pathlib import Path, PurePosixPath

if __package__:
    from tools.wave10_git_head import read_head, validate_sha
else:
    from wave10_git_head import read_head, validate_sha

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


def validate_source_sha(value):
    """Validate a caller-supplied revision."""
    return validate_sha(value)


def _valid_manifest_path(path):
    parsed = PurePosixPath(path)
    if not path or "\\" in path or ":" in path or parsed.is_absolute():
        return False
    safe_parts = all(part not in ("", ".", "..") for part in path.split("/"))
    allowed_root = path.startswith(("regression-test-files/", "tests/fixtures/hands/"))
    return safe_parts and allowed_root


def read_manifest(raw):
    """Read Git's NUL-delimited path format and reject ambiguous paths."""
    if not raw or not raw.endswith(b"\0"):
        raise ValueError("manifest must be nonempty and NUL-terminated")
    try:
        paths = raw[:-1].decode("utf-8").split("\0")
    except UnicodeDecodeError as exc:
        raise ValueError("manifest paths must be UTF-8") from exc
    seen = set()
    for path in paths:
        if not _valid_manifest_path(path):
            raise ValueError("invalid or out-of-scope manifest path")
        if path in seen:
            raise ValueError("duplicate manifest path")
        seen.add(path)
    return paths


def fixture_paths(raw):
    paths = read_manifest(raw)
    markers = ("/draw/", "/stud/", "/mixed/", "/mix/", "/badugi/", "/mixed games/")
    return sorted(
        path
        for path in paths
        if any(marker in path.lower() for marker in markers)
        and path.lower().endswith((".txt", ".xml", ".json", ".phh"))
        and not any(marker in path.lower() for marker in ("pokertracker", "pt4"))
    )


def canonical_source_bytes(data):
    """Normalize checkout line endings for portable text fixture fingerprints."""
    return data.replace(b"\r\n", b"\n")


def inventory(raw):
    seen = {}
    paths = fixture_paths(raw)
    if not set(NATIVE).issubset(paths):
        raise ValueError("manifest is missing required native fixtures")
    for path in paths:
        source = ROOT / path
        if not source.is_file() or source.is_symlink() or not source.resolve().is_relative_to(ROOT):
            raise ValueError("fixture must be a regular repository file")
        digest = hashlib.sha256(canonical_source_bytes(source.read_bytes())).hexdigest()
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
            row.update(status="DUPLICATE", exclusions=f"Identical after newline normalization to {seen[digest]}")
        seen.setdefault(digest, path)
        yield row


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, required=True, help="NUL-delimited git ls-files output")
    parser.add_argument("--source-sha", required=True, help="Full Git revision supplied by the caller")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--metadata", type=Path, required=True, help="Output JSON with manifest provenance")
    args = parser.parse_args()
    try:
        source_sha = validate_source_sha(args.source_sha)
        if read_head(ROOT) != source_sha:
            raise ValueError("source SHA differs from checkout HEAD")
        raw = args.manifest.read_bytes()
        paths = read_manifest(raw)
        rows = list(inventory(raw))
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    with args.output.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=FIELDS, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    metadata = {
        "source_sha_verified_against_head": source_sha,
        "manifest_sha256": hashlib.sha256(raw).hexdigest(),
        "manifest_paths": len(paths),
        "inventory_rows": len(rows),
        "provenance": "Revision checked against checkout HEAD; manifest contents and index are not independently verified.",
    }
    args.metadata.write_text(json.dumps(metadata, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
