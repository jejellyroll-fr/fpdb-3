"""Regenerate the public synthetic PLO4 closing-prefix fixture (#1282)."""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

from fpdb_3_legacy.Configuration import Config
from fpdb_3_legacy.plo4_closing_prefix import export_closing_prefixes, prefix_bytes
from fpdb_3_legacy.PokerStarsToFpdb import PokerStars

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "tests/fixtures/hands/pokerstars/review/plo4_closing_1282.txt"
OUTPUT = ROOT / "tests/fixtures/plo4_closing_1282.json"
MANIFEST = ROOT / "tests/fixtures/plo4_closing_1282.manifest.json"
# Public key for this synthetic example only. Real exports require a local secret.
EXAMPLE_KEY = b"synthetic-fixture-key-1282"


def build() -> tuple[bytes, bytes]:
    config = Config(file=str(ROOT / "HUD_config.xml.example"))
    hand = PokerStars(config=config, in_path=str(SOURCE), autostart=True).getProcessedHands()[0]
    document, _ = export_closing_prefixes([1], lambda _id: hand, hero="BTN", key=EXAMPLE_KEY)
    if document["coverage"]["exported"] != 1:
        raise ValueError("Synthetic fixture was not exported")
    data = prefix_bytes(document)
    manifest = {"schema": document["schema"], "version": document["version"],
                "sha256": hashlib.sha256(data).hexdigest(),
                "decision_id": document["decisions"][0]["decision_id"]}
    return data, (json.dumps(manifest, sort_keys=True, indent=2) + "\n").encode()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args(argv)
    data, manifest = build()
    if args.check:
        return int(not (OUTPUT.read_bytes() == data and MANIFEST.read_bytes() == manifest))
    OUTPUT.write_bytes(data)
    MANIFEST.write_bytes(manifest)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
