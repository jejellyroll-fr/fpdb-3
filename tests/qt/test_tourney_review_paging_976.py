"""Tournament review pages preserve the full filtered and sorted population."""

from pathlib import Path
from unittest.mock import MagicMock

import pytest

from tools.hand_review_certification.fixture import build_fixture
from tools.hand_review_certification.harness import close_viewer, create_viewer, make_config, open_database
from tools.hand_review_certification.operations import FILTER_SPECS, set_filter

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows]
ROOT = Path(__file__).resolve().parents[2]


def test_review_pages_sort_and_follow_replay(tmp_path, qapp, monkeypatch):  # noqa: PLR0915 - existing cohesive routine
    build_fixture(ROOT, tmp_path, cash_hands=12, tournament_hands=64)
    config = make_config(ROOT, tmp_path / "fixture.sqlite3", tmp_path / "config")
    database = open_database(config)
    viewer, module = create_viewer("tournament", config, database, 100)
    try:
        from tools.hand_review_certification.harness import no_dialogs, no_empty_state

        viewer.page_size = 2
        set_filter(viewer, next(spec for spec in FILTER_SPECS if spec["name"] == "reviewed"))
        with no_dialogs(module), no_empty_state(module):
            viewer.loadHands(None)
        expected = viewer.get_hand_ids_from_date_range(*viewer.filters.getDates())
        assert len(expected) > 2
        assert len(viewer.hands) <= 2
        viewer._sort_page_population(viewer.colnum["HandId"])
        assert viewer.all_handids == sorted(expected)
        assert viewer.displayed_hand_ids() == sorted(expected)[:2]
        viewer._sort_page_population(viewer.colnum["HandId"])
        assert viewer.all_handids == sorted(expected, reverse=True)
        viewer.replayer = MagicMock()
        first_id = viewer.displayed_hand_ids()[0]
        viewer._show_chip_series(viewer._chip_series(first_id))
        assert first_id in viewer._chip_hands
        viewer._show_tourney_page(1)
        assert viewer.displayed_hand_ids() == sorted(expected, reverse=True)[2:4]
        next_id = viewer.displayed_hand_ids()[0]
        viewer._follow_chip_graph(next_id)
        assert next_id in viewer._chip_hands and first_id not in viewer._chip_hands
        viewer.replayer.set_chip_series.assert_called()
        target = viewer.all_handids[-1]
        viewer._select_hand_row(target)
        assert target in viewer.displayed_hand_ids()
        assert len(viewer.hands) <= max(300, viewer.page_size * 3)
        replayer = MagicMock()
        viewer.replayer = replayer
        viewer._replay_hand_id(target)
        assert replayer.handlist == viewer.all_handids
        replayer.play_hand.assert_called_once_with(len(expected) - 1)
        check_pot_sort(viewer, database, expected, monkeypatch)
        monkeypatch.setattr(viewer.filters, "get_hero_for_site", lambda _site, hand: min(p[1] for p in hand.players))
        cards = {"no matching starting hand": True}
        monkeypatch.setattr(viewer.filters, "getCards", lambda: cards)
        viewer.filter_cards_cb(None)
        assert viewer.all_handids == []
        assert set(viewer._base_handids) == set(expected)
        cards.clear()
        viewer.filter_cards_cb(None)
        assert set(viewer.all_handids) == set(expected)
        check_matching_cards(viewer, database, expected, cards)
    finally:
        viewer.replayer = None
        close_viewer(viewer, database, qapp)


def check_pot_sort(viewer, database, expected, monkeypatch):
    monkeypatch.setattr(viewer.filters, "get_hero_for_site", lambda _site, hand: hand.players[0][1])
    cursor = database.get_cursor()
    try:
        cursor.execute("SELECT id, finalPot FROM Hands")
        pots = dict(cursor.fetchall())
    finally:
        cursor.close()
    viewer._sort_page_population(viewer.colnum["Total Pot"])
    assert viewer.all_handids == sorted(expected, key=lambda hand_id: (pots[hand_id], hand_id))


def check_matching_cards(viewer, database, expected, cards):
    from fpdb_3_legacy import Card

    cursor = database.get_cursor()
    try:
        cursor.execute(
            "SELECT hp.handId, p.name, hp.card1, hp.card2 FROM HandsPlayers hp "
            "JOIN Players p ON p.id=hp.playerId ORDER BY hp.handId, p.name"
        )
        first_seats = {}
        for hand_id, _name, first, second in cursor.fetchall():
            first_seats.setdefault(hand_id, (first, second))
    finally:
        cursor.close()

    def abbreviation(pair):
        first, second = (Card.valueSuitFromCard(int(value)) for value in pair)
        return Card.twoStartCardString(
            Card.twoStartCards(Card.card_map[first[0]], first[1], Card.card_map[second[0]], second[1])
        )

    chosen = abbreviation(first_seats[expected[0]])
    cards[chosen] = True
    viewer.filter_cards_cb(None)
    assert set(viewer.all_handids) == {hand_id for hand_id in expected if abbreviation(first_seats[hand_id]) == chosen}
