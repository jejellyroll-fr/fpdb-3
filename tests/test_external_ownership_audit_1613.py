"""Read-only ownership checks for additive external identities."""

import os
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path

import pytest

from fpdb_3_legacy.external_identity_audit import audit_external_ownership_batch
from fpdb_3_legacy.external_identity_store import ExternalIdentity, ExternalIdentityStore, schema_statements
from tests.test_external_identity_store_1613 import connection_for

ENGINES = ["sqlite", *filter(None, os.environ.get("FPDB_EXTERNAL_ID_ENGINES", "").split(","))]


@pytest.mark.parametrize("backend", ENGINES)
def test_ownership_audit_preserves_rows_and_checks_both_roots(backend):
    with tempfile.TemporaryDirectory(prefix="fpdb-owner-", dir="/tmp" if os.name == "posix" else None) as folder:
        with connection_for(backend, Path(folder)) as (connection, _):
            cursor = connection.cursor()
            try:
                mysql = backend in ("mysql", "mariadb")
                cursor.execute("CREATE TABLE Gametypes (id INTEGER PRIMARY KEY, siteId INTEGER)")
                cursor.execute("CREATE TABLE TourneyTypes (id INTEGER PRIMARY KEY, siteId INTEGER)")
                if mysql:
                    cursor.execute("CREATE TABLE Hands (id BIGINT UNSIGNED PRIMARY KEY, gametypeId INTEGER)")
                    cursor.execute("CREATE TABLE Tourneys (id INT UNSIGNED PRIMARY KEY, tourneyTypeId INTEGER)")
                else:
                    cursor.execute("CREATE TABLE Hands (id BIGINT PRIMARY KEY, gametypeId INTEGER)")
                    cursor.execute("CREATE TABLE Tourneys (id INTEGER PRIMARY KEY, tourneyTypeId INTEGER)")
                for statement in schema_statements(backend):
                    cursor.execute(statement)
                cursor.execute("INSERT INTO Gametypes VALUES (1,154),(2,NULL)")
                cursor.execute("INSERT INTO TourneyTypes VALUES (1,154)")
                cursor.execute("INSERT INTO Hands VALUES (1,1),(2,1),(3,2),(4,1)")
                cursor.execute("INSERT INTO Tourneys VALUES (1,1),(2,1)")
                store = ExternalIdentityStore(connection, backend)
                for owner, site in ((1, 154), (2, 155), (3, 154), (4, 154)):
                    store.bind(ExternalIdentity("hand", site, "native", str(owner)), owner)
                for owner, site in ((1, 154), (2, 155)):
                    store.bind(ExternalIdentity("tournament", site, "uuid", f"uuid-{owner}"), owner)
                cursor.execute("UPDATE HandExternalIds SET sourceDerived=2 WHERE handId=4")
                connection.commit()
                read_only = ExternalIdentityStore(connection, backend, read_only=True)
                cursor.execute("SELECT handId,siteId,sourceDerived FROM HandExternalIds ORDER BY handId")
                before = cursor.fetchall()
                first = audit_external_ownership_batch(read_only, kind="hand", after_owner_id=0, limit=2)
                assert (first.last_owner_id, first.owners_checked, first.mappings_checked, first.done) == (
                    2,
                    2,
                    2,
                    False,
                )
                assert first.issues == ((2, "site_mismatch"),)
                second = audit_external_ownership_batch(read_only, kind="hand", after_owner_id=2, limit=2)
                assert second.done and second.issues == ((3, "missing_owner_site"), (4, "invalid_mapping"))
                tournaments = audit_external_ownership_batch(read_only, kind="tournament", after_owner_id=0, limit=2)
                assert tournaments.done and tournaments.issues == ((2, "site_mismatch"),)
                cursor.execute("SELECT handId,siteId,sourceDerived FROM HandExternalIds ORDER BY handId")
                assert cursor.fetchall() == before
            finally:
                cursor.close()


@pytest.mark.parametrize(("kind", "after", "limit"), [("other", 0, 1), ("hand", -1, 1), ("hand", 0, 1001)])
def test_invalid_scan_is_refused(kind, after, limit):
    with pytest.raises(ValueError):
        audit_external_ownership_batch(None, kind=kind, after_owner_id=after, limit=limit)


def test_invalid_owner_and_excessive_mappings_are_reported_without_loading_them():
    with closing(sqlite3.connect(":memory:")) as connection:
        connection.executescript("""
            CREATE TABLE Hands (id INTEGER PRIMARY KEY, gametypeId INTEGER);
            CREATE TABLE Tourneys (id INTEGER PRIMARY KEY, tourneyTypeId INTEGER);
            CREATE TABLE Gametypes (id INTEGER PRIMARY KEY, siteId INTEGER);
            CREATE TABLE TourneyTypes (id INTEGER PRIMARY KEY, siteId INTEGER);
        """)
        for statement in schema_statements("sqlite"):
            connection.execute(statement)
        connection.executemany(
            "INSERT INTO HandExternalIds VALUES (?,?,?,?,?,?,?,?)",
            (
                (owner, 1, b"native", b"", f"{owner}-{index}".encode(), f"{owner}-{index}".encode(), -1, 0)
                for owner, index in [(0, 0), *((1, i) for i in range(1001))]
            ),
        )
        store = ExternalIdentityStore(connection, "sqlite", read_only=True)
        audit = audit_external_ownership_batch(store, kind="hand", after_owner_id=0, limit=1)
        assert audit.done and audit.mappings_checked == 0
        assert audit.issues == ((0, "invalid_owner_id"), (1, "too_many_mappings"))
