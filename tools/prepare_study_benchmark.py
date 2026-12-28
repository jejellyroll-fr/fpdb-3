#!/usr/bin/env python3
"""Extend an explicit demo workspace copy with the synthetic PLO river corpus."""

from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path


def prepare(demo: Path, output: Path) -> None:  # pylint: disable=import-outside-toplevel
    """Create a new database without changing the source workspace."""
    from fpdb_3_legacy.Configuration import Config
    from fpdb_3_legacy.Database import Database
    from fpdb_3_legacy.Importer import Importer
    from tests.helpers.plo_river_golden import river_files

    source = demo / "demo.db3"
    config_file = demo / "HUD_config.xml"
    if not source.is_file() or not config_file.is_file():
        raise ValueError("An explicit synthetic demo workspace is required")
    if output.exists():
        raise FileExistsError(output)
    if not output.parent.is_dir():
        raise FileNotFoundError(output.parent)
    shutil.copyfile(source, output)
    config = Config(file=str(config_file))
    params = config.get_db_parameters()
    params.update({"db-server": "sqlite", "db-backend": 4, "db-databaseName": str(output), "db-path": ""})
    config.get_db_parameters = lambda: params
    database = Database(config)
    importer = Importer(caller=None, settings={"testData": False, "threads": 1}, config=config, sql=None)
    importer.database = database
    try:
        for path in river_files():
            importer.addImportFile(str(path), "PokerStars")
        importer.runImport()
    finally:
        database.disconnect()
    from tools.benchmark_study_explorer import validate_corpus

    validate_corpus(output)


def main() -> None:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--demo", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    prepare(args.demo.resolve(), args.output.resolve())


if __name__ == "__main__":
    main()
