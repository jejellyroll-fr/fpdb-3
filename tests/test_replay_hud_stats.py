"""The replay HUD's statistics are the live HUD's, stopped before the hand.

The reference is the live aggregate itself: on the same imported hands, with a
cutoff after the last one and nothing left out, the two must give the same
numbers in every column. What the cutoff then removes is checked hand by hand.
"""

from __future__ import annotations

import shutil
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from fpdb_3_legacy import replay_hud_stats
from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.database_hud_stats import _DEFAULT_HUD_PARAMS
from fpdb_3_legacy.hud_day import parse_time
from fpdb_3_legacy.Importer import Importer
from fpdb_3_legacy.replay_hud_stats import ReplayHudQuestion, stats_before_hand, table_stats_before_hand
from fpdb_3_legacy.SQL import Sql
from tests.helpers import analytics_golden as golden
from tests.helpers import hud_point_in_time as fixture
from tests.helpers.declared_history import add_declared_fixture

REPO = Path(__file__).resolve().parent.parent
FILES = (
    REPO / "regression-test-files/cash/Stars/Flop/NLHE-6max-EUR-0.05-0.10-200911.txt",
    REPO / "regression-test-files/cash/Stars/Flop/5-Card-PLO-6max-USD-3.00-6.00-201303.txt",
    REPO / "tests/fixtures/hands/ipoker/twister/twister_sng.txt",
)
AFTER_EVERYTHING = datetime(2100, 1, 1)


def _open(directory: Path) -> Database:
    return Database(golden.build_config(directory))


@pytest.fixture(scope="module")
def imported(tmp_path_factory) -> Path:
    directory = tmp_path_factory.mktemp("replay_hud_stats")
    config = golden.build_config(directory)
    Database(config).recreate_tables()
    importer = Importer(caller=None, settings={"testData": False, "threads": 1}, config=config, sql=None)
    importer.database = Database(config)
    for path in FILES:
        if path in FILES[:2]:
            assert add_declared_fixture(importer, path, "PokerStars", "PokerStars.COM")
        else:
            importer.addImportFile(str(path), "auto")
    importer.runImport()
    return directory


@pytest.fixture
def database(imported, tmp_path):
    target = tmp_path / "db"
    shutil.copytree(imported, target)
    db = _open(target)
    yield db
    db.disconnect()


@pytest.fixture
def seeded(tmp_path):
    """The hand-built history of #985: ties, late imports, other stakes and rooms."""
    db = _open(tmp_path)
    db.recreate_tables()
    fixture.seed(db)
    yield db
    db.disconnect()


def _hands(db: Database) -> list[tuple[int, datetime]]:
    cursor = db.get_cursor()
    cursor.execute("SELECT id, startTime FROM Hands ORDER BY startTime, id")
    return [(int(hand), parse_time(start)) for hand, start in cursor.fetchall()]


def _same(left, right) -> bool:
    if isinstance(left, (int, float)) and isinstance(right, (int, float)):
        return float(left) == pytest.approx(float(right), abs=1e-9)
    return left == right


PARAMETERS = {
    "defaults": {},
    "same stake": {"agg_bb_mult": 1, "h_agg_bb_mult": 1},
    "same table size": {"seats_style": "E", "h_seats_style": "E"},
    "custom table size": {"seats_style": "C", "seats_cust_nums_low": 2, "seats_cust_nums_high": 4},
}


@pytest.mark.parametrize("overrides", PARAMETERS.values(), ids=PARAMETERS.keys())
def test_with_nothing_cut_off_the_numbers_are_the_live_hud_s(database, monkeypatch, overrides) -> None:
    params = {**_DEFAULT_HUD_PARAMS, **overrides}
    # The live aggregate counts the hand on screen; only here is it kept in.
    monkeypatch.setattr(
        replay_hud_stats, "_HISTORY", replay_hud_stats._HISTORY.replace("h.id <> %s", "h.id + 0 * %s > 0")
    )
    compared = 0
    for hand_id, _start in _hands(database)[::7]:
        seats = database.get_seat_players(str(hand_id))
        hero_id = seats[min(seats)]["player_id"]
        live = database.get_stats_from_hand(hand_id, None, params, hero_id, len(seats))
        replayed = stats_before_hand(
            database, ReplayHudQuestion(hand_id, AFTER_EVERYTHING, hero_id, len(seats), params)
        )
        assert set(live) <= set(replayed)
        for player_id, row in live.items():
            assert row["n"] > 0
            for column, value in row.items():
                assert _same(value, replayed[player_id][column]), (hand_id, player_id, column)
            compared += 1
    assert compared > 10


def test_a_replayed_hand_counts_only_what_came_before_it(database) -> None:
    hands = _hands(database)
    starts = dict(hands)
    cursor = database.get_cursor()
    cursor.execute(
        "SELECT hp.playerId, h.id, g.siteId, g.category, g.limitType, g.type FROM HandsPlayers hp "
        "JOIN Hands h ON h.id = hp.handId JOIN Gametypes g ON g.id = h.gametypeId"
    )
    played = [(int(player), int(hand), tuple(game)) for player, hand, *game in cursor.fetchall()]
    game_of = {hand: game for _player, hand, game in played}
    for hand_id, start in (hands[0], hands[len(hands) // 2], hands[-1]):
        stats = stats_before_hand(database, ReplayHudQuestion(hand_id, start, num_seats=6))
        seated = {player for player, hand, _game in played if hand == hand_id}
        assert set(stats) == seated
        for player_id in seated:
            expected = sum(
                player == player_id and starts[hand] < start and game == game_of[hand_id]
                for player, hand, game in played
            )
            assert stats[player_id]["n"] == expected, (hand_id, player_id)


def test_ties_late_imports_and_other_games_are_decided_by_the_start_time(seeded) -> None:
    stats = stats_before_hand(seeded, ReplayHudQuestion(fixture.TARGET_HAND, fixture.CUTOFF, fixture.HERO))
    # Hands 1, 4, 6, 7, 9, 10 and 12: not the tie (5), the later hand (3), the
    # tournament (8) or the namesake on another room (11).
    assert stats[fixture.HERO]["n"] == 7
    assert stats[fixture.VILLAIN]["n"] == 1
    assert stats[fixture.HERO]["screen_name"] == "Hero"
    assert (stats[fixture.HERO]["seat"], stats[fixture.VILLAIN]["seat"]) == (1, 2)


@pytest.mark.parametrize(
    ("params", "hero_hands"),
    [
        ({"h_agg_bb_mult": 1}, 6),  # the NL200 hand is another stake
        ({"h_seats_style": "E"}, 6),  # the three-handed table is another size
        ({"h_stat_range": "S"}, 6),  # hand 9 is 25 hours old
        ({"h_stat_range": "T", "h_hud_days": 365}, 7),
    ],
)
def test_the_hero_s_own_parameters_bound_the_hero_only(seeded, params, hero_hands) -> None:
    question = ReplayHudQuestion(
        fixture.TARGET_HAND, fixture.CUTOFF, fixture.HERO, 6, {**_DEFAULT_HUD_PARAMS, **params}
    )
    stats = stats_before_hand(seeded, question)
    assert stats[fixture.HERO]["n"] == hero_hands
    assert stats[fixture.VILLAIN]["n"] == 1


def test_a_range_in_days_starts_where_the_live_range_does() -> None:
    question = ReplayHudQuestion(1, fixture.CUTOFF, hud_params={"stat_range": "T", "hud_days": 1})
    start = question.window_start(hero=False)
    assert fixture.CUTOFF - timedelta(days=1) < start <= fixture.CUTOFF


def test_a_player_met_for_the_first_time_still_has_a_seat(seeded) -> None:
    first = min(_hands(seeded), key=lambda hand: hand[1])
    stats = stats_before_hand(seeded, ReplayHudQuestion(first[0], first[1], fixture.HERO))
    assert stats
    for row in stats.values():
        assert row["n"] == 0
        assert row["screen_name"]
        assert row["seat"] > 0


def test_the_smallest_stack_is_the_one_the_hand_was_dealt_with(seeded) -> None:
    assert table_stats_before_hand(seeded, fixture.TARGET_HAND) == {"live_min_stack_bb": 100.0}


@pytest.mark.parametrize("server", ["sqlite", "postgresql", "mysql"])
def test_the_aggregate_never_reads_the_cache(server) -> None:
    query = Sql(db_server=server).query
    placeholder = query["placeholder"]
    live = query["get_stats_from_hand_aggregated"]
    replayed = replay_hud_stats.aggregate_before_sql(live, server, placeholder)
    assert "JOIN HudCache" in live
    assert "JOIN HudCache" not in replayed
    assert replayed.count(placeholder) == live.count(placeholder) + 8
    with pytest.raises(ValueError, match="HudCache"):
        replay_hud_stats.aggregate_before_sql(replayed, server, placeholder)
