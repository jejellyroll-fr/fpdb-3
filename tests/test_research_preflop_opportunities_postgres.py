"""SQLite/PostgreSQL/MySQL parity of the preflop opportunity selection (#1280).

Mirrors the longitudinal parity test (#1062): the same synthetic corpus is
seeded on a throwaway SQLite and on a live server, and the candidate-hand
query -- the engine's own drill-down SQL -- must return the same hand ids on
every backend, with the same coverage counts once the same hands are reviewed.

Marked ``integration`` and skipping unless ``FPDB_TEST_DATABASES`` names the
backend, exactly like the other live tests: the skip is on the *request*, never
on the connection. Verified locally against a throwaway PostgreSQL when one is
available; the default run skips, as the other live tests do.

The review pipeline itself is backend-agnostic once a hand is loaded (the
builder is pure), so the live comparison injects a loader returning the same
synthetic hands on both sides: what the comparison proves is that the candidate
query, the coverage counts and the document assembly mean the same thing on
every backend. The default hand_factory read-back path is exercised end-to-end
on SQLite in tests/test_research_preflop_opportunities.py.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import pytest

from fpdb_3_legacy.analytics_query import Query, run_hand_ids
from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.research_export_manifest import canonical_json
from fpdb_3_legacy.research_preflop_opportunities import (
    OpportunityScope,
    build_opportunities_export,
    select_opportunities,
    select_opportunity_page,
)
from fpdb_3_legacy.SQL import Sql
from tests.helpers import analytics_golden as golden
from tests.test_database_backend_integration import (
    _connection,
    _create_schema,
    _enabled_backends,
    _LiveDatabase,
)
from tests.test_research_longitudinal import seed_longitudinal_corpus

pytestmark = pytest.mark.integration

#: The analytics tables the engine's metric sources join that the generic
#: live-schema list does not create -- the same list the longitudinal parity
#: test needs for its metric.
EXTRA_SCHEMA_KEYS = (
    "createHandsSituationsTable",
    "createHandStatesTable",
    "createBoardFeaturesTable",
    "createActionBubbleFactorsTable",
)


class _LiveQueryDatabase(_LiveDatabase):
    """A live connection as the engine's ``db``: a cursor, a backend, its catalogue."""

    def __init__(self, connection: Any, backend: str) -> None:
        super().__init__(connection, backend)
        self.sql = Sql(db_server=backend)


def _skip_unrequested(backend: str) -> None:
    """Skip only when the run did not ask for this backend."""
    if backend not in _enabled_backends():
        pytest.skip(f"live {backend} service not requested (FPDB_TEST_DATABASES)")


@contextmanager
def _seeded_live_database(backend: str) -> Iterator[_LiveQueryDatabase]:
    """An empty schema on the live server, holding the shared synthetic corpus."""
    with _connection(backend) as connection:
        _create_schema(connection, backend)
        sql = Sql(db_server=backend)
        with connection.cursor() as cursor:
            for key in EXTRA_SCHEMA_KEYS:
                cursor.execute(sql.query[key])
        connection.commit()
        with connection.cursor() as cursor:
            seed_longitudinal_corpus(cursor, "%s")
        connection.commit()
        yield _LiveQueryDatabase(connection, backend)
        connection.rollback()


def _sqlite_database(tmp_path: Any) -> Database:
    """A throwaway SQLite holding the same corpus."""
    config = golden.build_config(tmp_path)
    database = Database(config)
    database.recreate_tables()
    seed_longitudinal_corpus(database.get_cursor(), "?")
    database.commit()
    return database


def _hu_nl_hand(hand_id: int) -> SimpleNamespace:
    """One synthetic heads-up NL hand, keyed by the seeded hand id."""
    return SimpleNamespace(
        gametype={"category": "holdem", "limitType": "nl", "type": "ring", "currency": "USD"},
        hero="P2",
        sb="0.5",
        bb="1",
        sitout=set(),
        players=[[1, "P1", "100", None, None], [2, "P2", "100", None, None]],
        buttonpos=None,
        actions={
            "BLINDSANTES": [("P1", "small blind", Decimal("0.5"), False), ("P2", "big blind", Decimal("1"), False)],
            "PREFLOP": [("P1", "raises", Decimal("1.5"), Decimal("2"), None, False), ("P2", "calls", Decimal("1"))],
        },
        handid=f"PARITY{hand_id}",
        sitename="Fixture",
        tablename="Fixture Table",
        startTime=None,
        join_holecards=lambda player, asList=True: ["Ah", "Kd"] if player == "P2" else [],
    )


#: The seeded corpus is heads-up hold'em, so the parity scope names it.
PARITY_SCOPE = OpportunityScope(game="NL", table_size=2)
SEEDED_HAND_IDS = list(range(1, 18))


def _loader(hand_id: int) -> SimpleNamespace:
    return _hu_nl_hand(hand_id)


def _page_counts(db, filters):
    after = 0
    counts = []
    while True:
        page = select_opportunity_page(db, filters, after=after, limit=4, scope=PARITY_SCOPE, load_hand=_loader)
        counts.append((page.selection.coverage.as_dict(), page.next_after))
        if page.next_after is None:
            return counts
        assert page.next_after > after
        after = page.next_after


@pytest.mark.parametrize("backend", ["postgresql", "mysql"])
def test_the_candidate_query_and_coverage_mean_the_same_on_both_backends(backend: str, tmp_path: Any) -> None:
    _skip_unrequested(backend)
    sqlite_db = _sqlite_database(tmp_path)
    filters = {"game": ["holdem"]}
    dated = {"date_from": datetime(2026, 3, 2)}

    sqlite_ids = run_hand_ids(sqlite_db, Query(metric="opportunities", filters=filters))
    sqlite_dated = run_hand_ids(sqlite_db, Query(metric="opportunities", filters=dated))
    sqlite_selection = select_opportunities(sqlite_db, filters, scope=PARITY_SCOPE, load_hand=_loader)
    sqlite_export = build_opportunities_export(sqlite_db, filters, scope=PARITY_SCOPE, load_hand=_loader)
    sqlite_pages = _page_counts(sqlite_db, filters)

    with _seeded_live_database(backend) as live:
        live_ids = run_hand_ids(live, Query(metric="opportunities", filters=filters))
        live_dated = run_hand_ids(live, Query(metric="opportunities", filters=dated))
        live_selection = select_opportunities(live, filters, scope=PARITY_SCOPE, load_hand=_loader)
        live_export = build_opportunities_export(live, filters, scope=PARITY_SCOPE, load_hand=_loader)
        live_pages = _page_counts(live, filters)

    # The engine's drill-down SQL returns the same hands on both backends,
    # with and without a bound date parameter.
    assert live_ids == sqlite_ids == SEEDED_HAND_IDS
    assert live_dated == sqlite_dated
    assert live_dated != sqlite_ids  # the date bound actually bound something
    assert live_pages == sqlite_pages
    assert sum(counts["candidate_hands"] for counts, _cursor in live_pages) == len(SEEDED_HAND_IDS)
    # The coverage counts and the assembled document agree field for field.
    assert live_selection.coverage.as_dict() == sqlite_selection.coverage.as_dict()
    assert live_selection.coverage.candidate_hands == len(SEEDED_HAND_IDS)
    assert live_selection.coverage.eligible_hands == len(SEEDED_HAND_IDS)
    assert dict(live_selection.coverage.exclusions).get("spot_not_matched") == len(SEEDED_HAND_IDS)
    assert canonical_json(live_export.document) == canonical_json(sqlite_export.document)
    assert live_export.hash == sqlite_export.hash
