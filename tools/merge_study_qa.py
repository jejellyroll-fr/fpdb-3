"""Combine the Study Explorer offscreen capture manifests."""

import argparse
import json
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("capture_directory", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    paths = sorted(path for path in args.capture_directory.glob("scale-*/*.json") if path.name != "pytest-results.json")
    if not paths:
        parser.error("no scale capture manifests found")
    records = [json.loads(path.read_text(encoding="utf-8")) for path in paths]
    records.sort(key=lambda row: (float(row["qt_scale_factor"]), row["theme"], row["language"], row["requested"]))
    runs = [json.loads(path.read_text(encoding="utf-8"))
            for path in sorted(args.capture_directory.glob("scale-*/pytest-results.json"))]
    if not runs:
        parser.error("no pytest result manifests found")
    args.output.write_text(json.dumps({"cases": records, "runs": runs}, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
