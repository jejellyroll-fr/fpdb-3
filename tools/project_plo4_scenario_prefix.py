"""Project one explicitly selected #1282 decision for offline scenario review."""

import argparse
import json
import os
from pathlib import Path

from fpdb_3_legacy.plo4_scenario_review import MAX_BUNDLE_BYTES, canonical_digest, project_scenario_prefix


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--export", type=Path, required=True, help="Local #1282 export")
    parser.add_argument("--decision", required=True, help="Opaque decision ID in the export")
    parser.add_argument("--output", type=Path, required=True, help="New local file")
    args = parser.parse_args()
    with args.export.open("rb") as stream:
        raw = stream.read(MAX_BUNDLE_BYTES + 1)
    if len(raw) > MAX_BUNDLE_BYTES:
        parser.error("Export exceeds the size limit")
    document = json.loads(raw)
    matches = [d for d in document["decisions"] if d["decision_id"] == args.decision]
    if len(matches) != 1:
        parser.error("Expected exactly one matching decision")
    prefix = project_scenario_prefix(matches[0])
    fd = os.open(args.output, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as stream:
        json.dump(prefix, stream, sort_keys=True, indent=2)
        stream.write("\n")
    print("Prefix SHA-256", canonical_digest(prefix))


if __name__ == "__main__":
    main()
