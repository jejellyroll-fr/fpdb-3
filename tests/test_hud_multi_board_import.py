"""The HUD board reader consumes the runs already written by hand import."""

from pathlib import Path

import pytest

from fpdb_3_legacy import Card
from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.Importer import Importer
from tests.helpers import analytics_golden as golden

REPO = Path(__file__).resolve().parent.parent
MULTI_BOARD_HANDS = [
    (
        "regression-test-files/cash/KingsClub/Flop/5-Card-PLO8-USD-11-22-202010.txt",
        [
            ["2h", "5s", "Qd", "8c", "Th"],
            ["2h", "5s", "Qd", "5d", "3h"],
        ],
    ),
    (
        "regression-test-files/cash/Stars/Flop/PLO-6max-USD-200-400-201505.rit.leaves.table.txt",
        [
            ["9c", "6d", "Td", "Kh", "6h"],
            ["2d", "6c", "7h", "Qh", "8d"],
        ],
    ),
]


@pytest.fixture(scope="module")
def imported_multi_board_database(tmp_path_factory):
    config = golden.build_config(tmp_path_factory.mktemp("hud-multi-board"))
    Database(config).recreate_tables()
    importer = Importer(caller=None, settings={"testData": False, "threads": 1}, config=config, sql=None)
    importer.database = Database(config)
    importer.setCallHud(True)
    for relative, _expected in MULTI_BOARD_HANDS:
        importer.addImportFile(str(REPO / relative), "auto")
    stored, *_rest = importer.runImport()
    assert stored == len(MULTI_BOARD_HANDS)
    importer.close()

    database = Database(config)
    yield database
    database.disconnect()


@pytest.mark.parametrize("index, fixture, expected", [(i, *case) for i, case in enumerate(MULTI_BOARD_HANDS)])
def test_imported_runouts_are_returned_as_ordered_boards(
    imported_multi_board_database,
    index,
    fixture,
    expected,
) -> None:
    database = imported_multi_board_database
    cursor = database.connection.cursor()
    cursor.execute("SELECT id FROM Hands ORDER BY id")
    hand_ids = [row[0] for row in cursor.fetchall()]
    assert len(hand_ids) == len(MULTI_BOARD_HANDS), fixture
    hand_id = hand_ids[index]

    boards = database.get_board_cards(hand_id)
    decoded = [[Card.valueSuitFromCard(card or 0) for card in board[1:]] for board in boards]

    assert decoded == expected
    assert database.get_board_cards_many([str(hand_id)])[str(hand_id)] == boards
