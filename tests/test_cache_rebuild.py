"""Rebuilding a statistics cache gives back what the import wrote (#591).

The rebuild aggregates HandsPlayers with one INSERT ... SELECT whose column
lists used to be written by hand and fell behind the keys the import writes,
so a rebuild zeroed 138 HudCache columns and street0FaceRaise everywhere. The
lists are now generated from those keys; these tests import real hands, rebuild
each cache and require the rows the import wrote.
"""

from __future__ import annotations

import re
import shutil
import sqlite3
from pathlib import Path

import pytest
import pytz

from fpdb_3_legacy import hud_day
from fpdb_3_legacy.action_enum_stats import CACHE_KEYS as ACTION_ENUM_CACHE_KEYS
from fpdb_3_legacy.cache_rebuild import rebuild_stat_columns, stat_expressions
from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.database_caches import CACHE_KEYS, HUDCACHE_EXTRA_KEYS, SESSION_CACHE_KEYS
from fpdb_3_legacy.hand_provenance import SourceDeclaration, SourceKind
from fpdb_3_legacy.Importer import Importer
from fpdb_3_legacy.stats_preflop import open_limp as open_limp_stat
from tests.helpers import analytics_golden as golden
from tests.test_corpus_stats import _raw_unopened_call_decisions

REPO = Path(__file__).resolve().parent.parent
OPEN_LIMP_FILE = REPO / "regression-test-files/cash/Stars/Flop/NLHE-6max-USD-0.05-0.10-200911.txt"
SQUEEZE_BACKRAISE_FILE = REPO / "regression-test-files/cash/Stars/Flop/NLHE-6max-USD-0.05-0.10-200912.Allin-pre.txt"
ORDINARY_SQUEEZE_RESPONSE = """PokerStars Hand #261999999990:  Hold'em No Limit (€0.01/€0.02 EUR) - 2026/06/07 18:00:00 CET
Table 'Squeeze Fold' 6-max Seat #3 is the button
Seat 1: OpenRaiser (€2.00 in chips)
Seat 2: ColdCaller (€2.00 in chips)
Seat 3: Squeezer (€2.00 in chips)
OpenRaiser: posts small blind €0.01
ColdCaller: posts big blind €0.02
*** HOLE CARDS ***
Dealt to OpenRaiser [7s 2c]
OpenRaiser: raises €0.05 to €0.06
ColdCaller: calls €0.05
Squeezer: raises €0.18 to €0.24
OpenRaiser: folds
ColdCaller: calls €0.18
*** FLOP *** [9h Kd 9d]
ColdCaller: checks
Squeezer: bets €0.30
ColdCaller: folds
*** SUMMARY ***
Total pot €0.68 | Rake €0.03
Board [9h Kd 9d]
Seat 1: OpenRaiser folded before Flop
Seat 2: ColdCaller folded on the Flop
Seat 3: Squeezer collected €0.65
"""
COLD_FOUR_BET_RESPONSE = """PokerStars Game #99000000010:  Hold'em No Limit ($0.05/$0.10 USD) - 2009/11/25 6:21:05 ET
Table 'Test IV' 6-max Seat #2 is the button
Seat 1: Co ($10 in chips)
Seat 2: Btn ($10 in chips)
Seat 3: Small ($10 in chips)
Seat 4: Big ($10 in chips)
Small: posts small blind $0.05
Big: posts big blind $0.10
*** HOLE CARDS ***
Dealt to Big [4c 8h]
Co: raises $0.20 to $0.30
Btn: calls $0.30
Small: raises $0.90 to $1
Big: raises $1.40 to $2.40
Co: folds
Btn: folds
Small: folds
Uncalled bet ($1.40) returned to Big
Big collected $2.60 from pot
*** SUMMARY ***
Total pot $2.60 | Rake $0
Seat 1: Co folded before Flop
Seat 2: Btn folded before Flop
Seat 3: Small folded before Flop
Seat 4: Big collected ($2.60)
"""

# Cash Hold'em and 5 card Omaha on PokerStars, and an iPoker Twister SNG.
FILES = (
    REPO / "regression-test-files/cash/Stars/Flop/NLHE-6max-EUR-0.05-0.10-200911.txt",
    REPO / "regression-test-files/cash/Stars/Flop/5-Card-PLO-6max-USD-3.00-6.00-201303.txt",
    REPO / "tests/fixtures/hands/ipoker/twister/twister_sng.txt",
)
NATIVE_STARS = SourceDeclaration("PokerStars.COM", SourceKind.NATIVE)


def _add_fixture(importer, path, site="auto"):
    # These regression fixtures are explicitly treated as native for cache tests.
    declaration = NATIVE_STARS if path in (*FILES[:2], OPEN_LIMP_FILE, SQUEEZE_BACKRAISE_FILE) else None
    importer.addImportFile(str(path), site, source_declaration=declaration)

SELECT_ROWS = {
    "HudCache": "SELECT * FROM HudCache",
    "CardsCache": "SELECT * FROM CardsCache",
    "PositionsCache": "SELECT * FROM PositionsCache",
}
KEY_COLUMNS = {
    "HudCache": ("gametypeId", "playerId", "seats", "position", "tourneyTypeId", "styleKey"),
    "CardsCache": ("weekId", "monthId", "gametypeId", "tourneyTypeId", "playerId", "startCards"),
    "PositionsCache": (
        "weekId",
        "monthId",
        "gametypeId",
        "tourneyTypeId",
        "playerId",
        "seats",
        "maxPosition",
        "position",
    ),
}
# NUMERIC sums: SQLite adds REALs, so a different summation order may move the
# last digit.
FRACTIONAL = {"rakeDealt", "rakeContributed", "rakeWeighted", "allInEV"}


def _config(directory: Path):
    config = golden.build_config(directory)
    params = dict(config.get_import_parameters())
    params["cacheSessions"] = True
    config.get_import_parameters = lambda: params
    return config


@pytest.fixture(scope="module")
def imported(tmp_path_factory) -> Path:
    directory = tmp_path_factory.mktemp("rebuild591")
    config = _config(directory)
    Database(config).recreate_tables()
    importer = Importer(caller=None, settings={"testData": False, "threads": 1}, config=config, sql=None)
    importer.database = Database(config)
    for path in FILES:
        _add_fixture(importer, path)
    importer.runImport()
    return directory


@pytest.fixture
def database(imported, tmp_path) -> Database:
    target = tmp_path / "db"
    shutil.copytree(imported, target)
    return Database(_config(target))


@pytest.fixture(scope="module")
def open_limp_imported(tmp_path_factory) -> Path:
    directory = tmp_path_factory.mktemp("openlimp-rebuild")
    config = _config(directory)
    Database(config).recreate_tables()
    importer = Importer(caller=None, settings={"testData": False, "threads": 1}, config=config, sql=None)
    importer.database = Database(config)
    _add_fixture(importer, OPEN_LIMP_FILE)
    importer.runImport()
    return directory


@pytest.fixture
def open_limp_database(open_limp_imported, tmp_path) -> Database:
    target = tmp_path / "openlimp-db"
    shutil.copytree(open_limp_imported, target)
    return Database(_config(target))


def _rows(db: Database, table: str) -> dict[tuple, dict]:
    cursor = db.get_cursor()
    cursor.execute(SELECT_ROWS[table])
    columns = [description[0] for description in cursor.description]
    rows = {}
    for values in cursor.fetchall():
        row = dict(zip(columns, values, strict=True))
        row.pop("id")
        rows[tuple(row[key] for key in KEY_COLUMNS[table])] = row
    return rows


def _assert_same_rows(rebuilt: dict[tuple, dict], imported: dict[tuple, dict]) -> None:
    assert rebuilt.keys() == imported.keys()
    for key, row in imported.items():
        for column, value in row.items():
            other = rebuilt[key][column]
            if column in FRACTIONAL and value is not None:
                assert float(other) == pytest.approx(float(value), abs=1e-9), (key, column)
            else:
                assert other == value, (key, column, value, other)


def _raw_open_limp_rows() -> tuple[dict[tuple[str, int], tuple[int, int]], set[str]]:
    source = OPEN_LIMP_FILE.read_text(encoding="utf-8")
    extra_bb_hands = {
        "35824123646",
        "35824150484",
        "35824195938",
        "35824693077",
        "35824834814",
        "35825152132",
    }
    expected: dict[tuple[str, int], tuple[int, int]] = {}
    for segment in source.split("PokerStars Game #")[1:]:
        hand_id = segment.split(":", 1)[0]
        body = "PokerStars Game #" + segment
        seats = {
            int(seat): name
            for seat, name in re.findall(r"^Seat (\d+): (.+?) \(\$[0-9.]+ in chips\)$", body, re.M)
        }
        eligible, limper = _raw_unopened_call_decisions(body)
        for seat in seats:
            expected[(hand_id, seat)] = (int(seat in eligible), int(seat == limper))
    return expected, extra_bb_hands


@pytest.mark.parametrize("table", ["HudCache", "CardsCache", "PositionsCache"])
@pytest.mark.parametrize("dates", [(None, None), ("1970-01-01", "1970-01-01")], ids=["all-hands", "from-a-date"])
def test_a_rebuild_gives_back_what_the_import_wrote(database, table, dates) -> None:
    imported = _rows(database, table)
    assert imported, "the import wrote nothing to compare with"

    database.rebuild_cache(dates[0], dates[1], table)

    _assert_same_rows(_rows(database, table), imported)


def test_the_hud_counters_survive_a_rebuild(database) -> None:
    """The columns the old hand-written lists left out are not all zero to begin with."""
    imported = _rows(database, "HudCache")
    database.rebuild_cache(None, None, "HudCache")
    rebuilt = _rows(database, "HudCache")

    for column in (
        "street0FaceRaise",
        "amt_blind",
        "cnt_f_spr",
        "showdownWinnings",
        "street0OpenLimpChance",
        "street0OpenLimp",
    ):
        total = sum(row[column] or 0 for row in imported.values())
        assert total, column
        assert sum(row[column] or 0 for row in rebuilt.values()) == total


def test_open_limp_persistence_matches_after_rebuild(open_limp_database) -> None:
    """The first-in limp totals survive import, persistence and cache rebuild."""
    cursor = open_limp_database.get_cursor()
    hand_totals = cursor.execute(
        "SELECT sum(street0OpenLimp), sum(street0OpenLimpChance), sum(raiseFirstInChance) FROM HandsPlayers",
    ).fetchone()
    assert hand_totals == (32, 230, 236)

    expected_rows, extra_bb_hands = _raw_open_limp_rows()

    def persisted_open_limp_rows():
        rows = cursor.execute(
            """SELECT h.siteHandNo, hp.seatNo, hp.street0OpenLimpChance, hp.street0OpenLimp
               FROM Hands h JOIN HandsPlayers hp ON hp.handId = h.id""",
        ).fetchall()
        return {(str(hand_id), int(seat)): (chance, done) for hand_id, seat, chance, done in rows}

    assert len(expected_rows) == 417
    assert sum(chance for (hand_id, _seat), (chance, _done) in expected_rows.items() if hand_id not in extra_bb_hands) == 216
    assert sum(done for (hand_id, _seat), (_chance, done) in expected_rows.items() if hand_id not in extra_bb_hands) == 28
    assert sum(chance for (hand_id, _seat), (chance, _done) in expected_rows.items() if hand_id in extra_bb_hands) == 14
    assert sum(done for (hand_id, _seat), (_chance, done) in expected_rows.items() if hand_id in extra_bb_hands) == 4
    assert persisted_open_limp_rows() == expected_rows

    expected_named_rows = {
        # A cold call after a raise is not an open limp. Four players still
        # faced a positive call before the first voluntary action.
        "35824166461": {1: (1, 0), 3: (1, 0), 4: (1, 0), 5: (0, 0), 6: (1, 0)},
        # The button limps first; the later raise does not erase its credit.
        "35824262964": {1: (0, 0), 2: (1, 0), 4: (1, 0), 5: (1, 1), 6: (0, 0)},
    }

    def named_rows():
        rows = cursor.execute(
            """SELECT h.siteHandNo, hp.seatNo, hp.street0OpenLimpChance, hp.street0OpenLimp
               FROM Hands h JOIN HandsPlayers hp ON hp.handId = h.id
               WHERE h.siteHandNo IN (?, ?)
               ORDER BY h.siteHandNo, hp.seatNo""",
            tuple(expected_named_rows),
        ).fetchall()
        return {
            str(hand_id): {
                int(seat_no): (chance, done)
                for row_hand_id, seat_no, chance, done in rows
                if str(row_hand_id) == str(hand_id)
            }
            for hand_id in expected_named_rows
        }

    assert named_rows() == expected_named_rows
    assert persisted_open_limp_rows() == expected_rows

    imported = _rows(open_limp_database, "HudCache")
    assert sum(row["street0OpenLimp"] or 0 for row in imported.values()) == 32
    assert sum(row["street0OpenLimpChance"] or 0 for row in imported.values()) == 230
    sb_hand_seats = (35824248670, 35824327130, 35824379534, 35824510640)
    sb_player_ids = {
        cursor.execute(
            """SELECT hp.playerId FROM HandsPlayers hp JOIN Hands h ON h.id = hp.handId
               WHERE h.siteHandNo = ? AND hp.position = 'S'""",
            (hand_id,),
        ).fetchone()[0]
        for hand_id in sb_hand_seats
    }
    assert len(sb_player_ids) == 1
    identified_sb = next(iter(sb_player_ids))
    sb_totals = cursor.execute(
        """SELECT sum(street0OpenLimp), sum(street0OpenLimpChance)
           FROM HandsPlayers WHERE playerId = ? AND position = 'S'""",
        (identified_sb,),
    ).fetchone()
    assert sb_totals == (4, 4)

    def sb_hud_totals():
        return cursor.execute(
            """SELECT sum(street0OpenLimp), sum(street0OpenLimpChance)
               FROM HudCache WHERE playerId = ? AND position = 'S'""",
            (identified_sb,),
        ).fetchone()

    assert sb_hud_totals() == (4, 4)
    assert open_limp_stat(
        {identified_sb: {"open_limp": sb_hud_totals()[0], "open_limp_opp": sb_hud_totals()[1]}}, identified_sb
    )[4] == "(4/4)"

    open_limp_database.rebuild_cache(None, None, "HudCache")
    rebuilt = _rows(open_limp_database, "HudCache")
    _assert_same_rows(rebuilt, imported)
    assert named_rows() == expected_named_rows
    assert persisted_open_limp_rows() == expected_rows
    assert sb_hud_totals() == (4, 4)
    assert open_limp_stat(
        {identified_sb: {"open_limp": sb_hud_totals()[0], "open_limp_opp": sb_hud_totals()[1]}}, identified_sb
    )[4] == "(4/4)"
    assert sum(row["street0OpenLimp"] or 0 for row in rebuilt.values()) == 32
    assert sum(row["street0OpenLimpChance"] or 0 for row in rebuilt.values()) == 230
    open_limp_database.rebuild_cache(None, None, "HudCache")
    _assert_same_rows(_rows(open_limp_database, "HudCache"), imported)


def test_fold_after_squeeze_backraise_persists_as_a_four_bet_response(tmp_path: Path) -> None:
    """The cold caller's fold is to the 4-bet, not to the earlier squeeze."""
    directory = tmp_path / "squeeze-backraise"
    directory.mkdir()
    config = _config(directory)
    database = Database(config)
    database.recreate_tables()
    importer = Importer(caller=None, settings={"testData": False, "threads": 1}, config=config, sql=None)
    importer.database = database
    _add_fixture(importer, SQUEEZE_BACKRAISE_FILE, "PokerStars")
    importer.runImport()

    cursor = database.get_cursor()

    def stored_player_rows():
        cursor.execute(
            """SELECT p.name, hp.street0_FoldToSqueezeChance, hp.street0_FoldToSqueezeDone,
                      hp.enum_p_squeeze_action, hp.enum_p_4bet_action
               FROM HandsPlayers hp
               JOIN Hands h ON h.id = hp.handId
               JOIN Players p ON p.id = hp.playerId
               WHERE h.siteHandNo = ?""",
            ("37165169101",),
        )
        return {name: (squeeze_chance, squeeze_done, squeeze_action, four_bet_action)
                for name, squeeze_chance, squeeze_done, squeeze_action, four_bet_action in cursor.fetchall()}

    expected = {
        "Hero": (True, False, "R", "N"),
        "bys7": (False, False, "N", "F"),
        "AAALISAAAA": (False, False, "N", "R"),
    }
    assert {name: stored_player_rows()[name] for name in expected} == expected

    bys7_id = cursor.execute("SELECT id FROM Players WHERE name = ?", ("bys7",)).fetchone()[0]

    def hud_counters():
        return cursor.execute(
            """SELECT sum(street0_FoldToSqueezeChance), sum(street0_FoldToSqueezeDone),
                      sum(cnt_p_face_4bet), sum(cnt_p_call_4bet), sum(cnt_p_raise_4bet)
               FROM HudCache WHERE playerId = ?""",
            (bys7_id,),
        ).fetchone()

    assert hud_counters() == (0, 0, 1, 0, 0)
    def all_player_hud_counters():
        rows = cursor.execute(
            """SELECT p.name, hp.street0_FoldToSqueezeChance, hp.street0_FoldToSqueezeDone,
                      hp.enum_p_4bet_action,
                      sum(hc.street0_FoldToSqueezeChance), sum(hc.street0_FoldToSqueezeDone),
                      sum(hc.cnt_p_face_4bet), sum(hc.cnt_p_call_4bet), sum(hc.cnt_p_raise_4bet)
               FROM HandsPlayers hp
               JOIN Hands h ON h.id = hp.handId
               JOIN Players p ON p.id = hp.playerId
               LEFT JOIN HudCache hc ON hc.playerId = hp.playerId
               WHERE h.siteHandNo = ?
               GROUP BY p.name, hp.street0_FoldToSqueezeChance, hp.street0_FoldToSqueezeDone,
                        hp.enum_p_4bet_action""",
            ("37165169101",),
        ).fetchall()
        return {
            name: (
                bool(chance), bool(done), action,
                tuple(int(value or 0) for value in hud_values),
            )
            for name, chance, done, action, *hud_values in rows
        }

    def assert_all_player_hud_counters():
        counters = all_player_hud_counters()
        for name in counters:
            assert counters[name][:2] == counters[name][3][:2]
        assert counters["bys7"][:2] == (False, False)
        assert counters["AAALISAAAA"][:2] == (False, False)
        assert counters["bys7"][3][2:] == (1, 0, 0)
        assert counters["AAALISAAAA"][3][2:] == (1, 0, 1)

    assert_all_player_hud_counters()
    database.rebuild_cache(None, None, "HudCache")
    assert {name: stored_player_rows()[name] for name in expected} == expected
    assert hud_counters() == (0, 0, 1, 0, 0)
    assert_all_player_hud_counters()
    database.disconnect()


def test_squeeze_and_four_bet_responses_match_hud_cache_after_rebuild(tmp_path: Path) -> None:
    """Ordinary squeeze responses and a cold 4-bet survive persistence and rebuild."""
    scenarios = (
        ("ordinary-squeeze-response", "261999999990", ORDINARY_SQUEEZE_RESPONSE),
        ("cold-four-bet", "99000000010", COLD_FOUR_BET_RESPONSE),
    )
    for label, hand_id, hand_text in scenarios:
        directory = tmp_path / label
        directory.mkdir()
        hand_path = directory / "hand.txt"
        hand_path.write_text(hand_text, encoding="utf-8")
        config = _config(directory)
        database = Database(config)
        database.recreate_tables()
        importer = Importer(caller=None, settings={"testData": False, "threads": 1}, config=config, sql=None)
        importer.database = database
        importer.addImportFile(str(hand_path), "PokerStars", source_declaration=NATIVE_STARS)
        importer.runImport()

        cursor = database.get_cursor()
        rows = cursor.execute(
            """SELECT p.name, hp.street0_FoldToSqueezeChance, hp.street0_FoldToSqueezeDone,
                      hp.enum_p_squeeze_action, hp.enum_p_4bet_action,
                      sum(hc.street0_FoldToSqueezeChance), sum(hc.street0_FoldToSqueezeDone),
                      sum(hc.cnt_p_face_4bet), sum(hc.cnt_p_call_4bet), sum(hc.cnt_p_raise_4bet)
               FROM HandsPlayers hp
               JOIN Hands h ON h.id = hp.handId
               JOIN Players p ON p.id = hp.playerId
               LEFT JOIN HudCache hc ON hc.playerId = hp.playerId
               WHERE h.siteHandNo = ?
               GROUP BY p.name, hp.street0_FoldToSqueezeChance, hp.street0_FoldToSqueezeDone,
                        hp.enum_p_squeeze_action, hp.enum_p_4bet_action""",
            (hand_id,),
        ).fetchall()

        def compact_rows(result_rows):
            result = {}
            for name, squeeze_chance, squeeze_done, squeeze_action, four_bet_action, *hud in result_rows:
                result[name] = (
                    bool(squeeze_chance), bool(squeeze_done), squeeze_action, four_bet_action,
                    tuple(int(value or 0) for value in hud),
                )
            return result

        imported = compact_rows(rows)
        assert imported
        for value in imported.values():
            assert value[0:2] == value[4][0:2]
        database.rebuild_cache(None, None, "HudCache")
        rebuilt_rows = cursor.execute(
            """SELECT p.name, hp.street0_FoldToSqueezeChance, hp.street0_FoldToSqueezeDone,
                      hp.enum_p_squeeze_action, hp.enum_p_4bet_action,
                      sum(hc.street0_FoldToSqueezeChance), sum(hc.street0_FoldToSqueezeDone),
                      sum(hc.cnt_p_face_4bet), sum(hc.cnt_p_call_4bet), sum(hc.cnt_p_raise_4bet)
               FROM HandsPlayers hp
               JOIN Hands h ON h.id = hp.handId
               JOIN Players p ON p.id = hp.playerId
               LEFT JOIN HudCache hc ON hc.playerId = hp.playerId
               WHERE h.siteHandNo = ?
               GROUP BY p.name, hp.street0_FoldToSqueezeChance, hp.street0_FoldToSqueezeDone,
                        hp.enum_p_squeeze_action, hp.enum_p_4bet_action""",
            (hand_id,),
        ).fetchall()
        rebuilt = compact_rows(rebuilt_rows)
        assert rebuilt == imported
        database.disconnect()


@pytest.mark.parametrize("server", ["sqlite", "postgresql", "mysql"])
def test_every_key_the_import_writes_can_be_rebuilt(server) -> None:
    for keys in ([*CACHE_KEYS, *HUDCACHE_EXTRA_KEYS], SESSION_CACHE_KEYS):
        insert, select = rebuild_stat_columns(server, keys)
        assert insert.count(",") == select.count("\n") == len(keys)


def test_a_key_the_rebuild_cannot_compute_is_refused() -> None:
    with pytest.raises(ValueError, match="notAColumn"):
        rebuild_stat_columns("sqlite", ["n", "notAColumn"])


def test_postgresql_sums_booleans_as_integers() -> None:
    _insert, select = rebuild_stat_columns("postgresql", ["street0VPI", "totalProfit"])

    assert "sum(CAST(hp.street0VPI AS integer))" in select
    assert "sum(hp.totalProfit)" in select


def test_the_action_enum_counters_follow_the_import() -> None:
    """faced counts F, C and R, as action_enum_stats.derive_counters does."""
    faced = next(key for key in ACTION_ENUM_CACHE_KEYS if key.startswith("cnt_p_face_"))
    _insert, select = rebuild_stat_columns("sqlite", [faced])

    assert "in ('F', 'C', 'R')" in select


def test_unknown_historical_limp_rows_are_excluded_from_both_sides_of_rebuild() -> None:
    keys = ["street0OpenLimp", "street0OpenLimpChance", "cnt_gp_limp"]
    expressions = stat_expressions("sqlite", keys)
    assert expressions == [
        "sum(case when hp.street0OpenLimpChance is not null then hp.street0OpenLimp else 0 end)",
        "sum(hp.street0OpenLimpChance)",
        "sum(case when hp.street0OpenLimpChance is not null then hp.cnt_gp_limp else 0 end)",
    ]
    connection = sqlite3.connect(":memory:")
    connection.execute(
        "CREATE TABLE HandsPlayers (street0OpenLimp INT, street0OpenLimpChance INT, cnt_gp_limp INT)",
    )
    # A legacy hand has numerator values but no denominator. Two new hands have
    # known opportunities; only their numerator and denominator may be summed.
    connection.executemany(
        "INSERT INTO HandsPlayers VALUES (?, ?, ?)",
        [(1, None, 1), (0, 1, 0), (1, 1, 1)],
    )
    query = (
        "SELECT sum(case when hp.street0OpenLimpChance is not null then hp.street0OpenLimp else 0 end), "
        "sum(hp.street0OpenLimpChance), "
        "sum(case when hp.street0OpenLimpChance is not null then hp.cnt_gp_limp else 0 end) "
        "FROM HandsPlayers hp"
    )
    assert connection.execute(query).fetchone() == (1, 2, 1)

    connection.execute("UPDATE HandsPlayers SET street0OpenLimpChance = NULL")
    assert connection.execute(query).fetchone() == (0, None, 0)
    connection.close()


TWISTER_DAYS = "SELECT DISTINCT styleKey FROM HudCache WHERE tourneyTypeId IS NOT NULL ORDER BY styleKey"
STYLE_KEYS = "SELECT DISTINCT styleKey FROM HudCache ORDER BY styleKey"
NEW_YORK = pytz.timezone("America/New_York")


def test_a_rebuild_puts_each_hand_in_the_import_s_day_across_seasons(tmp_path, monkeypatch) -> None:
    """HudCache buckets a hand into the player's day, at the UTC offset of the hand's own date (#600).

    In New York the files fall in winter time (2009-11), on either side of the
    2013 change and in summer time (2014-04), so the rebuild's offset is a CASE
    over the changes. The Twister hands start at 00:57 UTC: 20:57 the day
    before in New York. The zone is pinned with pytz, so the check is the same
    on every runner.
    """
    monkeypatch.setattr(hud_day, "local_offset", lambda utc: pytz.utc.localize(utc).astimezone(NEW_YORK).utcoffset())
    config = _config(tmp_path)
    Database(config).recreate_tables()
    db = Database(config)
    importer = Importer(caller=None, settings={"testData": False, "threads": 1}, config=config, sql=None)
    importer.database = db
    for path in FILES:
        _add_fixture(importer, path)
    importer.runImport()
    database = Database(config)
    imported = _rows(database, "HudCache")
    cursor = database.get_cursor()
    cursor.execute(TWISTER_DAYS)
    assert cursor.fetchall() == [("d140406",)]
    assert "CASE" in database._hud_day_minutes()

    database.rebuild_cache(None, None, "HudCache")

    _assert_same_rows(_rows(database, "HudCache"), imported)


_COUNT_QUERIES = {
    "HudCache": "SELECT count(*) FROM HudCache",
}


def _committed_count(db: Database, table: str) -> int:
    """Rows another connection sees, i.e. what is committed to the file."""
    other = sqlite3.connect(db.db_path)
    try:
        return other.execute(_COUNT_QUERIES[table]).fetchone()[0]
    finally:
        other.close()


def test_a_failed_rebuild_leaves_the_cache_as_it_was(database, monkeypatch) -> None:
    """The clear is not committed before the inserts: a failure in between keeps the old rows (#969)."""
    before = _committed_count(database, "HudCache")
    assert before

    def fail(*args, **kwargs):
        msg = "disk I/O error"
        raise RuntimeError(msg)

    monkeypatch.setattr(Database, "_rebuild_tourney_cache", fail)

    with pytest.raises(RuntimeError):
        database.rebuild_cache(None, None, "HudCache")

    assert _committed_count(database, "HudCache") == before
    assert len(_rows(database, "HudCache")) == before


def test_the_clear_is_not_visible_to_others_before_the_end(database, monkeypatch) -> None:
    """While the inserts run, the committed file still holds the old rows."""
    before = _committed_count(database, "HudCache")
    seen: list[int] = []
    real = Database._rebuild_tourney_cache

    def spy(self, *args, **kwargs):
        seen.append(_committed_count(self, "HudCache"))
        return real(self, *args, **kwargs)

    monkeypatch.setattr(Database, "_rebuild_tourney_cache", spy)

    database.rebuild_cache(None, None, "HudCache")

    assert seen == [before]


def test_rebuild_caches_is_one_transaction(database, monkeypatch) -> None:
    """A failure while the sessions are rebuilt also undoes the HUD cache rebuild."""
    before = _committed_count(database, "HudCache")
    database.callHud = True
    database.cacheSessions = True

    def fail(*args, **kwargs):
        msg = "disk I/O error"
        raise RuntimeError(msg)

    monkeypatch.setattr(Database, "rebuild_sessions", fail)

    with pytest.raises(RuntimeError):
        database.rebuild_caches()

    assert _committed_count(database, "HudCache") == before
