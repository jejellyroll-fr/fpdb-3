"""Reconstructed provenance controls for the campaign's real-engine matrix.

The original audit kit was unavailable. These controls reuse the repository's
synthetic histories and exercise storage, migration, and cache eligibility.
Select engines with FPDB_CERT_ENGINES as in test_campaign_sql_matrix.
"""

import pytest

from fpdb_3_legacy.analytics_query import Query, run_decision_ids, run_hand_ids, run_query
from fpdb_3_legacy.hand_provenance import SourceDeclaration, SourceKind
from tests import test_campaign_sql_matrix as sql_matrix
from tests.test_provenance_storage_2164 import (
    test_existing_rows_remain_unknown_after_migration as check_historical_migration,
)
from tests.test_provenance_storage_2164 import test_import_and_reload_provenance as check_round_trip
from tests.test_stars_room_boundaries_2163 import history


@pytest.fixture(params=sql_matrix.ENGINES or ("sqlite",))
def certified_db(request, legacy_config):
    yield from sql_matrix.certified_db.__wrapped__(request, legacy_config)


@pytest.fixture
def certified_importer(certified_db, legacy_config):
    from fpdb_3_legacy.Importer import Importer

    importer = Importer(None, {"testData": False, "threads": 1}, legacy_config)
    importer.database.disconnect()
    importer.database = certified_db
    try:
        yield importer
    finally:
        importer.database = None
        importer.close()


def test_provenance_round_trip(certified_db, legacy_config, tmp_path, certified_importer):
    check_round_trip(tmp_path, certified_importer, certified_db, legacy_config)


def test_historical_migration(certified_db, tmp_path, certified_importer):
    check_historical_migration(tmp_path, certified_importer, certified_db)


def test_provisional_cache_exclusion(certified_db, tmp_path, certified_importer):
    native = tmp_path / "native.txt"
    provisional = tmp_path / "provisional.txt"
    native.write_text(history("PokerStars", 1001), encoding="utf-8")
    provisional.write_text(history("PokerStars", 1002), encoding="utf-8")
    assert certified_importer.addImportFile(
        str(native), source_declaration=SourceDeclaration("PokerStars.COM", SourceKind.NATIVE)
    )
    assert certified_importer.addImportFile(str(provisional))
    assert certified_importer.runImport()[0] == 2
    certified_db.commit()
    cursor = certified_db.get_cursor()
    try:
        cursor.execute("SELECT id, sourceResolved FROM Hands ORDER BY siteHandNo")
        rows = cursor.fetchall()
        assert [bool(row[1]) for row in rows] == [True, False]
        resolved = rows[0][0]
        query = Query(metric="opportunities")
        assert run_hand_ids(certified_db, query) == [resolved]
        assert {row[0] for row in run_decision_ids(certified_db, query)} == {resolved}
        before = run_query(certified_db, query).total_opportunities
        assert before > 0
        certified_db.rebuild_hand_caches()
        cursor.execute("SELECT COALESCE(SUM(n), 0) FROM HudCache")
        assert cursor.fetchone()[0] == 2
        assert run_hand_ids(certified_db, query) == [resolved]
        assert run_query(certified_db, query).total_opportunities == before
    finally:
        cursor.close()
