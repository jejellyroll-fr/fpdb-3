"""Compare Research and custom HUD projections for the same labelled decision."""

from hashlib import sha256

import pytest

from fpdb_3_legacy.analytics_definitions import DefinitionRegistry, parse_definition
from fpdb_3_legacy.analytics_query import Query, run_decision_ids, run_query
from fpdb_3_legacy.Hand import hand_factory
from fpdb_3_legacy.hud_analytics_stats import (
    STATE_NO_DATA,
    STATE_OK,
    AnalyticsStatBinding,
    AnalyticsStatProvider,
    PlayerScope,
)
from tests.helpers.declared_history import add_declared_fixture
from tests.test_decision_source_pilots_1456 import PILOTS, ROOT
from tests.test_facing_price_research_pilots_1456 import pilot_db


@pytest.mark.parametrize("pilot,street,action,response", [
    (PILOTS[0], "river", 17, "calls"),
    (PILOTS[1], "river", 17, "folds"),
    (PILOTS[2], "fourth", 8, "calls"),
], ids=("NLHE", "PLO4", "STUD"))
def test_price_projections_agree_before_and_after_rebuild(pilot_db, legacy_config, pilot, street, action, response):
    from fpdb_3_legacy.Importer import Importer
    from fpdb_3_legacy.player_situations import decision_contexts

    source = ROOT / pilot.path
    assert sha256(source.read_bytes().replace(b"\r\n", b"\n")).hexdigest() == pilot.digest
    actor, _seat, _street, _action, _bettor, price = next(d for d in pilot.decisions if d[3] == action)
    pilot_db.recreate_tables()
    importer = Importer(None, {"testData": False, "threads": 1}, legacy_config)
    importer.database.disconnect()
    importer.database = pilot_db
    try:
        assert add_declared_fixture(importer, source, "PokerStars", "PokerStars.COM")
        assert importer.runImport()[0] == 1
    finally:
        importer.database = None
        importer.close()
    cursor = pilot_db.get_cursor()
    cursor.execute("SELECT id FROM Hands")
    ((hand_id,),) = cursor.fetchall()
    registry = DefinitionRegistry()
    registry.add(parse_definition({
        "name": "price_probe", "metric": "frequency", "format": "percentage",
        "filters": {"street": street, "to_call": [price, price]},
        "numerator": {"action_taken": response},
    }))
    binding = AnalyticsStatBinding("price_probe", "price_probe")
    scope = PlayerScope(site="PokerStars.COM", alias=actor)
    query = Query("frequency", filters={"player": actor, "street": street, "to_call": (price, price)},
                  numerator={"action_taken": response})

    def check_projection():
        assert run_decision_ids(pilot_db, query) == [(hand_id, actor, action)]
        result = run_query(pilot_db, query)
        assert (result.total_opportunities, result.total_actions) == (1, 1)
        value = AnalyticsStatProvider(registry, use_aggregate_cache=False).compute(pilot_db, binding, scope)
        assert (value.state, value.sample, value.numerator, value.raw) == (STATE_OK, 1, 1, 100.0)
        hand = hand_factory(hand_id, legacy_config, pilot_db)
        hand.assembleHand()
        context = next(c for c in decision_contexts(hand) if c.player_id == actor and c.action_no == action)
        assert context.to_call == price

    try:
        check_projection()
        for table in ("HudCache", "PositionsCache"):
            pilot_db.rebuild_cache(None, None, table)
        check_projection()
        mark = "?" if pilot_db.backend == 4 else "%s"
        cursor.execute("UPDATE HandsActions SET toCall=0 WHERE handId=? AND actionNo=?".replace("?", mark),
                       (hand_id, action))
        assert cursor.rowcount == 1
        assert run_decision_ids(pilot_db, query) == []
        value = AnalyticsStatProvider(registry, use_aggregate_cache=False).compute(pilot_db, binding, scope)
        assert value.state == STATE_NO_DATA
    finally:
        pilot_db.rollback()
        cursor.close()
    check_projection()


__all__ = ['pilot_db']
