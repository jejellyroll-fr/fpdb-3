"""A SQLite database holding one imported cash session, shared by the hand-bookmark tests (#973)."""

from __future__ import annotations

import shutil
from collections.abc import Iterator
from pathlib import Path

from fpdb_3_legacy.Configuration import Config
from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.hand_bookmarks import HandBookmarkRepository, HandTag
from fpdb_3_legacy.Importer import Importer

REPO = Path(__file__).resolve().parent.parent
CASH_FILE = REPO / "regression-test-files/cash/Stars/Flop/NLHE-6max-EUR-0.05-0.10-200911.txt"


def open_bookmark_db(tmp_path: Path) -> Iterator[Database]:
    """Yield a database with a fresh schema and the cash file imported; closed on exit."""
    shutil.copyfile(REPO / "HUD_config.xml", tmp_path / "HUD_config.xml")
    config = Config(file=str(tmp_path / "HUD_config.xml"))
    params = config.get_db_parameters()
    params.update(
        {
            "db-server": "sqlite",
            "db-backend": 4,
            "db-databaseName": str(tmp_path / "bookmarks.sqlite3"),
            "db-path": "",
        }
    )
    config.get_db_parameters = lambda: params
    schema = Database(config)
    schema.recreate_tables()
    schema.close_connection()

    importer = Importer(caller=None, settings={"testData": False, "threads": 1}, config=config, sql=None)
    importer.setCallHud(False)
    importer.addImportFile(str(CASH_FILE), "auto")
    importer.runImport()
    importer.close()

    database = Database(config)
    database.test_config = config  # type: ignore[attr-defined]
    yield database
    database.close_connection()


def user_tags(repo: HandBookmarkRepository) -> list[HandTag]:
    """The tags the person wrote, leaving the catalogue the application offers out.

    A database is born with the default presets (#1082), so a test that means "the
    tag I created" has to say so; comparing the whole catalogue would make every
    such test depend on the defaults.
    """
    return [tag for tag in repo.list_tags() if not tag.is_preset]
