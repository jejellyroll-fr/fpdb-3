"""Benchmark the on-demand Draw Advantage Research path on synthetic SQLite hands."""

from __future__ import annotations

import argparse
import json
import platform
import sqlite3
import statistics
import time
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory

from fpdb_3_legacy.Configuration import Config
from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.Importer import Importer
from fpdb_3_legacy.research_draw_advantage import DrawRuleProfile, run_draw_advantage_research

FIXTURE_RELATIVE = Path("tests/fixtures/hands/pokerstars/draw/5card_draw.txt")
HAND_NUMBER = "4234567890"


def _arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo-root", type=Path, default=Path.cwd())
    parser.add_argument("--hands", type=int, default=40)
    parser.add_argument("--warmups", type=int, default=3)
    parser.add_argument("--runs", type=int, default=20)
    parser.add_argument("--phase", default="candidate")
    args = parser.parse_args()
    if args.hands <= 0 or args.warmups < 0 or args.runs <= 0:
        parser.error("hands and runs must be positive; warmups cannot be negative")
    return args


def main() -> None:
    args = _arguments()
    root = args.repo_root.resolve()
    fixture = root / FIXTURE_RELATIVE
    source = fixture.read_text(encoding="utf-8")
    if HAND_NUMBER not in source:
        raise ValueError(f"expected fixture hand number {HAND_NUMBER} in {fixture}")

    with TemporaryDirectory(prefix="fpdb-wave7-research-bench-") as temp_dir:
        temp_root = Path(temp_dir)
        db_file = str(temp_root / "wave7-benchmark.sqlite3")
        config = Config(file=str(root / "HUD_config.xml"))
        params = config.get_db_parameters()
        params.update({
            "db-host": "localhost",
            "db-server": "sqlite",
            "db-port": 5432,
            "db-name": db_file,
            "db-user": "wave7-benchmark",
            "db-password": "unused",
            "db-backend": 4,
            "db-databaseName": db_file,
            "db-path": "",
        })
        config.get_db_parameters = lambda: params

        db = Database(config)
        db.recreate_tables()
        importer = Importer(
            caller=None,
            settings={"testData": False, "threads": 1},
            config=config,
            sql=None,
        )
        importer.database = db
        for index in range(args.hands):
            hand_number = str(9_800_000_000 + index)
            hand_path = temp_root / f"synthetic_{index:05d}.txt"
            hand_path.write_text(source.replace(HAND_NUMBER, hand_number, 1), encoding="utf-8")
            importer.addImportFile(str(hand_path), "PokerStars")
        imported = importer.runImport()[0]
        if imported != args.hands:
            raise RuntimeError(f"expected {args.hands} imported hands, saw {imported}")

        profile = DrawRuleProfile(
            "wave7-benchmark-test-profile-v1",
            {0: Decimal("1"), 1: Decimal("1")},
            4,
        )
        def profile_for_hand(_hand):
            return profile

        def analyze():
            return run_draw_advantage_research(
                db,
                {"game": ["fivedraw"]},
                rule_profile_for_hand=profile_for_hand,
            )

        for _ in range(args.warmups):
            analyze()

        durations_ms = []
        for _ in range(args.runs):
            started = time.perf_counter()
            report = analyze()
            durations_ms.append((time.perf_counter() - started) * 1000)
        ordered = sorted(durations_ms)
        result = {
            "phase": args.phase,
            "python": platform.python_version(),
            "sqlite": sqlite3.sqlite_version,
            "synthetic_hands": args.hands,
            "imported_hands": imported,
            "decision_contexts": report.coverage["decision_contexts"],
            "rate_rows": len(report.rates),
            "matrix_rows": len(report.draw_matrix),
            "warmups": args.warmups,
            "runs": args.runs,
            "median_ms": round(statistics.median(durations_ms), 3),
            "p95_ms": round(ordered[max(0, int(len(ordered) * 0.95) - 1)], 3),
        }
        print(json.dumps(result, sort_keys=True))
        db.disconnect()


if __name__ == "__main__":
    main()
