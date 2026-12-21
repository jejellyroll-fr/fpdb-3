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
        "omahahilo",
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

    cursor.execute(
        "SELECT category FROM Gametypes g JOIN Hands h ON h.gametypeId = g.id WHERE h.id = ?",
        (hand_id,),
    )
    stored_category = cursor.fetchone()
    assert stored_category is not None, fixture
    assert stored_category[0] == category
    assert Card.has_board(category)

    cards = HudReadService._cards(service, str(hand_id), category)
    boards = HudReadService._boards(service, str(hand_id), category)
    decoded = [Card.valueSuitFromCard(card or 0) for card in cards["common"]]

    assert decoded == expected
    assert boards == []


@pytest.mark.qt
@pytest.mark.parametrize("dpr", [1.0, 2.0])
@pytest.mark.parametrize(
    "fixture, site_hand_id, category, expected",
    SINGLE_BOARD_CONTROLS,
)
def test_single_board_hilo_overlay_paints_the_stored_board_on_screen(  # noqa: PLR0915
    imported_multi_board_database,
    qapp,
    dpr,
    fixture,
    site_hand_id,
    category,
    expected,
) -> None:
    """The primary board uses the common-card path and stays on screen after update."""
    from PySide6.QtGui import QColor, QPixmap
    from PySide6.QtWidgets import QFrame, QLabel, QVBoxLayout

    from fpdb_3_legacy import Mucked
    from fpdb_3_legacy.Hud import Hud

    database = imported_multi_board_database
    cursor = database.connection.cursor()
    cursor.execute("SELECT id FROM Hands WHERE siteHandNo = ?", (site_hand_id,))
    row = cursor.fetchone()
    assert row is not None, fixture
    hand_id = row[0]
    cards = HudReadService._cards(SimpleNamespace(database=database), str(hand_id), category)
    assert [Card.valueSuitFromCard(card or 0) for card in cards["common"]] == expected
    assert HudReadService._boards(SimpleNamespace(database=database), str(hand_id), category) == []

    classic_hud = SimpleNamespace(db_hud_connection=database, poker_game=category)
    classic_cards = Hud.get_cards(classic_hud, hand_id)
    assert [Card.valueSuitFromCard(card or 0) for card in classic_cards["common"]] == expected
    assert Hud.get_board_cards(classic_hud, hand_id) == []

    # Give every encoded rank/suit a distinct color so the composed overlay can
    # be checked slot by slot without relying on glyph recognition or private text.
    card_images = {0: QPixmap(30, 42)}
    card_images[0].fill(QColor("#000000"))
    card_images[0].setDevicePixelRatio(dpr)
    colors = {}
    for suit_index, suit in enumerate("shdc"):
        card_images[suit] = {}
        for rank_index in range(2, 15):
            color = QColor(16 + rank_index * 10, 24 + suit_index * 52, 180)
            pixmap = QPixmap(round(30 * dpr), round(42 * dpr))
            pixmap.setDevicePixelRatio(dpr)
            pixmap.fill(color)
            card_images[suit][rank_index] = pixmap
            colors[(suit, rank_index)] = color

    anchor = QLabel()
    anchor.resize(240, 100)
    anchor.show()
    window = QFrame()
    layout = QVBoxLayout(window)
    label = QLabel(window)
    label.setObjectName("seenCards")
    layout.addWidget(label)
    window.seen_cards = label
    fake = SimpleNamespace(
        hud=SimpleNamespace(cards={"common": cards["common"]}),
        card_images=card_images,
        card_scale=1.0,
        card_width=30,
        card_height=42,
        displayed=False,
        _hud_anchor_window=lambda _seat: anchor,
    )
    fake._move_next_to_hud = lambda container, seat, width=None, height=None: Mucked.Flop_Mucked._move_next_to_hud(
        fake, container, seat, width, height
    )

    Mucked.Flop_Mucked.update_contents(fake, window, "common")
    qapp.processEvents()
    assert window.isVisible()
    first_pixmap = label.pixmap()
    assert first_pixmap is not None
    first_image = first_pixmap.toImage()
    for index, card in enumerate(cards["common"]):
        card_text = Card.valueSuitFromCard(card)
        rank, suit = card_text[0], card_text[1]
        card_index = Card.card_map[rank]
        first_dpr = first_pixmap.devicePixelRatio()
        assert first_image.pixelColor(round((index * 30 + 15) * first_dpr), round(20 * first_dpr)) == colors[(
            suit,
            card_index,
        )]

    second_cards = tuple(Card.encodeCard(card) for card in ("2c", "3c", "4c", "5c", "6c"))
    fake.hud.cards["common"] = second_cards
    Mucked.Flop_Mucked.update_contents(fake, window, "common")
    qapp.processEvents()
    assert window.isVisible()
    pixmap = label.pixmap()
    assert pixmap is not None
    effective_dpr = pixmap.devicePixelRatio()
    assert (pixmap.width() / effective_dpr, pixmap.height() / effective_dpr) == pytest.approx((150, 42))
    image = pixmap.toImage()
    for index, card in enumerate(second_cards):
        card_text = Card.valueSuitFromCard(card)
        rank, suit = card_text[0], card_text[1]
        card_index = Card.card_map[rank]
        assert image.pixelColor(round((index * 30 + 15) * effective_dpr), round(20 * effective_dpr)) == colors[
            (suit, card_index)
        ]

    screen = qapp.primaryScreen()
    assert screen is not None
    available = screen.availableGeometry()
    assert available.contains(window.frameGeometry())

    window.close()
    anchor.close()
