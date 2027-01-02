"""Exercise tournament review filtering on invented hands and a disposable database."""

from pathlib import Path
from shutil import copyfile

import pytest

from fpdb_3_legacy.Configuration import Config
from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.hand_bookmarks import REVIEW_REVIEWED, HandBookmarkRepository
from fpdb_3_legacy.hand_review_filter import FILTER_FAVORITES, FILTER_REVIEWED, FILTER_TO_REVIEW
from fpdb_3_legacy.Importer import Importer
from tests.test_stars_room_boundaries_2163 import history
from tools.hand_review_certification.harness import close_viewer, create_viewer, no_dialogs, no_empty_state

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows]
ROOT = Path(__file__).resolve().parents[2]


def _import_synthetic_tournament(tmp_path):
    config_path = tmp_path / "HUD_config.xml"
    copyfile(ROOT / "HUD_config.xml.example", config_path)
    config = Config(file=str(config_path))
    params = config.get_db_parameters()
    params.update({"db-server": "sqlite", "db-backend": 4, "db-path": "",
                   "db-databaseName": str(tmp_path / "synthetic.sqlite3")})
    config.get_db_parameters = lambda: params
    db = Database(config)
    db.recreate_tables()
    source = tmp_path / "synthetic.txt"
    source.write_text("\n".join(
        history("PokerStars", number).replace(
            "Hold'em No Limit ($0.05/$0.10 USD) -",
            "Tournament #987654321, $5.50+$0.50 USD Hold'em No Limit - Level I (10/20) -",
        ) for number in range(900001, 900005)
    ), encoding="utf-8")
    importer = Importer(caller=None, settings={"testData": False, "threads": 1}, config=config, sql=None)
    importer.setCallHud(False)
    try:
        assert importer.addImportFile(str(source))
        assert importer.runImport()[0] == 4
    finally:
        importer.close()
    cursor = db.get_cursor()
    try:
        cursor.execute("SELECT id FROM Hands WHERE tourneyId IS NOT NULL ORDER BY siteHandNo")
        ids = [row[0] for row in cursor.fetchall()]
    finally:
        cursor.close()
    assert len(ids) == 4
    return config, db, ids


def test_synthetic_tournament_review_filters_before_paging(tmp_path, qapp):
    config, db, ids = _import_synthetic_tournament(tmp_path)
    bookmarks = HandBookmarkRepository(db)
    for hand_id in ids[:3]:
        bookmarks.mark(hand_id)
    bookmarks.set_review_status(ids[1], REVIEW_REVIEWED)
    bookmarks.set_tags(ids[0], ["Synthetic A", "Synthetic B"])
    bookmarks.set_tags(ids[1], ["Synthetic A"])
    tags = {tag.name: tag.id for tag in bookmarks.list_tags()}
    viewer, module = create_viewer("tournament", config, db, 2)
    try:
        viewer.page_size = 2
        for state, expected in ((FILTER_FAVORITES, set(ids[:3])), (FILTER_REVIEWED, {ids[1]}),
                                (FILTER_TO_REVIEW, {ids[0], ids[2]})):
            viewer.review_filter.edit_state(state)
            viewer.review_filter.edit_tags(())
            viewer.review_filter.apply()
            actual = viewer.get_hand_ids_from_date_range(*viewer.filters.getDates())
            assert len(actual) == len(set(actual)) and set(actual) == expected
        viewer.review_filter.edit_state(FILTER_FAVORITES)
        viewer.review_filter.apply()
        with no_dialogs(module), no_empty_state(module):
            viewer.loadHands(None)
        viewer._sort_page_population(viewer.colnum["HandId"])
        viewer._sort_page_population(viewer.colnum["HandId"])
        assert viewer.all_handids == sorted(ids[:3], reverse=True)
        viewer._show_tourney_page(0)
        assert viewer.displayed_hand_ids() == sorted(ids[:3], reverse=True)[:2]
        viewer._show_tourney_page(1)
        assert viewer.displayed_hand_ids() == sorted(ids[:3], reverse=True)[2:]
        viewer.review_filter.edit_tags((tags["Synthetic A"], tags["Synthetic B"]))
        viewer.review_filter.edit_mode("all")
        viewer.review_filter.apply()
        assert set(viewer.get_hand_ids_from_date_range(*viewer.filters.getDates())) == {ids[0]}
        viewer.review_filter.edit_mode("any")
        viewer.review_filter.apply()
        with no_dialogs(module), no_empty_state(module):
            viewer.loadHands(None)
        viewer._sort_page_population(viewer.colnum["HandId"])
        viewer._sort_page_population(viewer.colnum["HandId"])
        assert set(viewer.all_handids) == set(ids[:2])
        assert set(viewer.displayed_hand_ids()) == set(ids[:2])
        assert len(viewer.hands) <= 2
        assert viewer.annotation_column.annotations[ids[1]].reviewed
    finally:
        close_viewer(viewer, db, qapp)
