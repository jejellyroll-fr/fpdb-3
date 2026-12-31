"""Exercise the synthetic regression hands through a disposable SQLite import."""

import json
import shutil
import sqlite3
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest
from test_fpdb3_parser_regressions import EVERLEAF, STARS, WINNING

from fpdb_3_legacy.analytics_query import Query, run_query
from fpdb_3_legacy.Configuration import Config
from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.Hand import hand_factory
from fpdb_3_legacy.hand_provenance import SourceDeclaration, SourceKind
from fpdb_3_legacy.Importer import Importer


def assert_consumers(reopened, config, hand_id, site, expected, report_expected):
    report = run_query(reopened, Query(metric="total_profit", group_by=("player",)))
    assert {row.group["player"]: row.value for row in report.rows} == report_expected
    restored = hand_factory(hand_id, config, reopened)
    assert restored is not None
    restored.assembleHand()
    assert {name: row["totalProfit"] for name, row in restored.handsplayers.items()} == expected
    from fpdb_3_legacy.GuiReplayer import GuiReplayer
    from fpdb_3_legacy.replay_context import ReplayContexts, replay_handsplayers

    replayer = GuiReplayer.__new__(GuiReplayer)
    replayer._format_hand_info = lambda _hand: ""
    model = GuiReplayer._build_replay_model(replayer, restored)
    contexts = ReplayContexts(restored, model.states, model.steps, replay_handsplayers(restored), None).all()
    assert contexts
    if site == "PokerStars":
        assert [tuple(a[:3]) for a in restored.actions["RIVER"]] == [
            ("Nova", "bets", Decimal("0.40")),
            ("Atlas", "calls", Decimal("0.40")),
        ]


@pytest.mark.parametrize(
    ("site", "history", "expected", "declare_native"),
    [
        ("PokerStars", STARS.replace("Ts] [6s]", "Ts] []"), {"Atlas": -70, "Hero": -5, "Nova": 69}, True),
        ("PokerStars", STARS.replace("Ts] [6s]", "Ts] []"), {"Atlas": -70, "Hero": -5, "Nova": 69}, False),
        (
            "WinningPoker",
            WINNING.replace("Blue straddle", "Blue posts straddle"),
            {"Blue": 14, "Green": 0, "Hero": 0, "Red": -10, "Gold": -5},
            False,
        ),
        ("Everleaf", EVERLEAF, {"Coral": -810, "Hero": 770}, False),
    ],
)
def test_import_duplicate_reopen_and_rebuild(tmp_path, site, history, expected, declare_native):  # noqa: PLR0915
    root = Path(__file__).resolve().parents[1]
    config_path = tmp_path / "config.xml"
    shutil.copyfile(root / "HUD_config.xml.example", config_path)
    config = Config(file=str(config_path))
    # The example has no Everleaf converter entry. Register it only in this
    # disposable test configuration so the real file identifier can use it.
    config.hhcs["Everleaf"] = SimpleNamespace(converter="EverleafToFpdb", summaryImporter=None)
    db_path = tmp_path / "isolated.sqlite3"
    params = config.get_db_parameters().copy()
    params.update(
        {
            "db-backend": Database.SQLITE,
            "db-server": "sqlite",
            "db-databaseName": str(db_path),
            "db-host": "",
            "db-user": "",
            "db-password": "",
        }
    )
    config.get_db_parameters = lambda: params
    schema = Database(config)
    schema.recreate_tables()
    schema.close_connection()
    history_path = tmp_path / ("HH20160510 G9000123.txt" if site == "WinningPoker" else "synthetic.txt")
    history_path.write_text(history, encoding="utf-8")

    def run_import():
        importer = Importer(None, {"testData": False, "threads": 1}, config)
        try:
            declaration = SourceDeclaration("PokerStars.COM", SourceKind.NATIVE) if declare_native else None
            importer.addImportFile(str(history_path), site, source_declaration=declaration)
            return importer.runImport()
        finally:
            importer.close()

    def read_profits():
        with sqlite3.connect(db_path) as connection:
            rows = connection.execute(
                "SELECT p.name, hp.totalProfit FROM HandsPlayers hp JOIN Players p ON p.id=hp.playerId"
            ).fetchall()
            return dict(rows)

    first = run_import()
    assert first[0] == 1, first
    assert read_profits() == expected
    second = run_import()
    assert second[0] == 0
    assert second[1] == 1
    assert read_profits() == expected
    reopened = Database(config)
    try:
        cursor = reopened.get_cursor()
        try:
            if site == "PokerStars":
                cursor.execute("SELECT sourceProvenance, sourceResolved FROM Hands")
                [(record, resolved)] = cursor.fetchall()
                assert bool(resolved) is declare_native
                provenance = json.loads(record)
                assert provenance["reason"] == ("declared" if declare_native else "format_compatibility")
                assert provenance["kind"] == ("native" if declare_native else "unknown")
            cursor.execute("SELECT p.name, hc.totalProfit FROM HudCache hc JOIN Players p ON p.id=hc.playerId")
            expected_cache = {} if site == "PokerStars" and not declare_native else expected
            assert dict(cursor.fetchall()) == expected_cache
            cursor.execute("SELECT id FROM Hands")
            hand_id = cursor.fetchone()[0]
        finally:
            cursor.close()
        reopened.rebuild_cache(None, None, "HudCache")
        cursor = reopened.get_cursor()
        try:
            cursor.execute("SELECT p.name, hc.totalProfit FROM HudCache hc JOIN Players p ON p.id=hc.playerId")
            cache = dict(cursor.fetchall())
        finally:
            cursor.close()
        assert cache == expected_cache
        # Unresolved hands remain available for replay but are excluded from analytics.
        report_expected = {} if site == "PokerStars" and not declare_native else expected
        assert_consumers(reopened, config, hand_id, site, expected, report_expected)
    finally:
        reopened.close_connection()
