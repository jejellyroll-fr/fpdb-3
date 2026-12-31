"""Render source-labelled Omaha decisions in both native HUD cell styles."""

from pathlib import Path
from types import SimpleNamespace

import pytest

from fpdb_3_legacy.Aux_Classic_Hud import ClassicStat
from fpdb_3_legacy.Aux_Hud import SimpleLabel, SimpleStat
from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.hand_provenance import SourceDeclaration, SourceKind
from fpdb_3_legacy.Importer import Importer
from tests.helpers.analytics_golden import build_config

pytestmark = pytest.mark.qt


@pytest.mark.parametrize("cell_type", [SimpleStat, ClassicStat])
def test_native_rfi_labels_follow_source_and_cache(tmp_path, qtbot, cell_type):
    source = Path(__file__).resolve().parents[1] / "fixtures/analytics/plo/01_plo_rfi_open.txt"
    config = build_config(tmp_path, config_file="HUD_config.xml.example")
    db = Database(config)
    db.recreate_tables()
    db.close_connection()
    importer = Importer(None, {"testData": False, "threads": 1}, config)
    try:
        importer.addImportFile(
            str(source), "PokerStars", source_declaration=SourceDeclaration("PokerStars.COM", SourceKind.NATIVE)
        )
        assert importer.runImport()[0] == 1
    finally:
        importer.close()

    aw = SimpleNamespace(
        aw_class_label=SimpleLabel,
        aux_params={"font": "Arial", "font_size": 10, "fgcolor": "#000000", "bgcolor": "#FFFFFF"},
        params={"fgcolor": "#000000"},
        hud=SimpleNamespace(hand_instance=None, supported_games_parameters=None),
    )
    cell = cell_type("rfi_total", "common", "popup", aw)
    qtbot.addWidget(cell.lab)
    db = Database(config)
    try:
        [(hand_id,)] = db.connection.execute("SELECT id FROM Hands").fetchall()
        players = dict(db.connection.execute("SELECT name, id FROM Players"))
        # Frank and Anna fold before Boris opens. Cara acts after the open.
        for rebuilt in (False, True):
            if rebuilt:
                db.rebuild_cache(None, None, "HudCache")
            for stats in (db.get_stats_from_hand(hand_id), db.get_stats_from_hands([hand_id])[hand_id]):
                for name, label in (("Boris", "100.0"), ("Anna", "0.0"), ("Cara", "-")):
                    cell.update(players[name], stats)
                    assert cell.lab.text() == label

        # A success without an opportunity must display unavailable, even
        # after a previous valid value was painted on the same widget.
        db.connection.execute(
            "UPDATE HandsPlayers SET raisedFirstIn=1 WHERE handId=? AND playerId=?",
            (hand_id, players["Cara"]),
        )
        db.connection.commit()
        db.rebuild_cache(None, None, "HudCache")
        cell.update(players["Cara"], db.get_stats_from_hand(hand_id))
        assert cell.lab.text() == "NA"
    finally:
        db.close_connection()
