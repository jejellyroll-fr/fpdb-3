"""Shared Study filters must keep native NLHE and PLO4 populations separate."""

import os
from dataclasses import replace
from pathlib import Path

import pytest

from fpdb_3_legacy import stat_editor
from fpdb_3_legacy.analytics_query import run_query
from fpdb_3_legacy.Configuration import Config
from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.GuiStudyDashboard import GuiStudyDashboard
from fpdb_3_legacy.GuiStudyLayouts import default_layout
from fpdb_3_legacy.hand_provenance import SourceDeclaration, SourceKind
from fpdb_3_legacy.Importer import Importer
from fpdb_3_legacy.mixed_game_studies import study_explorer_registry
from fpdb_3_legacy.research_study_layouts import open_layout

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows]
ROOT = Path(__file__).resolve().parents[2]

NLHE = """PokerStars Hand #90000015961: Hold'em No Limit ($1.00/$2.00 USD) - 2026/01/01 12:00:00 ET
Table 'Synthetic NLHE' 3-max Seat #1 is the button
Seat 1: Aster ($100.00 in chips)
Seat 2: Beryl ($100.00 in chips)
Seat 3: Cedar ($100.00 in chips)
Beryl: posts small blind $1.00
Cedar: posts big blind $2.00
*** HOLE CARDS ***
Dealt to Aster [Ah Kh]
Aster: calls $2.00
Beryl: calls $1.00
Cedar: checks
*** FLOP *** [2c 7d 9h]
Beryl: bets $2.00
Cedar: calls $2.00
Aster: calls $2.00
*** TURN *** [2c 7d 9h] [Ts]
Beryl: bets $4.00
Cedar: folds
Aster: folds
Uncalled bet ($4.00) returned to Beryl
Beryl collected $12.00 from pot
*** SUMMARY ***
Total pot $12.00 | Rake $0.00
Board [2c 7d 9h Ts]
Seat 1: Aster folded on the Turn
Seat 2: Beryl collected ($12.00)
Seat 3: Cedar folded on the Turn
"""

PLO = """PokerStars Hand #90000015962: Omaha Pot Limit ($1.00/$2.00 USD) - 2026/01/01 12:01:00 ET
Table 'Synthetic PLO' 3-max Seat #1 is the button
Seat 1: Aster ($100.00 in chips)
Seat 2: Beryl ($100.00 in chips)
Seat 3: Cedar ($100.00 in chips)
Beryl: posts small blind $1.00
Cedar: posts big blind $2.00
*** HOLE CARDS ***
Dealt to Aster [Ah Kh Qd Jc]
Aster: raises $4.00 to $6.00
Beryl: folds
Cedar: calls $4.00
*** FLOP *** [2c 7d 9h]
Cedar: checks
Aster: bets $6.00
Cedar: calls $6.00
*** TURN *** [2c 7d 9h] [Ts]
Cedar: bets $10.00
Aster: folds
Uncalled bet ($10.00) returned to Cedar
Cedar collected $25.00 from pot
*** SUMMARY ***
Total pot $25.00 | Rake $0.00
Board [2c 7d 9h Ts]
Seat 1: Aster folded on the Turn
Seat 2: Beryl folded before Flop
Seat 3: Cedar collected ($25.00)
"""


def _wait_panel(qtbot, dashboard, panel):
    dashboard.model.set_active_panel(panel)
    dashboard._load_active_panel()
    fingerprint = dashboard.model.fingerprint(panel)
    qtbot.waitUntil(lambda: fingerprint in dashboard._results, timeout=30000)


def _check_overview(dashboard, db, expected):
    table = dashboard._pages["overview"][1]
    headers = [table.horizontalHeaderItem(i).text() for i in range(table.columnCount())]
    for side, hero in (("Hero", True), ("Field", False)):
        query = dashboard.model.side_query("overview", hero)
        result = run_query(db, query)
        assert (result.total_actions, result.total_opportunities) == expected[side]
        index = next(i for i in range(table.rowCount()) if table.item(i, headers.index("Population")).text() == side)
        assert table.item(index, headers.index("Decisions")).text() == str(result.total_opportunities)
        assert table.item(index, headers.index("Actions")).text() == str(result.total_actions)


def _capture(dashboard, size, game, panel):
    if folder := os.environ.get("FPDB_STUDY_CAPTURE_DIR"):
        assert dashboard.grab().save(str(Path(folder) / f"{size[0]}-{game}-{panel}.png"))


@pytest.mark.parametrize("size", [(1100, 760), (640, 700)])
def test_linked_filters_on_native_mixed_populations(qtbot, tmp_path, size):
    config = Config(file=str(ROOT / "HUD_config.xml.example"))
    db_params = config.get_db_parameters()
    config.get_db_parameters = lambda: db_params
    config.get_db_parameters().update({"db-backend": Database.SQLITE, "db-server": "sqlite", "db-path": "",
                                       "db-name": str(tmp_path / "study.db"),
                                       "db-databaseName": str(tmp_path / "study.db")})
    db = Database(config)
    db.recreate_tables()
    importer = Importer(None, {"testData": False, "threads": 1}, config, sql=None)
    importer.database.disconnect()
    importer.database = db
    importer.setCallHud(False)
    dashboard = None
    try:
        source = tmp_path / "synthetic.txt"
        source.write_text(NLHE + "\n" + PLO, encoding="utf-8")
        importer.addImportFile(str(source), "PokerStars",
                               source_declaration=SourceDeclaration("PokerStars.COM", SourceKind.NATIVE))
        assert importer.runImport()[0] == 2
        packs = tmp_path / "packs"
        stat_editor.save_draft({
            "name": "synthetic", "metric": "frequency", "filters": {"street": "flop"},
            "numerator": {"action_taken": "bets"},
            "display": {"label": "Synthetic flop bets", "format": "percentage"},
        }, "flop-bets", packs)
        registry = study_explorer_registry(packs_dir=packs)
        layout = replace(default_layout(registry, "stat-user.editor.flop-bets.stat", "Synthetic"),
                         comparison="hero_vs_field")
        dashboard = GuiStudyDashboard(db=db, model=open_layout(layout, registry), layout_registry=registry)
        qtbot.addWidget(dashboard)
        dashboard.resize(*size)
        dashboard.show()
        for game, expected in (("holdem", {"Hero": (0, 1), "Field": (1, 2)}),
                               ("omahahi", {"Hero": (1, 1), "Field": (0, 2)})):
            dashboard.add_cross_filter("game", game)
            for panel in ("overview", "hands"):
                _wait_panel(qtbot, dashboard, panel)
                assert dashboard.model.panel_query(panel).filters["game"] == game
                assert dashboard.model.drill_context(panel).query.filters["game"] == game
                if panel == "overview":
                    _check_overview(dashboard, db, expected)
                _capture(dashboard, size, game, panel)
            dashboard.remove_cross_filter("game")
        assert all("game" not in dashboard.model.panel_query(panel).filters
                   for panel in ("overview", "hands"))
    finally:
        if dashboard is not None:
            dashboard.shutdown_workers()
        importer.database = None
        importer.close()
        db.disconnect()
