"""Measure and reconcile NLHE explanations on disposable synthetic databases.

Run with --engines sqlite postgresql mariadb mysql. MySQL requires
--mysql-binary pointing to a local 8.4 mysqld.
"""

import argparse
import hashlib
import json
import shutil
import sys
import tempfile
import time
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

# Support direct execution from the tools directory.
# pylint: disable=wrong-import-position
from fpdb_3_legacy.Configuration import Config
from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.Importer import Importer
from fpdb_3_legacy.research_decision_explanations import (
    OPENER_FOLD_TO_THREE_BET,
    OPENER_FOUR_BET,
    ExplanationHandle,
)
from fpdb_3_legacy.research_worker_db import WorkerDatabase
from tools.wave9_database_parity import _server

# pylint: enable=wrong-import-position


class CountedCursor:
    def __init__(self, cursor, counter):
        self.cursor = cursor
        self.counter = counter

    def execute(self, *args, **kwargs):
        self.counter[0] += 1
        return self.cursor.execute(*args, **kwargs)

    def __getattr__(self, name):
        return getattr(self.cursor, name)


def measure(db, metric):
    count = [0]
    with ExitStack() as stack:
        for cls in (Database, WorkerDatabase):
            original = cls.get_cursor

            def counted(owner, *args, original=original, **kwargs):
                return CountedCursor(original(owner, *args, **kwargs), count)

            stack.enter_context(patch.object(cls, "get_cursor", counted))
        started = time.perf_counter()
        handle = ExplanationHandle(db, {}, metric)
        elapsed = (time.perf_counter() - started) * 1000
        try:
            rows = []
            for offset in range(0, handle.candidates, 100):
                rows.extend(handle.page(offset, 100))
            for row in rows:
                if row["reference"]:
                    row["reference"].pop("snapshot")
            digest = hashlib.sha256(json.dumps(rows, sort_keys=True).encode()).hexdigest()
            return dict(sql=count[0], ms=round(elapsed, 2), candidates=handle.candidates,
                        hands=handle.hands, counts=dict(handle.counts), numerator=handle.numerator,
                        rate=handle.rate, digest=digest)
        finally:
            handle.close()


def run(params, directory):
    config_path = directory / "HUD_config.xml"
    shutil.copyfile(ROOT / "HUD_config.xml.example", config_path)
    config = Config(file=str(config_path))
    config.get_db_parameters = lambda: params
    db = Database(config)
    try:
        db.recreate_tables()
        importer = Importer(caller=None, settings={"testData": False, "threads": 1}, config=config, sql=None)
        importer.database.disconnect()
        importer.database = db
        source = (ROOT / "tests/fixtures/wave3_preflop/99000000005.txt").read_text()
        results = {}
        previous = 0
        for size in (20, 200):
            path = directory / f"synthetic-{size}.txt"
            path.write_text("\n\n".join(source.replace("99000000005", str(98000000000 + i), 1)
                                        for i in range(previous, size)))
            importer.addImportFile(str(path), "PokerStars")
            if importer.runImport()[0] != size - previous:
                raise RuntimeError("Synthetic import count differs from the requested population")
            previous = size
            for metric in (OPENER_FOLD_TO_THREE_BET, OPENER_FOUR_BET):
                for temperature in ("cold", "warm"):
                    result = measure(db, metric)
                    if result["candidates"] != size:
                        raise RuntimeError("Candidate count differs from the requested population")
                    if metric == OPENER_FOLD_TO_THREE_BET:
                        if result["numerator"] != size or result["rate"] != 1:
                            raise RuntimeError("Unexpected fold population")
                    else:
                        if result["counts"]["excluded"] != size or result["rate"] is not None:
                            raise RuntimeError("Unexpected four-bet population")
                    results[f"{size}/{metric}/{temperature}"] = result
        return results
    finally:
        db.disconnect()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--engines", nargs="+", default=["sqlite"],
                        choices=["sqlite", "postgresql", "mariadb", "mysql"])
    parser.add_argument("--mysql-binary")
    args = parser.parse_args()
    baseline = None
    for engine in args.engines:
        with tempfile.TemporaryDirectory(prefix="fpdb-explain-test-") as temp:
            directory = Path(temp)
            with _server(engine, directory, args.mysql_binary) as params:
                results = run(params, directory)
        signatures = {key: (value["digest"], value["counts"], value["numerator"])
                      for key, value in results.items()}
        if baseline is not None:
            if signatures != baseline:
                raise RuntimeError(f"{engine} differs from baseline")
        baseline = signatures
        print(json.dumps({"engine": engine, "results": results}, sort_keys=True), flush=True)


if __name__ == "__main__":
    main()
