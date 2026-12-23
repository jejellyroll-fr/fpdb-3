"""PT4 schema discovery executed against a live PostgreSQL server.

The offline tests feed the discovery canned rows, so they cannot notice what
the catalogs really return. These run the queries for real, in particular under
the SELECT-only role recommended for PT4, whose manifest must match the owner's.

Skipped unless FPDB_TEST_DATABASES names postgresql, like the other live tests.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest

from tests.test_database_backend_integration import _connection, _enabled_backends, _reset_schema
from tools import pt4_schema_discovery as schema

pytestmark = pytest.mark.integration

# Both statistics tables use the same foreign-key name with different actions.
SCHEMA_SQL = """
CREATE TABLE lookup_sites (id_site integer PRIMARY KEY, site_name varchar(40) NOT NULL);
CREATE TABLE player (id_player integer PRIMARY KEY, player_name text);
CREATE TABLE cash_limit (id_limit integer, amt_bb numeric(12, 4), CONSTRAINT bb_positive CHECK (amt_bb > 0));
CREATE TABLE lookup_actions (id_action integer PRIMARY KEY, action text, CONSTRAINT action_unique UNIQUE (action));
CREATE TABLE tourney_blinds (id_blinds integer, amt_bb numeric(12, 4));
CREATE TABLE cash_hand_summary (
    id_hand integer PRIMARY KEY, id_site smallint, hand_no text, date_played timestamp);
CREATE TABLE cash_hand_histories (id_hand integer, history bytea);
CREATE TABLE cash_hand_player_statistics (
    id_hand integer CONSTRAINT shared_fk REFERENCES cash_hand_summary ON DELETE CASCADE, id_player integer,
    id_action_p integer);
CREATE TABLE tourney_summary (id_tourney integer, id_site smallint, tourney_no text, summary text);
CREATE TABLE tourney_hand_summary (id_hand integer PRIMARY KEY, id_site smallint, id_tourney integer);
CREATE TABLE tourney_hand_histories (id_hand integer, history text);
CREATE TABLE tourney_hand_player_statistics (
    id_hand integer CONSTRAINT shared_fk REFERENCES tourney_hand_summary ON DELETE SET NULL, id_player integer,
    id_action_p integer);
"""


@pytest.fixture
def manifests() -> Iterator[dict[str, dict[str, Any]]]:
    """Return the manifests seen by the owner and by a SELECT-only role."""
    if "postgresql" not in _enabled_backends():
        pytest.skip("live postgresql service not requested")
    psycopg = pytest.importorskip("psycopg")
    with _connection("postgresql") as connection:
        _reset_schema(connection, "postgresql")
        info = connection.info
        dsn, password = info.dsn, info.password
    with psycopg.connect(dsn, password=password, autocommit=True) as conn:
        conn.execute("DROP ROLE IF EXISTS fpdb_pt4_reader")
        conn.execute("CREATE ROLE fpdb_pt4_reader NOLOGIN")
        try:
            conn.execute(SCHEMA_SQL)
            conn.execute("GRANT USAGE ON SCHEMA public TO fpdb_pt4_reader")
            conn.execute("GRANT SELECT ON ALL TABLES IN SCHEMA public TO fpdb_pt4_reader")
            conn.execute("SET default_transaction_read_only = on")
            owner = schema.discover_schema(conn)
            conn.execute("SET ROLE fpdb_pt4_reader")
            reader = schema.discover_schema(conn)
            yield {"owner": owner, "reader": reader}
        finally:
            conn.execute("RESET ROLE")
            conn.execute("SET default_transaction_read_only = off")
            conn.execute("DROP OWNED BY fpdb_pt4_reader")
            conn.execute("DROP ROLE fpdb_pt4_reader")
            with _connection("postgresql") as connection:
                _reset_schema(connection, "postgresql")


def test_select_only_role_gets_the_full_inventory(manifests: dict[str, dict[str, Any]]) -> None:
    reader = manifests["reader"]
    assert reader["catalog_inventory_complete"] is True
    assert reader["schema_fingerprint"] == manifests["owner"]["schema_fingerprint"]

    constraints = {(row["table"], row["name"]): row for row in reader["constraints"]}
    assert len(constraints) == len(reader["constraints"])
    assert constraints["cash_limit", "bb_positive"]["type"] == "CHECK"
    assert "amt_bb > " in constraints["cash_limit", "bb_positive"]["definition"]
    assert constraints["lookup_actions", "action_unique"]["type"] == "UNIQUE"
    assert constraints["player", "player_pkey"]["type"] == "PRIMARY KEY"
    assert constraints["player", "player_pkey"]["delete_rule"] is None
    assert constraints["cash_hand_player_statistics", "shared_fk"]["delete_rule"] == "CASCADE"
    assert constraints["tourney_hand_player_statistics", "shared_fk"]["delete_rule"] == "SET NULL"
    assert [row["unique_constraint_name"] for row in reader["referential_constraint_metadata"]] == [
        "cash_hand_summary_pkey",
        "tourney_hand_summary_pkey",
    ]


def test_column_metadata_matches_the_declared_types(manifests: dict[str, dict[str, Any]]) -> None:
    columns = {(row["table"], row["name"]): row for row in manifests["reader"]["columns"]}

    site_name = columns["lookup_sites", "site_name"]
    assert (site_name["data_type"], site_name["character_maximum_length"]) == ("character varying", 40)
    assert site_name["nullable"] is False
    amount = columns["cash_limit", "amt_bb"]
    assert (amount["data_type"], amount["numeric_precision"], amount["numeric_scale"]) == ("numeric", 12, 4)
    assert amount["nullable"] is True
    assert columns["cash_hand_summary", "date_played"]["data_type"] == "timestamp without time zone"
