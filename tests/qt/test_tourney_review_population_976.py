"""Check tournament review populations against an independent SQLite oracle."""

import sqlite3
from pathlib import Path

import pytest
from PySide6.QtCore import Qt

from tools.hand_review_certification.fixture import build_fixture
from tools.hand_review_certification.harness import close_viewer, create_viewer, make_config, open_database
from tools.hand_review_certification.operations import FILTER_SPECS, set_filter

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows]
ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="module")
def review_database(tmp_path_factory):
    directory = tmp_path_factory.mktemp("tourney-review")
    build_fixture(ROOT, directory, cash_hands=24, tournament_hands=64)
    return directory / "fixture.sqlite3"


@pytest.fixture
def tournament_viewer(review_database, tmp_path, qapp):
    config = make_config(ROOT, review_database, tmp_path / "config")
    database = open_database(config)
    viewer, module = create_viewer("tournament", config, database, 100)
    try:
        yield viewer, module
    finally:
        close_viewer(viewer, database, qapp)


def oracle(path, spec):
    # Read the complete population and annotations independently of the
    # viewer's WHERE builder. A bookmark must still identify the same hand.
    with sqlite3.connect(path) as connection:
        rows = connection.execute(
            "SELECT h.id,b.id,b.reviewStatus FROM Hands h JOIN Gametypes g ON g.id=h.gametypeId "
            "LEFT JOIN HandBookmarks b ON b.handId=h.id AND b.siteId=g.siteId "
            "AND b.siteHandNo=h.siteHandNo WHERE h.tourneyId IS NOT NULL"
        ).fetchall()
        tags = {}
        for bookmark, tag in connection.execute("SELECT bookmarkId,tagId FROM HandBookmarkTags"):
            tags.setdefault(bookmark, set()).add(tag)
    result = set()
    for hand, bookmark, status in rows:
        state = spec["state"]
        if state != "all" and bookmark is None:
            continue
        if state == "to_review" and status != "unreviewed":
            continue
        if state == "reviewed" and status != "reviewed":
            continue
        requested = set(spec["tags"])
        assigned = tags.get(bookmark, set())
        if requested and not (requested <= assigned if spec["mode"] == "all" else requested & assigned):
            continue
        result.add(hand)
    return result


@pytest.mark.parametrize("spec", FILTER_SPECS, ids=lambda spec: spec["name"])
def test_tournament_review_query_matches_complete_population(tournament_viewer, review_database, spec):
    viewer, _module = tournament_viewer
    set_filter(viewer, spec)
    actual = viewer.get_hand_ids_from_date_range(*viewer.filters.getDates())
    assert len(actual) == len(set(actual))
    assert set(actual) == oracle(review_database, spec)


def test_tournament_render_and_replay_order_after_sort(tournament_viewer, review_database):
    from tools.hand_review_certification.harness import no_dialogs, no_empty_state

    viewer, module = tournament_viewer
    spec = next(spec for spec in FILTER_SPECS if spec["name"] == "reviewed")
    set_filter(viewer, spec)
    expected = oracle(review_database, spec)
    assert expected
    with no_dialogs(module), no_empty_state(module):
        viewer.loadHands(None)
    viewer.view.sortByColumn(viewer.colnum["HandId"], Qt.SortOrder.DescendingOrder)
    displayed = viewer.displayed_hand_ids()
    assert set(displayed) == expected
    assert displayed == sorted(expected, reverse=True)

    from unittest.mock import MagicMock

    replayer = MagicMock()
    viewer.replayer = replayer
    viewer._replay_hand_id(displayed[-1])
    assert replayer.handlist == displayed
    replayer.play_hand.assert_called_once_with(len(displayed) - 1)


@pytest.mark.parametrize(
    ("column", "expected"),
    [
        ("HandId", [2, 10, 100]),
        ("SiteHandNo", [10, 100, 2]),
        ("Stakes", [100, 10, 2]),
        ("Pos", [100, 2, 10]),
        ("Players", [2, 10, 100]),
    ],
)
def test_tournament_columns_sort_by_value(tournament_viewer, column, expected):
    from tests.qt.test_table_columns_and_export import _hand

    viewer, _module = tournament_viewer
    viewer.hands = {}
    values = {2: ("100", 20, "B", 2), 10: ("9", 10, "3", 3), 100: ("10", 10, "S", 4)}
    for hand_id in (2, 100, 10):
        site_id, blind, position, players = values[hand_id]
        viewer.hands[hand_id] = _hand(
            handid=site_id, sb=blind // 2, bb=blind,
            get_player_position=lambda _hero, p=position: p,
            players=[(n, str(n), 100) for n in range(players)],
        )
        viewer.addHandRow(hand_id, viewer.hands[hand_id])
    viewer.view.sortByColumn(viewer.colnum[column], Qt.SortOrder.AscendingOrder)
    assert viewer.displayed_hand_ids() == expected
