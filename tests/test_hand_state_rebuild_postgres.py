"""The hand-state rebuild, executed against a live PostgreSQL server (#1161).

The ``database-integration`` job proves the schema, the HUD transaction, the
import round trip and the point-in-time cutoff on a live server, but nothing it
ran wrote a ``HandStates`` row: the rebuild was asserted by construction and
never executed. The parts of it that are *not* the same on PostgreSQL as on
SQLite are exactly the parts a version bump exercises — the multi-row
``INSERT ... VALUES`` with its ``%s`` marker, the ``DELETE`` inside the per-hand
transaction, and ``VARCHAR(24)`` bounding the vocabulary names.

The claim under test is the lifecycle's, and it does not name a version: a
subsystem whose recorded version is behind the code's is stale, and a rebuild
must *re-derive* its rows from the stored situations — not read the stale ones
back — then stamp the rows and the bookkeeping with the version this code
carries. Written this way it holds for the version current today and stays
true when the vocabulary is bumped again.

Skipped unless FPDB_TEST_DATABASES names postgresql, like the other live tests.
"""

from __future__ import annotations

import os
import shutil
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from fpdb_3_legacy import analytics_lifecycle as lifecycle
from fpdb_3_legacy.analytics_rebuild import AnalyticsRebuilder
from fpdb_3_legacy.Configuration import Config
from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.db_rows import Row, rows_by_alias
from fpdb_3_legacy.Importer import Importer
from tests.test_database_backend_integration import _connection, _enabled_backends, _reset_schema

REPO = Path(__file__).resolve().parent.parent
# A Hold'em hand that reaches showdown, so both players' cards are known and the
# postflop decisions are classified: nine states over fifteen situations.
HAND_FILE = REPO / "tests" / "fixtures" / "hands" / "pokerstars" / "holdem" / "cash_nl_6max.txt"

STALE_LABEL = "stale"

pytestmark = pytest.mark.integration


@pytest.fixture
def config(tmp_path: Path) -> Iterator[Config]:
    if "postgresql" not in _enabled_backends():
        pytest.skip("live postgresql service not requested")
    shutil.copyfile(REPO / "HUD_config.xml", tmp_path / "HUD_config.xml")
    config = Config(file=str(tmp_path / "HUD_config.xml"))
    params = config.get_db_parameters()
    params.update(
        {
            "db-server": "postgresql",
            "db-backend": Database.PGSQL,
            "db-databaseName": os.environ.get("FPDB_POSTGRES_DB", "fpdb"),
            "db-host": os.environ.get("FPDB_POSTGRES_HOST", "127.0.0.1"),
            "db-port": int(os.environ.get("FPDB_POSTGRES_PORT", "5432")),
            "db-user": os.environ.get("FPDB_POSTGRES_USER", "fpdb"),
            "db-password": os.environ.get("FPDB_POSTGRES_PASSWORD", "fpdb"),
            "db-path": "",
        }
    )
    config.get_db_parameters = lambda: params
    with _connection("postgresql") as connection:
        _reset_schema(connection, "postgresql")
    schema = Database(config)
    schema.recreate_tables()
    schema.close_connection()
    yield config


@pytest.fixture
def db(config: Config) -> Iterator[Database]:
    database = Database(config)
    database.resetBulkCache()
    yield database
    database.rollback()
    database.close_connection()


def _import(config: Config) -> None:
    """Import the one hand the rebuild is asked to re-derive."""
    importer = Importer(caller=None, settings={"testData": False, "threads": 1}, config=config, sql=None)
    importer.setCallHud(False)
    importer.set_progress_callbacks(lambda _total: None, lambda _path, _count: None, lambda: None)
    importer.addImportFile(str(HAND_FILE), "PokerStars")
    stored, _duplicates, *_rest = importer.runImport()
    importer.close()
    assert stored == 1


def _states(db: Database) -> list[Row]:
    """The stored states of the imported hand, in action order.

    Read through ``rows_by_alias``: PostgreSQL folds these camelCase names to
    lower case in ``cursor.description`` while SQLite and MySQL keep them, which
    is the trap the helper exists for.
    """
    c = db.get_cursor()
    c.execute(
        "SELECT actionNo, street, streetName, madeHand, madeHandRank, madeHandLabel, pairDetail,"
        " drawsMask, nutness, nutnessBeats, nutnessHoldings, blockersMask, stateVersion"
        " FROM HandStates ORDER BY actionNo"
    )
    return rows_by_alias(c)


def _without_version(row: Row) -> dict[str, Any]:
    """One stored state with its version stamp left out, spelled as the backend gave it."""
    return {name: value for name, value in row.items() if str(name).lower() != "stateversion"}


def _poison(db: Database) -> int:
    """Write a database whose hand states come from an older extractor.

    Every row carries a label no rule produces and the version before this
    code's, and the bookkeeping forgets the subsystem, which is how a database
    imported before the version existed looks. The version asked for is the one
    the code carries, so the case stays true across a bump.
    """
    current = lifecycle.EXTRACTOR_VERSIONS["hand_strength"]
    c = db.get_cursor()
    # Literal markers rather than the backend's: this module only ever runs
    # against PostgreSQL, and a statement assembled from parts reads as an
    # injection site to the analysers even when every part is a constant.
    c.execute("UPDATE HandStates SET madeHandLabel = %s", (STALE_LABEL,))
    c.execute("UPDATE HandStates SET stateVersion = %s", (current - 1,))
    c.execute("DELETE FROM AnalyticsMeta WHERE name = %s", ("hand_strength_version",))
    db.commit()
    assert lifecycle.is_stale(db, "hand_strength")
    return current


def test_the_rebuild_re_derives_the_states_and_stamps_the_current_version(config: Config, db: Database) -> None:
    """The rows are re-derived from the situations, and both stamps move to this code's version."""
    _import(config)
    current = lifecycle.EXTRACTOR_VERSIONS["hand_strength"]
    expected = _states(db)
    assert len(expected) == 9, "the fixture must classify its postflop decisions"
    _poison(db)

    result = AnalyticsRebuilder(db, config).run(["hand_strength"])

    assert (result.rebuilt, result.failed, result.skipped) == (1, 0, 0)
    assert result.failures == []
    rebuilt = _states(db)
    assert [_without_version(row) for row in rebuilt] == [_without_version(row) for row in expected]
    assert {row["stateVersion"] for row in rebuilt} == {current}
    assert all(row["madeHandLabel"] != STALE_LABEL for row in rebuilt)
    assert not lifecycle.is_stale(db, "hand_strength")


def test_the_vocabulary_fits_the_bounded_column_and_two_runs_agree(
    config: Config,
    db: Database,
) -> None:
    """A second run changes nothing, and the names the column holds are the classifier's own.

    ``pairDetail`` is ``VARCHAR(24)`` on all three backends, so a name that grew
    past it would fail the ``INSERT`` on PostgreSQL alone — which is one of the
    reasons this module exists. Reading the stored values also pins the width
    the classifier actually uses, rather than the one the schema allows.
    """
    _import(config)
    _poison(db)

    AnalyticsRebuilder(db, config).run(["hand_strength"])
    first = _states(db)
    AnalyticsRebuilder(db, config).run(["hand_strength"])
    second = _states(db)

    assert first == second
    details = [row["pairDetail"] for row in first if row["pairDetail"]]
    assert details, "the hand must store at least one pair detail"
    assert max(len(detail) for detail in details) <= 24
    # And the column really is bounded: a name that grew past it aborts the write
    # here rather than being stored whole, which is what makes the width above a
    # fact about the backend instead of a comment about it.
    c = db.get_cursor()
    with pytest.raises(Exception):  # noqa: B017, PT011 - the driver's exception type differs per backend
        c.execute("UPDATE HandStates SET pairDetail = %s", ("x" * 25,))
    db.rollback()
