"""Run native Stud completion controls on isolated SQL servers."""

import os
import tempfile
from decimal import Decimal
from pathlib import Path

import pytest

from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.Hand import hand_factory
from fpdb_3_legacy.Importer import Importer
from tests.test_stud_completion_reload_1616 import CASES, _check_completion_reload, _timeline

ENGINES = list(filter(None, os.environ.get("FPDB_STUD_COMPLETION_ENGINES", "").split(",")))
STUD8 = Path(__file__).resolve().parents[1] / (
    "regression-test-files/cash/Stars/Stud/7-StudHL-USD-400-800-201701.3bet.fix.txt"
)
BACKEND_CASES = [*CASES, (str(STUD8), Decimal("400"), Decimal("120"), [True, False, False, False])]


def test_stud8_native_completion_then_raises_on_sqlite(importer, fresh_db):
    _check_completion_reload(importer, fresh_db, str(STUD8), Decimal("400"), Decimal("120"), BACKEND_CASES[-1][-1])
    _check_after_rebuild(fresh_db, Decimal("400"), Decimal("120"))


def _check_after_rebuild(db, small, bring_in):
    cursor = db.get_cursor()
    cursor.execute("SELECT id FROM Hands")
    (hand_id,) = cursor.fetchone()
    before = hand_factory(hand_id, db.config, db)
    before.stats.getStats(before)
    expected = _timeline(before, small, bring_in)
    db.rebuild_cache(None, None, "HudCache")
    after = hand_factory(hand_id, db.config, db)
    after.stats.getStats(after)
    assert _timeline(after, small, bring_in) == expected


def test_stud8_native_third_street_prices():
    from fpdb_3_legacy.Configuration import Config
    from fpdb_3_legacy.PokerStarsToFpdb import PokerStars

    hand = PokerStars(config=Config(file="HUD_config.xml.example"), in_path="synthetic", autostart=False).processHand(
        STUD8.read_text(encoding="utf-8")
    )
    decisions = [d for (street, _), d in _timeline(hand, Decimal("400"), Decimal("120")).items() if street == 0]
    assert [(d.player, d.live_price, d.can_complete, d.full_raises) for d in decisions] == [
        ("Hero", Decimal("120"), True, 0),
        ("Player0", Decimal("400"), False, 0),
        ("Hero", Decimal("800"), False, 1),
        ("Player0", Decimal("1200"), False, 2),
    ]


@pytest.mark.integration
@pytest.mark.parametrize("backend", ENGINES)
@pytest.mark.parametrize(("fixture", "small", "bring_in", "expected"), BACKEND_CASES)
def test_stud_completion_on_disposable_server(tmp_path, legacy_config, backend, fixture, small, bring_in, expected):
    from tools.wave9_database_parity import _server

    # Short socket paths are required on macOS and Linux.
    with tempfile.TemporaryDirectory(prefix="fpdb-stud-", dir="/tmp" if os.name == "posix" else None) as temporary:
        with _server(backend, Path(temporary), os.environ.get("FPDB_STUD_MYSQL_BINARY")) as params:
            legacy_config.get_db_parameters().update(params)
            db = Database(legacy_config)
            importer = None
            try:
                db.recreate_tables()
                importer = Importer(None, {"testData": False, "threads": 1}, legacy_config, sql=None)
                importer.database.disconnect()
                importer.database = db
                importer.setCallHud(False)
                _check_completion_reload(importer, db, fixture, small, bring_in, expected)
                _check_after_rebuild(db, small, bring_in)
            finally:
                if importer is not None:
                    importer.database = None
                    importer.close()
                db.disconnect()
