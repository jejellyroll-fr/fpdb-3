"""Measure Hand Review loads on disposable, invented PokerStars-format hands.

Run from the repository root with ``python -m tools.hand_review_certification.benchmark_synthetic --out /tmp/review.json``.
Results are exploratory until compared with the approved baseline on a quiet runner.
"""

from __future__ import annotations

import argparse
import json
import math
import platform
import statistics
import tempfile
from pathlib import Path
from shutil import copyfile
from time import perf_counter
from typing import Any

from PySide6.QtCore import qVersion
from PySide6.QtWidgets import QApplication

from tools.hand_review_certification.fixture import revision
from tools.hand_review_certification.harness import close_viewer, create_viewer, no_dialogs, no_empty_state
from tools.hand_review_certification.operations import FILTER_SPECS, set_filter
from tools.hand_review_certification.recorder import attach


def synthetic_hand(number: int, kind: str) -> str:
    """An invented two-player hand, with no imported source history."""
    game = "Hold'em No Limit ($0.05/$0.10 USD)"
    if kind == "tournament":
        game = "Tournament #987654321, $5.50+$0.50 USD Hold'em No Limit - Level I (10/20)"
    elif kind != "cash":
        raise ValueError(f"Unknown hand kind: {kind}")
    return f"""PokerStars Hand #{number}: {game} - 2026/01/01 12:00:00 ET
Table 'Synthetic' 2-max Seat #1 is the button
Seat 1: Aster ($10.00 in chips)
Seat 2: Beryl ($10.00 in chips)
Aster: posts small blind $0.05
Beryl: posts big blind $0.10
*** HOLE CARDS ***
Dealt to Aster [As Kc]
Aster: folds
Uncalled bet ($0.05) returned to Beryl
Beryl collected $0.10 from pot
*** SUMMARY ***
Total pot $0.10 | Rake $0.00
Seat 1: Aster folded before Flop
Seat 2: Beryl collected ($0.10)
"""


def build_database(root: Path, hands: int) -> tuple[Any, dict[str, dict[str, set[int]]]]:
    """Create a fresh SQLite database under the caller's temporary directory."""
    from fpdb_3_legacy.Configuration import Config  # noqa: PLC0415
    from fpdb_3_legacy.Database import Database  # noqa: PLC0415
    from fpdb_3_legacy.hand_bookmarks import REVIEW_REVIEWED, HandBookmarkRepository  # noqa: PLC0415
    from fpdb_3_legacy.Importer import Importer  # noqa: PLC0415

    config_path = root / "HUD_config.xml"
    copyfile(Path.cwd() / "HUD_config.xml.example", config_path)
    config = Config(file=str(config_path))
    params = config.get_db_parameters()
    params.update({"db-server": "sqlite", "db-backend": 4, "db-path": "", "db-databaseName": str(root / "db.sqlite3")})
    config.get_db_parameters = lambda: params
    db = Database(config)
    db.recreate_tables()
    try:
        for kind, first in (("cash", 900000), ("tournament", 900000 + hands)):
            source = root / f"{kind}.txt"
            source.write_text("\n".join(synthetic_hand(n, kind) for n in range(first, first + hands)), encoding="utf-8")
            importer = Importer(caller=None, settings={"testData": False, "threads": 1}, config=config, sql=None)
            importer.setCallHud(False)
            try:
                importer.addImportFile(str(source))
                if importer.runImport()[0] != hands:
                    raise RuntimeError(f"Incomplete synthetic {kind} import")
            finally:
                importer.close()
        cursor = db.get_cursor()
        try:
            cursor.execute("SELECT id, tourneyId FROM Hands ORDER BY id")
            rows = cursor.fetchall()
        finally:
            cursor.close()
        if len(rows) != hands * 2:
            raise RuntimeError("Unexpected synthetic population")
        expected = {kind: {name: set() for name in ("all", "favorites", "to_review", "reviewed")}
                    for kind in ("cash", "tournament")}
        bookmarks = HandBookmarkRepository(db)
        for index, (hand_id, tourney_id) in enumerate(rows):
            group = expected["cash" if tourney_id is None else "tournament"]
            group["all"].add(hand_id)
            if index % 2 == 0:
                bookmarks.mark(hand_id)
                group["favorites"].add(hand_id)
                group["reviewed" if index % 4 == 0 else "to_review"].add(hand_id)
            if index % 4 == 0:
                bookmarks.set_review_status(hand_id, REVIEW_REVIEWED)
    finally:
        db.close_connection()
    return config, expected


def measure(config: Any, app: QApplication, repeats: int, expected: dict[str, dict[str, set[int]]]) -> list[dict[str, Any]]:
    """Record warm loads and verify each displayed page against its population."""
    from fpdb_3_legacy.Database import Database  # noqa: PLC0415

    samples = []
    for kind in ("cash", "tournament"):
        db = Database(config)
        recorder = attach(db)
        viewer, module = create_viewer(kind, config, db, 100)
        try:
            for spec in FILTER_SPECS[:4]:
                set_filter(viewer, spec)
                with no_dialogs(module), no_empty_state(module):
                    viewer.loadHands(None)
                for repeat in range(repeats):
                    recorder.reset()
                    with no_dialogs(module), no_empty_state(module):
                        started = perf_counter()
                        viewer.loadHands(None)
                        viewer.view.repaint()
                        app.processEvents()
                        elapsed = (perf_counter() - started) * 1000
                    population = viewer.all_handids
                    if len(population) != len(expected[kind][spec["name"]]) or set(population) != expected[kind][spec["name"]]:
                        raise RuntimeError("The loaded population differs from the synthetic oracle")
                    model = viewer.filterModel
                    column = viewer.colnum["HandId"]
                    shown = [int(model.index(row, column).data()) for row in range(model.rowCount())]
                    if not shown or set(shown) != set(population[:100]):
                        raise RuntimeError("The rendered page does not match the loaded population")
                    samples.append({"kind": kind, "filter": spec["name"], "repeat": repeat, "ms": elapsed,
                                    "queries": len(recorder.statements), "population": len(population), "rendered": len(shown)})
        finally:
            close_viewer(viewer, db, app)
    return samples


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True, help="New JSON file for raw samples")
    parser.add_argument("--hands", type=int, default=400, help="Synthetic hands per family")
    parser.add_argument("--repeats", type=int, default=20)
    args = parser.parse_args()
    if args.hands < 4 or args.repeats < 1:
        parser.error("--hands must be at least 4 and --repeats must be positive")
    if args.out.exists():
        parser.error("--out must name a new file")
    app = QApplication.instance() or QApplication([])
    with tempfile.TemporaryDirectory(prefix="fpdb-review-benchmark-") as temporary:
        config, expected = build_database(Path(temporary), args.hands)
        samples = measure(config, app, args.repeats, expected)
    summary = []
    for kind in ("cash", "tournament"):
        for spec in FILTER_SPECS[:4]:
            values = sorted(s["ms"] for s in samples if s["kind"] == kind and s["filter"] == spec["name"])
            summary.append({"kind": kind, "filter": spec["name"], "p50_ms": statistics.median(values),
                            "p95_ms": values[math.ceil(0.95 * len(values)) - 1]})
    result = {"revision": revision(Path.cwd()), "platform": platform.platform(), "qt": qVersion(),
              "qpa": app.platformName(), "hands_per_family": args.hands,
              "repeats": args.repeats, "samples": samples, "summary": summary}
    with args.out.open("x", encoding="utf-8") as output:
        json.dump(result, output, indent=2)
        output.write("\n")


if __name__ == "__main__":
    main()
