"""Check source-labelled facing prices through Research on disposable databases.

These synthetic decisions verify price-based populations, not legal raise rights
or native room policies. Set FPDB_1456_RESEARCH_ENGINES to include SQL servers.
"""

import os
import tempfile
from contextlib import ExitStack
from hashlib import sha256
from pathlib import Path

import pytest

from fpdb_3_legacy.analytics_query import Query, run_decision_ids, run_query
from tests.helpers.declared_history import add_declared_fixture
from tests.test_decision_source_pilots_1456 import PILOTS, ROOT


@pytest.fixture(params=["sqlite", *filter(None, os.environ.get("FPDB_1456_RESEARCH_ENGINES", "").split(","))])
def pilot_db(request, legacy_config):
    from fpdb_3_legacy.Database import Database
    from tools.wave9_database_parity import _server

    with ExitStack() as stack:
        if request.param != "sqlite":
            directory = stack.enter_context(tempfile.TemporaryDirectory(
                prefix="fpdb-price-", dir="/tmp" if os.name == "posix" else None
            ))
            params = stack.enter_context(_server(request.param, Path(directory)))
            legacy_config.get_db_parameters().update(params)
        db = Database(legacy_config)
        stack.callback(db.disconnect)
        yield db


@pytest.mark.parametrize("pilot,street,action,response", [
    (PILOTS[0], "river", 17, "calls"),
    (PILOTS[1], "river", 17, "folds"),
    (PILOTS[2], "fourth", 8, "calls"),
], ids=("NLHE", "PLO4", "STUD"))
def test_facing_price_research_after_independent_imports(pilot_db, legacy_config, pilot, street, action, response):
    from fpdb_3_legacy.Importer import Importer

    source = ROOT / pilot.path
    assert sha256(source.read_bytes().replace(b"\r\n", b"\n")).hexdigest() == pilot.digest
    actor, _seat, _street, _action, _bettor, price = next(d for d in pilot.decisions if d[3] == action)
    query = Query("frequency", filters={"player": actor, "street": street, "to_call": (price, price)},
                  numerator={"action_taken": response})
    for _attempt in range(2):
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
        try:
            cursor.execute("SELECT id FROM Hands")
            ((hand_id,),) = cursor.fetchall()
            result = run_query(pilot_db, query)
            assert (result.total_opportunities, result.total_actions) == (1, 1)
            assert run_decision_ids(pilot_db, query) == [(hand_id, actor, action)]
            # A corrupted price must remove this decision from the population.
            mark = "?" if pilot_db.backend == 4 else "%s"
            cursor.execute("UPDATE HandsActions SET toCall=0 WHERE handId=? AND actionNo=?".replace("?", mark),
                           (hand_id, action))
            assert cursor.rowcount == 1
            assert run_decision_ids(pilot_db, query) == []
            assert run_query(pilot_db, query).total_opportunities == 0
        finally:
            pilot_db.rollback()
            cursor.close()
