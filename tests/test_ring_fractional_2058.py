"""Fractional stakes in the Ring Player Stats summary."""

from types import SimpleNamespace

import pytest
from PySide6.QtGui import QStandardItemModel

from fpdb_3_legacy.ring_stats.controller import RingStatsController, _format_game_summary
from tests.helpers import stake_hands

COLUMNS = ["minbigblind", "maxbigblind", "limittype", "category", "name", "currency", "ante", "fast"]


@pytest.mark.parametrize(
    ("low", "high", "ante", "label"),
    [
        (10, 10, 0, "0.10"),
        (2, 50, 0, "0.02 - 0.50"),
        (100, 100, 0, "1"),
        (150, 250, 0, "1.50 - 2.50"),
        (100, 100, 5, "1 ante: 0.05"),
    ],
    ids=["RING-00", "RING-01", "RING-02", "RING-03", "RING-04"],
)
def test_fractional_stakes(low, high, ante, label):
    row = (low, high, "nl", "holdem", "PokerStars", "USD", ante, 0)
    assert _format_game_summary(row, COLUMNS) == f"nl Holdem PokerStars USD {label}"


@pytest.mark.parametrize(
    ("row", "label"),
    [
        ((None, None, "nl", "holdem", "Winamax", "EUR", 0, 0), "nl Holdem Winamax EUR Unknown stakes"),
        ((50, 50, "pl", "omahahi", "Winamax", "EUR", None, 1), "pl Omahahi Winamax EUR 0.50 Go Fast"),
        ((100, 100, "nl", "holdem", "Other", "play", 100, 1), "nl Holdem Other play 1 ante: 1.00 Fast"),
    ],
)
def test_unknown_units_and_fast_tables(row, label):
    assert _format_game_summary(row, COLUMNS) == label


def test_filtered_summary_model_refresh_keeps_database_unchanged(importer, fresh_db, legacy_config, tmp_path):
    stake_hands.import_hands(
        importer,
        tmp_path,
        stake_hands.cash_hand(1, "nl", "0.01", "0.02"),
        stake_hands.cash_hand(2, "nl", "0.05", "0.10"),
    )
    db = fresh_db
    cursor = db.get_cursor()

    def ledger():
        cursor.execute("SELECT id, gametypeId FROM Hands ORDER BY id")
        hands = [tuple(row) for row in cursor.fetchall()]
        cursor.execute("SELECT handId, playerId, totalProfit FROM HandsPlayers ORDER BY handId, playerId")
        return hands, [tuple(row) for row in cursor.fetchall()]

    before = ledger()
    cursor.execute("SELECT id, siteId FROM Players WHERE name = 'Player1'")
    player, site = cursor.fetchone()
    controller = RingStatsController(db, legacy_config, db.sql, async_mode=False)
    model = QStandardItemModel()
    game_column = [["game", "Game", True, True, "%s", "", ""]]
    for selected, groups in [([2], []), ([2, 10], ["limits"]), ([10], [])]:
        filter_widget = SimpleNamespace(
            get_limits_where_clause=lambda _limits, selected=selected: (
                "and gt.bigBlind in (" + ",".join(map(str, selected)) + ")"
            )
        )
        query = controller._get_refined_sql(
            "playerDetailedStats",
            False,
            filter_widget,
            [player],
            [site],
            selected,
            {},
            groups,
            ("2000-01-01", "2100-01-01"),
            ["holdem"],
            ["USD"],
            0,
        )
        cursor.execute(query)
        names = [col[0].lower() for col in cursor.description]
        rows = cursor.fetchall()
        model.clear()
        controller._populate_model(model, rows, names, game_column, False)
        labels = [model.item(i, 0).text() for i in range(model.rowCount())]
        assert labels
        assert all(any(f"{stake / 100:.2f}" in label for label in labels) for stake in selected)
    assert ledger() == before
