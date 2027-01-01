"""Verify a custom facing-price HUD definition against labelled source decisions.

The definitions are synthetic controls, not shipped HUD stats or legal-raise
certifications. FPDB_1456_HUD_ENGINES enables disposable SQL servers.
"""

import os
import tempfile
from contextlib import ExitStack
from hashlib import sha256
from pathlib import Path

import pytest

from fpdb_3_legacy.analytics_definitions import DefinitionRegistry, parse_definition
from fpdb_3_legacy.hud_analytics_stats import (
    STATE_NO_DATA,
    STATE_OK,
    AnalyticsStatBinding,
    AnalyticsStatProvider,
    PlayerScope,
)
from tests.helpers.declared_history import add_declared_fixture
from tests.test_decision_source_pilots_1456 import PILOTS, ROOT


@pytest.mark.parametrize("backend", ["sqlite", *filter(None, os.environ.get("FPDB_1456_HUD_ENGINES", "").split(","))])
@pytest.mark.parametrize("pilot,street,action,response", [
    (PILOTS[0], "river", 17, "calls"),
    (PILOTS[1], "river", 17, "folds"),
    (PILOTS[2], "fourth", 8, "calls"),
], ids=("NLHE", "PLO4", "STUD"))
def test_facing_price_hud_matches_source_after_reload(legacy_config, backend, pilot, street, action, response):
    from fpdb_3_legacy.Database import Database
    from fpdb_3_legacy.Importer import Importer
    from tools.wave9_database_parity import _server

    source = ROOT / pilot.path
    assert sha256(source.read_bytes().replace(b"\r\n", b"\n")).hexdigest() == pilot.digest
    actor, _seat, _street, _action, _bettor, price = next(d for d in pilot.decisions if d[3] == action)
    registry = DefinitionRegistry()
    registry.add(parse_definition({
        "name": "pilot_facing_price", "metric": "frequency", "format": "percentage",
        "filters": {"street": street, "to_call": [price, price]},
        "numerator": {"action_taken": response},
    }))
    binding = AnalyticsStatBinding("pilot_facing_price", "pilot_facing_price")
    scope = PlayerScope(site="PokerStars.COM", alias=actor)
    with ExitStack() as stack:
        if backend != "sqlite":
            directory = stack.enter_context(tempfile.TemporaryDirectory(
                prefix="fpdb-hud-price-", dir="/tmp" if os.name == "posix" else None
            ))
            legacy_config.get_db_parameters().update(stack.enter_context(_server(backend, Path(directory))))
        db = Database(legacy_config)
        stack.callback(db.disconnect)
        db.recreate_tables()
        importer = Importer(None, {"testData": False, "threads": 1}, legacy_config)
        importer.database.disconnect()
        importer.database = db
        try:
            assert add_declared_fixture(importer, source, "PokerStars", "PokerStars.COM")
            assert importer.runImport()[0] == 1
        finally:
            importer.database = None
            importer.close()
        db.commit()
        fresh = Database(legacy_config)
        stack.callback(fresh.disconnect)
        provider = AnalyticsStatProvider(registry, use_aggregate_cache=False)
        value = provider.compute(fresh, binding, scope)
        assert (value.state, value.sample, value.numerator, value.raw) == (STATE_OK, 1, 1, 100.0)
        assert provider.compute(fresh, binding, scope) == value
        assert provider.counters.queries == 1 and provider.counters.cache_hits == 1
        assert provider.compute(fresh, binding, PlayerScope(site="PokerStars.FR", alias=actor)).state == STATE_NO_DATA
        cursor = fresh.get_cursor()
        try:
            mark = "?" if fresh.backend == 4 else "%s"
            cursor.execute("UPDATE HandsActions SET toCall=0 WHERE actionNo=?".replace("?", mark), (action,))
            assert cursor.rowcount == 1
            refreshed = AnalyticsStatProvider(registry, use_aggregate_cache=False).compute(fresh, binding, scope)
            assert refreshed.state == STATE_NO_DATA
        finally:
            fresh.rollback()
            cursor.close()
