"""Pin the two historical draw sources without inferring choice origin (#1636)."""

import csv
import hashlib
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_native_draw_inventory_matches_repository_sources():
    inventory = json.loads((ROOT / "docs/qa/draw-choice-source-inventory-1636.json").read_text(encoding="utf-8"))
    with (ROOT / "docs/wave10-native-corpus.csv").open(encoding="utf-8", newline="") as index:
        rows = {row["path"]: row for row in csv.DictReader(index)}
    for entry in inventory:
        raw = (ROOT / entry["path"]).read_bytes()
        source = raw.decode("utf-8-sig")
        indexed = rows[entry["path"]]
        assert hashlib.sha256(raw).hexdigest() == entry["sha256"] == indexed["sha256"]
        assert (entry["room"], entry["variant"], entry["format"], entry["source_provenance"]) == (
            indexed["site"],
            indexed["variant"],
            indexed["format"],
            indexed["provenance"],
        )
        assert len(re.findall(r"\bstands pat\b", source, re.I)) == entry["bare_pat_markers"]
        draws = re.findall(r'<event\b[^>]*type="DRAW"[^>]*text="(\d+)"', source, re.I)
        assert list(map(int, draws)) == entry["xml_draw_counts"]
        assert entry["cause"] == "unknown"
        assert entry["export_version"] is None and entry["effective_dates"] is None
