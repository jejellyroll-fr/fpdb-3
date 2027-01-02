"""Compare cash and tournament review controls with synthetic hands only."""

import os
from pathlib import Path

import pytest
from PySide6.QtCore import Qt

from fpdb_3_legacy.GuiHandViewer import GuiHandViewer
from fpdb_3_legacy.GuiTourHandViewer import TourHandViewer
from fpdb_3_legacy.hand_bookmarks import REVIEW_REVIEWED, HandBookmarkRepository
from fpdb_3_legacy.hand_review_filter import FILTER_REVIEWED
from tests.test_stars_room_boundaries_2163 import history

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows]


def _capture(view, name, qtbot):
    output = os.environ.get("FPDB_976_QA_OUTPUT")
    if output:
        directory = Path(output)
        directory.mkdir(parents=True, exist_ok=True)
        qtbot.wait(100)
        assert view.grab().save(str(directory / f"{name}.png"))


def _tournament_history(number):
    source = history("PokerStars", number).replace("$10.00 in chips", "2000 in chips")
    source = source.replace("$0.05", "10").replace("$0.10", "20")
    return source.replace("Hold'em No Limit (10/20 USD) -",
                          "Tournament #987654321, $5.50+$0.50 USD Hold'em No Limit - Level I (10/20) -")


def test_cash_and_tournament_review_controls_share_annotations(
    qtbot, tmp_path, legacy_config, fresh_db, importer, monkeypatch,
):
    cash = tmp_path / "cash.txt"
    tour = tmp_path / "tournament.txt"
    cash.write_text("\n".join(history("PokerStars", n) for n in (91001, 91002)))
    tour.write_text("\n".join(_tournament_history(n) for n in (91003, 91004)))
    importer.setCallHud(False)
    assert importer.addImportFile(str(cash))
    assert importer.addImportFile(str(tour))
    assert importer.runImport()[0] == 4
    cursor = fresh_db.get_cursor()
    cursor.execute("SELECT id, tourneyId FROM Hands ORDER BY id")
    rows = cursor.fetchall()
    cursor.close()
    cash_ids = [hand for hand, tourney in rows if tourney is None]
    tour_ids = [hand for hand, tourney in rows if tourney is not None]
    assert len(cash_ids) == len(tour_ids) == 2
    repo = HandBookmarkRepository(fresh_db)
    for hand in (cash_ids[0], tour_ids[0]):
        repo.mark(hand)
        repo.set_note_and_status(hand, "Synthetic note", REVIEW_REVIEWED)
        repo.set_tags(hand, ["Study"])

    cash_view = GuiHandViewer(legacy_config, fresh_db.sql, None)
    tour_view = TourHandViewer(legacy_config, fresh_db.sql, None)
    for view in (cash_view, tour_view):
        qtbot.addWidget(view)
        view.resize(1280, 720)
        view.show()
        monkeypatch.setattr(view.filters, "getDates", lambda: ("2000-01-01", "2100-01-01"))
        monkeypatch.setattr(view.filters, "get_hero_for_site", lambda *_: "Aster")
    assert cash_view.reload_hands(cash_ids)
    assert tour_view.reload_hands(tour_ids)
    for name, view in (("cash", cash_view), ("tournament", tour_view)):
        assert not view.view.isColumnHidden(view.colnum["Annotations"])
        header = view.view.horizontalHeader()
        if name == "tournament":
            assert header.visualIndex(view.colnum["Annotations"]) < header.visualIndex(view.colnum["Pos"])
        assert view.model.rowCount() == 2
        view.view.selectRow(0)
        _capture(view, f"{name}-all", qtbot)
        view.review_bar.buttons[FILTER_REVIEWED].click()
        qtbot.waitUntil(lambda view=view: view.model.rowCount() == 1)
        item = view.model.item(0, view.colnum["Annotations"])
        assert "Study" in (item.data(Qt.ItemDataRole.AccessibleTextRole) or "")
        view.resize(900, 600)
        _capture(view, f"{name}-reviewed-compact", qtbot)
