"""Synthetic report and position denominators for issue 1449."""

import re
from pathlib import Path

from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.hand_provenance import SourceDeclaration, SourceKind, resolve_provenance
from fpdb_3_legacy.Importer import Importer
from fpdb_3_legacy.PokerStarsToFpdb import PokerStars
from fpdb_3_legacy.SQL import Sql
from tests.helpers import analytics_golden as golden
from tests.test_wave2_preflop import _history


def _report_query(template, player_id):
    replacements = {
        "<player_test>": f"({player_id})",
        "<selectgt.bigBlind>": "gt.bigBlind",
        "<hcgametypeId>": "hc.gametypeId",
        "<hgametypeId>": "h.gametypeId",
        "<groupbygt.bigBlind>": ",gt.bigBlind",
        "<gtbigBlind_test>": "",
        "<seats_test>": "between 0 and 100",
        "<datestest>": "between '2000-01-01' and '2099-12-31'",
        "<groupbyseats>": "",
        "<orderbyseats>": "",
    }
    for token, value in replacements.items():
        template = template.replace(token, value)
    assert not re.search(r"<[a-zA-Z][^>]*>", template)
    return template


def test_synthetic_squeeze_reports_before_and_after_rebuild(tmp_path, monkeypatch):
    original = PokerStars.processHand

    def declared_synthetic_hand(self, text):
        hand = original(self, text)
        hand.source_provenance = resolve_provenance(
            text_format="PokerStars", header_room="PokerStars",
            declaration=SourceDeclaration("PokerStars.COM", SourceKind.NATIVE),
        )
        return hand

    monkeypatch.setattr(PokerStars, "processHand", declared_synthetic_hand)
    config = golden.build_config(tmp_path, config_file=Path(__file__).resolve().parents[1] / "HUD_config.xml.example")
    settings = config.get_import_parameters()
    settings["cacheSessions"] = True
    config.get_import_parameters = lambda: settings
    db = Database(config)
    db.recreate_tables()
    try:
        importer = Importer(None, {"testData": False, "threads": 1}, config, sql=None)
        importer.database = db
        importer.setCallHud(False)
        histories = [("0.20", "folds"), ("0.30", "folds"), ("10.00", "folds"), ("0.20", "calls"), ("10.00", "raises")]
        try:
            for index, (stack, action) in enumerate(histories):
                path = tmp_path / f"synthetic-{index}.txt"
                path.write_text(
                    _history(stack, action).replace("990000144901", str(990000144910 + index)), encoding="utf-8"
                )
                importer.addImportFile(str(path), "PokerStars")
            result = importer.runImport()
            assert result[0] == 5 and result[4] == 0, result
        finally:
            importer.database = None
            importer.close()
        cursor = db.get_cursor()
        queries = Sql(db_server="sqlite").query

        def verify():
            for name, position, expected in (("Big", "B", (5, 40.0, 50.0, 50.0)), ("Small", "S", (5, 100.0, 0.0, 0.0))):
                player_id = cursor.execute("SELECT id FROM Players WHERE name=?", (name,)).fetchone()[0]
                row = cursor.execute(
                    "SELECT SUM(n),SUM(street0VPIChance),SUM(street0VPI),SUM(street0AggrChance),"
                    "SUM(street0Aggr),SUM(street0_3BChance),SUM(street0_3BDone),"
                    "SUM(street0_SqueezeChance),SUM(street0_SqueezeDone) "
                    "FROM PositionsCache WHERE playerId=? AND position=? GROUP BY position",
                    (player_id, position),
                ).fetchone()
                assert tuple(row) == ((5, 5, 2, 2, 1, 2, 1, 2, 1) if name == "Big" else (5, 5, 5, 5, 0, 5, 0, 0, 0))
                hud_row = cursor.execute(
                    "SELECT SUM(n),SUM(street0VPIChance),SUM(street0VPI),SUM(street0AggrChance),"
                    "SUM(street0Aggr),SUM(street0_3BChance),SUM(street0_3BDone),"
                    "SUM(street0_SqueezeChance),SUM(street0_SqueezeDone) "
                    "FROM HudCache WHERE playerId=?",
                    (player_id,),
                ).fetchone()
                assert tuple(hud_row) == tuple(row)
                for key in ("playerStats", "playerStatsByPosition"):
                    report = cursor.execute(_report_query(queries[key], player_id))
                    columns = [column[0].lower() for column in report.description]
                    rows = report.fetchall()
                    assert len(rows) == 1
                    values = dict(zip(columns, rows[0], strict=True))
                    assert tuple(float(values[field]) for field in ("n", "vpip", "pfr", "pf3")) == expected
                    if key == "playerStatsByPosition":
                        assert values["plposition"] == {"B": "BB", "S": "SB"}[position]

        verify()
        assert cursor.execute("SELECT sourceResolved, COUNT(*) FROM Hands GROUP BY sourceResolved").fetchall() == [(1, 5)]
        for table in ("HudCache", "PositionsCache"):
            db.rebuild_cache(None, None, table)
        verify()
    finally:
        db.disconnect()
