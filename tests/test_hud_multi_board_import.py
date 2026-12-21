"""The HUD board reader consumes the runs already written by hand import."""

from pathlib import Path
from types import SimpleNamespace

import pytest

from fpdb_3_legacy import Card
from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.hud_read_service import HudReadService
from fpdb_3_legacy.Importer import Importer
from tests.helpers import analytics_golden as golden

REPO = Path(__file__).resolve().parent.parent
MULTI_BOARD_HANDS = [
    (
        "regression-test-files/cash/KingsClub/Flop/5-Card-PLO8-USD-11-22-202010.txt",
        37580598,
        [
            ["2h", "5s", "Qd", "8c", "Th"],
            ["2h", "5s", "Qd", "5d", "3h"],
        ],
    ),
    (
        "regression-test-files/cash/Stars/Flop/PLO-6max-USD-200-400-201505.rit.leaves.table.txt",
        134782498345,
        [
            ["9c", "6d", "Td", "Kh", "6h"],
            ["2d", "6c", "7h", "Qh", "8d"],
        ],
    ),
]
SINGLE_BOARD_CONTROLS = [
    (
        "regression-test-files/cash/Stars/Flop/PLO5-Hi-Lo-USD-0.10-0.25-issue137.txt",
        258721013274,
        "5_omaha8",
        ["Td", "Qd", "5s", "Ad", "5h"],
    ),
    (
        "regression-test-files/cash/Stars/Flop/PLO8-6max-USD-0.01-0.02-200911.txt",
        35874998500,
        "omahahi",
        ["Jd", "5c", "Kc", "4c", "Th"],
    ),
]


@pytest.fixture(scope="module")
def imported_multi_board_database(tmp_path_factory):
    config = golden.build_config(tmp_path_factory.mktemp("hud-multi-board"))
    Database(config).recreate_tables()
    importer = Importer(caller=None, settings={"testData": False, "threads": 1}, config=config, sql=None)
    importer.database = Database(config)
    importer.setCallHud(True)
    all_files = [relative for relative, _site_hand_id, _expected in MULTI_BOARD_HANDS]
    all_files.extend(relative for relative, _site_hand_id, _category, _expected in SINGLE_BOARD_CONTROLS)
    for relative in all_files:
        importer.addImportFile(str(REPO / relative), "auto")
    stored, *_rest = importer.runImport()
    assert stored >= len(all_files)
    importer.close()

    database = Database(config)
    yield database
    database.disconnect()


@pytest.mark.parametrize("fixture, site_hand_id, expected", MULTI_BOARD_HANDS)
def test_imported_runouts_are_returned_as_ordered_boards(
    imported_multi_board_database,
    fixture,
    site_hand_id,
    expected,
) -> None:
    database = imported_multi_board_database
    cursor = database.connection.cursor()
    cursor.execute("SELECT id FROM Hands WHERE siteHandNo = ?", (site_hand_id,))
    row = cursor.fetchone()
    assert row is not None, fixture
    hand_id = row[0]

    boards = database.get_board_cards(hand_id)
    decoded = [[Card.valueSuitFromCard(card or 0) for card in board[1:]] for board in boards]

    assert decoded == expected
    assert database.get_board_cards_many([str(hand_id)])[str(hand_id)] == boards


@pytest.mark.parametrize(
    "fixture, site_hand_id, category, expected",
    SINGLE_BOARD_CONTROLS,
)
def test_single_board_hilo_control_reaches_the_hud_read_path(
    imported_multi_board_database,
    fixture,
    site_hand_id,
    category,
    expected,
) -> None:
    database = imported_multi_board_database
    cursor = database.connection.cursor()
    cursor.execute("SELECT id FROM Hands WHERE siteHandNo = ?", (site_hand_id,))
    row = cursor.fetchone()
    assert row is not None, fixture
    hand_id = row[0]
    service = SimpleNamespace(database=database)

    cards = HudReadService._cards(service, str(hand_id), category)
    boards = HudReadService._boards(service, str(hand_id), category)
    decoded = [Card.valueSuitFromCard(card or 0) for card in cards["common"]]

    assert decoded == expected
    assert boards == []
