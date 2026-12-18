"""Version 4 of ``hand_strength``: the vocabulary change and its rebuild (#1059).

Version 4 renames the stored ``pairDetail`` dimension onto the evaluator's own
Omaha vocabulary. That is a *value* change, so it takes an extractor version and
a rebuild -- and because the subsystem carries one version, the rebuild re-derives
every stored Hold'em row as well, not only the Omaha ones.

These tests are the proof that the bump does what it says on a real database:

* this code writes version 4, in both games;
* a database that still carries version-3 values is stale, and the rebuild
  replaces those values with the ones the classifier derives from the cards --
  not with anything read back from the row;
* running the rebuild a second time changes nothing, which is what makes it safe
  to run it again after an interruption.

PostgreSQL parity is the ``database-integration`` job's: the same rebuilder and
the same SQL run there against a real server.
"""

from __future__ import annotations

import pytest

from fpdb_3_legacy import analytics_lifecycle as lifecycle
from fpdb_3_legacy import hand_state as hs
from fpdb_3_legacy.analytics_rebuild import AnalyticsRebuilder
from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.Importer import Importer
from tests.helpers import analytics_golden as holdem_golden
from tests.helpers import plo_golden as plo

#: The importer closes the database in ``__del__``, so the fixtures hold it.
_IMPORTERS: list[Importer] = []

#: A version-3 name that no classifier produces any more: what a stale row holds.
V3_NAME = "middle_pair"

#: Put a version-3 name and version on every row, one literal per parameter marker.
_ROLL_BACK = {
    "%s": "UPDATE HandStates SET pairDetail = %s, stateVersion = 3",
    "?": "UPDATE HandStates SET pairDetail = ?, stateVersion = 3",
}

_STATE_ROWS = (
    "SELECT G.category, HS.actionNo, HS.streetName, HS.madeHand, HS.pairDetail, HS.drawsMask,"
    " HS.nutness, HS.blockersMask, HS.stateVersion"
    " FROM HandStates HS"
    " JOIN Hands H ON H.id = HS.handId"
    " JOIN Gametypes G ON G.id = H.gametypeId"
    " ORDER BY G.category, H.siteHandNo, HS.actionNo"
)


def _rows(db: Database) -> list[tuple]:
    cursor = db.get_cursor()
    cursor.execute(_STATE_ROWS)
    return [tuple(row) for row in cursor.fetchall()]


@pytest.fixture(scope="module")
def vocabulary_db(tmp_path_factory) -> Database:
    """One Hold'em hand and one four-card Omaha hand, imported and classified."""
    directory = tmp_path_factory.mktemp("hand-state-v4")
    config = plo.build_config(directory)
    db = Database(config)
    db.recreate_tables()
    importer = Importer(caller=None, settings={"testData": False, "threads": 1}, config=config, sql=None)
    importer.database = db
    for path in (*plo.plo_files(), holdem_golden.GOLDEN_DIR / "08_delayed_cbet.txt"):
        importer.addImportFile(str(path), "PokerStars")
    importer.runImport()
    _IMPORTERS.append(importer)
    return db


def _games(db: Database) -> dict[str, int]:
    counts: dict[str, int] = {}
    for row in _rows(db):
        counts[row[0]] = counts.get(row[0], 0) + 1
    return counts


def test_this_code_writes_version_four(vocabulary_db: Database) -> None:
    """The version in the registry, the version on every row, and the vocabulary agree."""
    assert lifecycle.EXTRACTOR_VERSIONS["hand_strength"] == 4
    rows = _rows(vocabulary_db)
    assert rows, "the fixture imports nothing"
    assert {row[8] for row in rows} == {4}
    assert {row[4] for row in rows} <= set(hs.PAIR_DETAILS) | {None}


def test_the_database_really_holds_both_games(vocabulary_db: Database) -> None:
    """The bump's consequence is about Hold'em rows too, so both must be present."""
    games = _games(vocabulary_db)
    assert games.get("holdem", 0) > 0, games
    assert games.get("omahahi", 0) > 0, games


def test_a_version_three_database_is_stale(vocabulary_db: Database) -> None:
    """A database stamped 3 is not read as current: that is what sends it to a rebuild."""
    correct = _rows(vocabulary_db)
    cursor = vocabulary_db.get_cursor()
    try:
        cursor.execute("UPDATE AnalyticsMeta SET value = '3' WHERE name = 'hand_strength_version'")
        vocabulary_db.commit()
        assert lifecycle.is_stale(vocabulary_db, "hand_strength")
        assert "hand_strength" in lifecycle.rebuildable_subsystems(vocabulary_db)
    finally:
        cursor.execute("UPDATE AnalyticsMeta SET value = '4' WHERE name = 'hand_strength_version'")
        vocabulary_db.commit()
    assert not lifecycle.is_stale(vocabulary_db, "hand_strength")
    assert _rows(vocabulary_db) == correct


def test_the_rebuild_re_derives_the_rows_instead_of_trusting_them(vocabulary_db: Database) -> None:
    """Every row, in both games, comes back from the cards -- not from the row.

    The stored values are overwritten with a version-3 name and the version is
    rolled back to 3, which is exactly the state a database that has not been
    rebuilt since version 3 is in. The rebuild must replace all of it.
    """
    correct = _rows(vocabulary_db)
    cursor = vocabulary_db.get_cursor()
    # Two literals rather than one interpolated statement: the parameter marker is
    # the backend's, and building it into the SQL is the shape every scanner reads
    # as injection.
    cursor.execute(_ROLL_BACK["%s" if vocabulary_db.sql.query["placeholder"] == "%s" else "?"], (V3_NAME,))
    cursor.execute("UPDATE AnalyticsMeta SET value = '3' WHERE name = 'hand_strength_version'")
    vocabulary_db.commit()
    assert {row[4] for row in _rows(vocabulary_db)} == {V3_NAME}
    assert lifecycle.is_stale(vocabulary_db, "hand_strength")

    result = AnalyticsRebuilder(vocabulary_db, None).run(["hand_strength"])

    assert not result.failed, result.failures
    assert not lifecycle.is_stale(vocabulary_db, "hand_strength")
    rebuilt = _rows(vocabulary_db)
    assert rebuilt == correct, "the rebuild must re-derive what a fresh import derives"
    assert {row[8] for row in rebuilt} == {4}
    assert {row[4] for row in rebuilt} != {V3_NAME}


def test_the_rebuild_is_idempotent(vocabulary_db: Database) -> None:
    """A second run changes nothing, in either game: safe to repeat after a crash."""
    before = _rows(vocabulary_db)
    AnalyticsRebuilder(vocabulary_db, None).run(["hand_strength"])
    assert _rows(vocabulary_db) == before
    AnalyticsRebuilder(vocabulary_db, None).run(["hand_strength"])
    assert _rows(vocabulary_db) == before


def test_the_column_holds_every_name_without_a_schema_change(vocabulary_db: Database) -> None:
    """The probe the bump needed: the ``pairDetail`` column as this database declares it.

    Version 3 stored a 23-character name there (``pocket_pair_below_board``); the
    longest version-4 name is 11. Read the declared width and measure the
    vocabulary against it rather than assuming the two agree.
    """
    cursor = vocabulary_db.get_cursor()
    declared_type = next(
        row[2] for row in cursor.execute("PRAGMA table_info(HandStates)").fetchall() if row[1] == "pairDetail"
    )
    declared = int(declared_type.split("(")[1].split(")")[0])
    assert declared == 24, declared_type
    assert max(len(name) for name in hs.PAIR_DETAILS) < declared
    # And the rows really hold them: nothing was truncated on the way in.
    assert {row[4] for row in _rows(vocabulary_db)} <= set(hs.PAIR_DETAILS) | {None}
