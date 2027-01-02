"""Round-trip opaque source tokens without database collation changes."""

import os
import tempfile
from dataclasses import replace
from pathlib import Path

import pytest

from fpdb_3_legacy.external_identity_store import (
    ExternalIdentity,
    ExternalIdentityConflict,
    ExternalIdentityStore,
    schema_statements,
)
from tests.test_external_identity_store_1613 import ENGINES, connection_for


@pytest.mark.parametrize("backend", ENGINES)
def test_opaque_tokens_remain_distinct_and_rollback_preserves_owners(backend):
    with tempfile.TemporaryDirectory(prefix="fpdb-tokens-", dir="/tmp" if os.name == "posix" else None) as temporary, \
            connection_for(backend, Path(temporary)) as (connection, _):
        cursor = connection.cursor()
        try:
            if backend in ("mysql", "mariadb"):
                cursor.execute("CREATE TABLE Hands (id BIGINT UNSIGNED PRIMARY KEY)")
                cursor.execute("CREATE TABLE Tourneys (id INT UNSIGNED PRIMARY KEY)")
            else:
                cursor.execute("CREATE TABLE Hands (id BIGINT PRIMARY KEY)")
                cursor.execute("CREATE TABLE Tourneys (id INTEGER PRIMARY KEY)")
            for statement in schema_statements(backend):
                cursor.execute(statement)
            cursor.execute("INSERT INTO Hands VALUES (1), (2)")
            cursor.execute("INSERT INTO Tourneys VALUES (1), (2)")
            connection.commit()
            store = ExternalIdentityStore(connection, backend)
            tokens = (
                "000000000000000001", "1", "12345678-1234-1234-1234-123456789abc",
                "12345678-1234-1234-1234-123456789abd", "Case", "case", "é", "e\u0301", "α" * 256,
            )
            identities = [ExternalIdentity(kind, 154, "opaque-v1", token)
                          for kind in ("hand", "tournament") for token in tokens]
            for index, identity in enumerate(identities):
                store.bind(identity, index % 2 + 1)
            scoped = replace(identities[0], site_id=155)
            store.bind(scoped, 2)
            store.bind(replace(identities[0], hero_seat=3), 2)
            connection.commit()

            for index, identity in enumerate(identities):
                assert store.lookup_with_provenance(identity) == (index % 2 + 1, False)
                assert identity in store.for_owner(identity.kind, index % 2 + 1)
            assert store.lookup(scoped) == 2
            assert store.lookup(replace(identities[0], hero_seat=3)) == 2
            with pytest.raises(ExternalIdentityConflict, match="different record"):
                store.bind(identities[0], 2)
            with pytest.raises(ExternalIdentityConflict, match="different source token"):
                store.lookup(replace(identities[0], token="different", comparison=identities[0].token))
            pending = replace(identities[0], token="pending")
            store.bind(pending, 1)
            connection.rollback()
            assert store.lookup(pending) is None
            assert store.lookup(identities[0]) == 1
        finally:
            cursor.close()
