#!/usr/bin/env python3
"""Export a hand-history file to checked PokerStars text and a provenance sidecar.

Usage: python tools/export_pokerstars.py input.txt new-output.txt [--site Winamax]
Keep the .provenance.json file with the output. Unsupported hands are refused.
"""

import argparse
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from fpdb_3_legacy.Configuration import Config  # pylint: disable=wrong-import-position
from fpdb_3_legacy.pokerstars_export import ExportError, export_file  # pylint: disable=wrong-import-position


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("destination", type=Path, help="New output file; a .provenance.json sidecar is also created")
    parser.add_argument("--site", help="Force a known source site instead of automatic detection")
    parser.add_argument("--config", type=Path, help="Optional FPDB configuration file")
    args = parser.parse_args(argv)
    config = Config(file=str(args.config)) if args.config else Config()
    try:
        manifest = export_file(args.source, args.destination, config, args.site)
    except (ExportError, OSError) as exc:
        print(f"Export refused: {exc}", file=sys.stderr)
        return 1
    print(f"Exported {len(manifest['hands'])} hand(s). Keep the provenance sidecar with the output.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
