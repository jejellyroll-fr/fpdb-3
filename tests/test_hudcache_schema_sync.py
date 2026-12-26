#!/usr/bin/env python3
"""Regression tests for the HudCache schema/keys/SQL sync — GitHub issue #134.

Three drifts broke HudCache population (so the HUD had no aggregated stats):
  1. ``street0OpenLimpChance`` was in ``CACHE_KEYS`` but DerivedStats never
     produced it -> ``storeHudCache`` raised ``KeyError``.
  2. ``insert_hudcache`` named 124 columns but supplied only 121 placeholders.
  3. ``update_hudcache`` was missing 3 trailing SET columns.

The structural tests below catch any future drift between ``CACHE_KEYS``,
``insert_hudcache`` and ``update_hudcache``.
"""

import re
import sqlite3
from contextlib import closing
from decimal import Decimal as D
from pathlib import Path
from types import SimpleNamespace

import pytest

import fpdb_3_legacy.Database as Database
import fpdb_3_legacy.SQL as SQL
from fpdb_3_legacy.derived_stats_preflop import _positive_preflop_call_decisions
from fpdb_3_legacy.DerivedStats import DerivedStats
from fpdb_3_legacy.PokerStarsToFpdb import PokerStars
from fpdb_3_legacy.sql_schema_hand_player import hand_player_schema_queries
from fpdb_3_legacy.sql_schema_hud_cache import hud_cache_schema_queries

KEY_COLUMNS = 6  # gametypeId, playerId, seats, position, tourneyTypeId, styleKey


def test_stud_bring_in_sets_positive_call_price_for_following_actions():
    hand = SimpleNamespace(gametype={}, actions={"BLINDSANTES": []})
    actions = [("bring-in", "bringin", D("0.02")), ("caller", "calls", D("0.02"))]

    assert _positive_preflop_call_decisions(hand, actions) == [False, True]


class MockConfig:
    def get_import_parameters(self) -> dict:
        return {
            "saveActions": True,
            "callFpdbHud": False,
            "cacheSessions": False,
            "publicDB": False,
            "importFilters": [],
            "handCount": 0,
            "fastFold": False,
            "ringFilter": True,
            "tourneyFilter": True,
        }

    def get_site_id(self, sitename: str) -> int:
        return 32


# A hand where UTG is the first to act and open-limps (calls an unraised pot).
OPEN_LIMP_HAND = """PokerStars Hand #100000000001:  Hold'em No Limit ($0.05/$0.10 USD) - 2024/01/01 12:00:00 ET
Table 'TestLimp' 6-max Seat #1 is the button
Seat 1: Btn ($10 in chips)
Seat 2: SB ($10 in chips)
Seat 3: BB ($10 in chips)
Seat 4: UTG ($10 in chips)
Seat 5: MP ($10 in chips)
Seat 6: CO ($10 in chips)
SB: posts small blind $0.05
BB: posts big blind $0.10
*** HOLE CARDS ***
Dealt to UTG [As Ks]
UTG: calls $0.10
MP: folds
CO: folds
Btn: folds
SB: folds
BB: checks
*** FLOP *** [2c 7d 9h]
BB: checks
UTG: checks
*** TURN *** [2c 7d 9h] [3s]
BB: checks
UTG: checks
*** RIVER *** [2c 7d 9h 3s] [4c]
BB: checks
UTG: checks
*** SHOW DOWN ***
UTG: shows [As Ks] (high card Ace)
BB: shows [Qh Jh] (high card Queen)
UTG collected $0.20 from pot
*** SUMMARY ***
Total pot $0.20 | Rake $0
Board [2c 7d 9h 3s 4c]
Seat 4: UTG showed [As Ks] and won ($0.20) with high card Ace"""


class TestDerivedStatsOpenLimpChance:
    """DerivedStats must produce street0OpenLimpChance (CACHE_KEYS depends on it)."""

    def _stats(self):
        parser = PokerStars(config=MockConfig())

        def mock_read_file() -> bool:
            parser.obs = OPEN_LIMP_HAND
            parser.index = 0
            return True

        parser.readFile = mock_read_file
        hand = parser.processHand(parser.allHandsAsList()[0])
        stats = DerivedStats()
        stats.getStats(hand)
        return stats.handsplayers

    def _stats_for(self, history: str):
        parser = PokerStars(config=MockConfig())
        parser.readFile = lambda: setattr(parser, "obs", history) is None or True
        parser.index = 0
        hand = parser.processHand(parser.allHandsAsList()[0])
        stats = DerivedStats()
        stats.getStats(hand)
        return stats.handsplayers

    def test_both_blind_post_then_free_check_keeps_rfi_but_not_limp_chance(self) -> None:
        stats = DerivedStats()
        stats.handsplayers = {
            "BB": {"sitout": False, "position": "S", "street0OpenLimpChance": False},
            "UTG": {"sitout": False, "position": "1", "street0OpenLimpChance": False},
        }
        hand = SimpleNamespace(
            handid="both-blinds",
            gametype={"base": "hold", "bb": D("1.0")},
            actionStreets=("BLINDSANTES", "PREFLOP"),
            actions={
                "BLINDSANTES": [("BB", "both", D("1.0"), False)],
                "PREFLOP": [("BB", "checks"), ("UTG", "calls", D("1.0"), False)],
            },
        )

        stats.calcSteals(hand)

        assert stats.handsplayers["BB"]["raiseFirstInChance"] is True
        assert stats.handsplayers["BB"]["street0OpenLimpChance"] is False
        assert stats.handsplayers["UTG"]["street0OpenLimpChance"] is True

    @staticmethod
    def _assert_extra_bb_decisions(parsed_by_id) -> None:
        expected_limp_seats = {
            "35824123646": 3,
            "35824195938": 3,
            "35824693077": 6,
            "35824834814": 5,
        }
        for hand_id, expected_seat in expected_limp_seats.items():
            hand, hp = parsed_by_id[hand_id]
            name_at_seat = {seat: name for seat, name, *_ in hand.players}
            caller = next(action[0] for action in hand.actions[hand.actionStreets[1]] if action[1] == "calls")
            assert caller == name_at_seat[expected_seat]
            assert hp[caller]["street0OpenLimpChance"] is True
            assert hp[caller]["street0OpenLimp"] is True

        free_check_hands = {
            "35824123646": 2,
            "35824195938": 2,
            "35824693077": 3,
            "35824834814": 3,
            "35825152132": 3,
        }
        for hand_id, expected_seat in free_check_hands.items():
            hand, hp = parsed_by_id[hand_id]
            name_at_seat = {seat: name for seat, name, *_ in hand.players}
            poster = name_at_seat[expected_seat]
            assert any(
                action[0] == poster and action[1] == "big blind" for action in hand.actions.get("BLINDSANTES", [])
            )
            assert any(action[0] == poster and action[1] == "checks" for action in hand.actions[hand.actionStreets[1]])
            assert hp[poster]["raiseFirstInChance"] is True
            assert hp[poster]["street0OpenLimpChance"] is False

    @staticmethod
    def _assert_expected_sb_identity(parsed_by_id) -> None:
        expected_sb_hand_seats = {
            "35824248670": 5,
            "35824327130": 5,
            "35824379534": 5,
            "35824510640": 5,
        }
        expected_sb_names = set()
        for hand_id, expected_seat in expected_sb_hand_seats.items():
            hand, hp = parsed_by_id[hand_id]
            name = {seat: name for seat, name, *_ in hand.players}[expected_seat]
            expected_sb_names.add(name)
            assert hp[name]["position"] == "S"
            assert hp[name]["street0OpenLimpChance"] is True
            assert hp[name]["street0OpenLimp"] is True
        assert len(expected_sb_names) == 1
        expected_sb_name = expected_sb_names.pop()
        sb_totals = [0, 0]
        for _, hp in parsed_by_id.values():
            if expected_sb_name in hp and hp[expected_sb_name]["position"] == "S":
                sb_totals[0] += int(bool(hp[expected_sb_name]["street0OpenLimp"]))
                sb_totals[1] += int(bool(hp[expected_sb_name]["street0OpenLimpChance"]))
        assert sb_totals == [4, 4]

    def test_open_limp_chance_key_present_for_all_players(self) -> None:
        """Every player dict must carry the key (else storeHudCache KeyErrors)."""
        hp = self._stats()
        for player, pdata in hp.items():
            assert "street0OpenLimpChance" in pdata, f"{player} missing street0OpenLimpChance"

    @pytest.mark.parametrize("backend", ("mysql", "postgresql", "sqlite"))
    def test_check_raise_v2_fields_exist_in_both_persistent_schemas(self, backend: str) -> None:
        v2_columns = [
            f"street{street}CheckRaise{suffix}V2"
            for street in range(1, 5)
            for suffix in ("Chance", "Done")
        ]
        hand_player_ddl = hand_player_schema_queries(backend)["createHandsPlayersTable"]
        hud_cache_ddl = hud_cache_schema_queries(backend)["createHudCacheTable"]
        assert all(column in hand_player_ddl for column in v2_columns)
        assert all(column in hud_cache_ddl for column in v2_columns)

    def test_open_limper_has_chance_and_done(self) -> None:
        """UTG open-limps an unraised pot: both chance and done are True."""
        hp = self._stats()
        assert hp["UTG"]["street0OpenLimpChance"] is True
        assert hp["UTG"]["street0OpenLimp"] is True

    def test_player_after_open_limp_has_no_chance(self) -> None:
        """MP acts after the pot was opened by the limp: no open-limp chance."""
        hp = self._stats()
        assert hp["MP"]["street0OpenLimpChance"] is False

    def test_cold_call_after_raise_is_not_an_open_limp(self) -> None:
        history = OPEN_LIMP_HAND.replace(
            "UTG: calls $0.10\nMP: folds",
            "UTG: raises $0.20 to $0.30\nMP: calls $0.30",
        )
        hp = self._stats_for(history)
        assert hp["UTG"]["street0OpenLimp"] is False
        assert hp["MP"]["street0OpenLimp"] is False
        assert hp["MP"]["street0OpenLimpChance"] is False

    def test_isolation_raise_and_later_call_preserve_original_open_limp(self) -> None:
        history = OPEN_LIMP_HAND.replace(
            "UTG: calls $0.10\nMP: folds",
            "UTG: calls $0.10\nMP: raises $0.20 to $0.30\nUTG: calls $0.20",
        )
        hp = self._stats_for(history)
        assert hp["UTG"]["street0OpenLimpChance"] is True
        assert hp["UTG"]["street0OpenLimp"] is True
        assert hp["MP"]["street0OpenLimpChance"] is False
        assert hp["MP"]["street0OpenLimp"] is False

    def test_stars_fixture_open_limp_totals_and_additional_bb_hands(self) -> None:
        fixture = Path(__file__).parents[1] / "regression-test-files/cash/Stars/Flop/NLHE-6max-USD-0.05-0.10-200911.txt"
        parser = PokerStars(config=MockConfig())
        parser.obs = fixture.read_text(errors="replace")
        parser.index = 0
        parser.readFile = lambda: True

        totals = {
            "standard": {
                "hands": 0,
                "opportunities": 0,
                "raise_first_in": 0,
                "done": 0,
                "gp_limp_opportunities": 0,
                "gp_open_opportunities": 0,
                "gp_done": 0,
            },
            "additional_bb": {
                "hands": 0,
                "opportunities": 0,
                "raise_first_in": 0,
                "done": 0,
                "gp_limp_opportunities": 0,
                "gp_open_opportunities": 0,
                "gp_done": 0,
            },
        }
        parsed_by_id = {}
        for raw_hand in parser.allHandsAsList():
            hand = parser.processHand(raw_hand)
            stats = DerivedStats()
            stats.getStats(hand)
            hp = stats.handsplayers
            extra_bb = sum(action[1] == "big blind" for action in hand.actions.get("BLINDSANTES", [])) > 1
            group = "additional_bb" if extra_bb else "standard"
            totals[group]["hands"] += 1
            totals[group]["opportunities"] += sum(bool(player.get("street0OpenLimpChance")) for player in hp.values())
            totals[group]["raise_first_in"] += sum(bool(player.get("raiseFirstInChance")) for player in hp.values())
            totals[group]["done"] += sum(bool(player.get("street0OpenLimp")) for player in hp.values())
            totals[group]["gp_limp_opportunities"] += sum(
                bool(player.get("street0OpenLimpChance")) for player in hp.values()
            )
            totals[group]["gp_open_opportunities"] += sum(bool(player.get("cnt_gp_open_opp")) for player in hp.values())
            totals[group]["gp_done"] += sum(bool(player.get("cnt_gp_limp")) for player in hp.values())
            parsed_by_id[str(hand.handid)] = (hand, hp)

        assert totals["standard"] == {
            "hands": 72,
            "opportunities": 216,
            "raise_first_in": 216,
            "done": 28,
            "gp_limp_opportunities": 216,
            "gp_open_opportunities": 216,
            "gp_done": 28,
        }
        assert totals["additional_bb"] == {
            "hands": 6,
            "opportunities": 14,
            "raise_first_in": 20,
            "done": 4,
            "gp_limp_opportunities": 14,
            "gp_open_opportunities": 20,
            "gp_done": 4,
        }

        self._assert_extra_bb_decisions(parsed_by_id)
        self._assert_expected_sb_identity(parsed_by_id)

        cold_call_hand, cold_call_hp = parsed_by_id["35824166461"]
        actions = cold_call_hand.actions[cold_call_hand.actionStreets[1]]
        raise_index = next(index for index, action in enumerate(actions) if action[1] == "raises")
        callers_after_raise = {action[0] for action in actions[raise_index + 1 :] if action[1] == "calls"}
        assert callers_after_raise
        assert all(not cold_call_hp[player]["street0OpenLimp"] for player in callers_after_raise)

        limp_raise_call_hand, limp_raise_call_hp = parsed_by_id["35824262964"]
        actions = limp_raise_call_hand.actions[limp_raise_call_hand.actionStreets[1]]
        first_caller = next(action[0] for action in actions if action[1] == "calls")
        assert any(action[0] == first_caller and action[1] == "calls" for action in actions[1:])
        assert limp_raise_call_hp[first_caller]["street0OpenLimpChance"] is True
        assert limp_raise_call_hp[first_caller]["street0OpenLimp"] is True


class TestHudCacheQuerySync:
    """insert_hudcache / update_hudcache must stay aligned with CACHE_KEYS."""

    def setup_method(self) -> None:
        self.sql = SQL.Sql(db_server="sqlite")
        # HudCache has the shared CACHE_KEYS plus its own HUDCACHE_EXTRA_KEYS
        # (turn delayed-cbet / probe), appended after the CACHE_KEYS values.
        self.n_keys = len(Database.CACHE_KEYS) + len(Database.HUDCACHE_EXTRA_KEYS)

    def test_insert_hudcache_columns_match_values(self) -> None:
        query = self.sql.query["insert_hudcache"]
        col_block = re.search(r"\((.*?)\)\s*values", query, re.IGNORECASE | re.DOTALL)
        n_columns = len([c for c in col_block.group(1).split(",") if c.strip()])
        n_placeholders = query.count("?") + query.count("%s")

        expected = self.n_keys + KEY_COLUMNS
        assert n_columns == expected, f"insert_hudcache has {n_columns} columns, expected {expected}"
        assert n_placeholders == expected, f"insert_hudcache has {n_placeholders} placeholders, expected {expected}"

    def test_update_hudcache_set_count_matches_cache_keys(self) -> None:
        query = self.sql.query["update_hudcache"]
        # Each stat column adds its value to itself; nullable counters wrap either side in COALESCE.
        updated = re.findall(
            r"(\w+)\s*=\s*(?:COALESCE\(\1,\s*0\)|\1)\s*\+\s*(?:COALESCE\((?:\?|%s),\s*0\)|\?|%s)", query
        )
        expected = [*Database.CACHE_KEYS, *Database.HUDCACHE_EXTRA_KEYS]
        # Values are bound by position, so the order matters as much as the count.
        assert [column.lower() for column in updated] == [key.lower() for key in expected]

    def test_new_limp_opportunities_can_accumulate_after_unknown_cache_history(self) -> None:
        query = self.sql.query["update_hudcache"]
        assert "street0OpenLimpChance=COALESCE(street0OpenLimpChance, 0)+?" in query

    def test_aggregated_stats_query_is_sqlite_compatible(self) -> None:
        """get_stats_from_hand_aggregated must not use PostgreSQL-only syntax.

        The RFI-by-position columns used `hc.position::text` (a PostgreSQL
        cast), which made the whole HUD stats query fail on SQLite with
        `unrecognized token: ":"`.
        """
        query = self.sql.query["get_stats_from_hand_aggregated"]
        assert "::" not in query, "get_stats_from_hand_aggregated uses a PostgreSQL :: cast"

    def test_aggregated_stats_query_uses_letter_positions(self) -> None:
        """RFI-by-position CASEs must match the D/C/M/E buckets storeHudCache writes."""
        query = self.sql.query["get_stats_from_hand_aggregated"]
        for bucket in ("'D'", "'C'", "'M'", "'E'"):
            assert f"hc.position = {bucket}" in query, f"missing position bucket {bucket}"

    def test_store_hands_players_columns_match_values(self) -> None:
        """store_hands_players columns/placeholders must match HANDS_PLAYERS_KEYS (+ handId, playerId)."""
        query = self.sql.query["store_hands_players"]
        col_block = re.search(r"\((.*?)\)\s*values", query, re.IGNORECASE | re.DOTALL)
        n_columns = len([c for c in col_block.group(1).split(",") if c.strip()])
        n_placeholders = query.count("?") + query.count("%s")

        expected = len(Database.HANDS_PLAYERS_KEYS) + 2  # handId, playerId
        assert n_columns == expected, f"store_hands_players has {n_columns} columns, expected {expected}"
        assert n_placeholders == expected, f"store_hands_players has {n_placeholders} placeholders, expected {expected}"

    def test_store_hands_players_sqlite_insert_executes(self) -> None:
        """The generated SQLite insert must be syntactically valid, not just count-aligned."""
        with closing(sqlite3.connect(":memory:")) as conn:
            conn.execute(self.sql.query["createHandsPlayersTable"])
            values = [0] * (len(Database.HANDS_PLAYERS_KEYS) + 2)

            conn.execute(self.sql.query["store_hands_players"], values)

            assert conn.execute("SELECT COUNT(*) FROM HandsPlayers").fetchone()[0] == 1

    def test_ensure_hudcache_columns_repairs_old_sqlite_schema(self) -> None:
        """Older databases must be upgraded in place when CACHE_KEYS gains columns."""
        with closing(sqlite3.connect(":memory:")) as conn:
            conn.execute(
                """
                CREATE TABLE HudCache (
                    id INTEGER PRIMARY KEY,
                    gametypeId INT,
                    playerId INT,
                    seats INT,
                    position TEXT,
                    tourneyTypeId INT,
                    styleKey TEXT,
                    n INT DEFAULT 0
                )
                """,
            )

            db = Database.Database.__new__(Database.Database)
            db.backend = Database.Database.SQLITE
            db.connection = conn
            db._in_transaction = 0

            db.ensure_hudcache_columns()

            columns = {row[1] for row in conn.execute("PRAGMA table_info(HudCache)")}
            missing = [column for column in Database.CACHE_KEYS if column not in columns]
            assert not missing

    def test_ensure_handsplayers_columns_repairs_old_sqlite_schema(self) -> None:
        """Older databases must gain new HandsPlayers stat columns before inserts run."""
        with closing(sqlite3.connect(":memory:")) as conn:
            conn.execute(
                """
                CREATE TABLE HandsPlayers (
                    id INTEGER PRIMARY KEY,
                    handId INT,
                    playerId INT,
                    startCash INT DEFAULT 0
                )
                """,
            )
            conn.execute("INSERT INTO HandsPlayers (handId, playerId, startCash) VALUES (1, 2, 100)")

            db = Database.Database.__new__(Database.Database)
            db.backend = Database.Database.SQLITE
            db.connection = conn
            db._in_transaction = 0

            db.ensure_handsplayers_columns()

            columns = {row[1] for row in conn.execute("PRAGMA table_info(HandsPlayers)")}
            missing = [column for column in Database.HANDS_PLAYERS_KEYS if column not in columns]
            assert not missing
            # Existing rows cannot be backfilled from RFI without fabricating
            # call opportunities for free BB checks. Keep them unknown until
            # a deliberate reimport or historical repair.
            assert conn.execute("SELECT street0OpenLimpChance FROM HandsPlayers WHERE handId = 1").fetchone()[0] is None

    def test_legacy_hudcache_limp_values_are_invalidated_when_denominator_is_added(self) -> None:
        """Old cache chance aliases RFI and cannot be mixed with new limp rows."""
        with closing(sqlite3.connect(":memory:")) as conn:
            conn.execute(
                "CREATE TABLE HandsPlayers (id INTEGER PRIMARY KEY, handId INT, playerId INT, startCash INT DEFAULT 0)",
            )
            conn.execute("INSERT INTO HandsPlayers (handId, playerId) VALUES (1, 2)")
            conn.execute(
                """CREATE TABLE HudCache (
                    id INTEGER PRIMARY KEY, playerId INT, gametypeId INT, siteId INT,
                    street0OpenLimpChance INT, street0OpenLimp INT, cnt_gp_limp INT
                )""",
            )
            conn.execute(
                """INSERT INTO HudCache
                   (playerId, gametypeId, siteId, street0OpenLimpChance, street0OpenLimp, cnt_gp_limp)
                   VALUES (2, 1, 1, 19, 4, 4)""",
            )

            db = Database.Database.__new__(Database.Database)
            db.backend = Database.Database.SQLITE
            db.connection = conn
            db._in_transaction = 0
            db.ensure_hudcache_columns()
            db.ensure_handsplayers_columns()

            cache = conn.execute(
                "SELECT street0OpenLimpChance, street0OpenLimp, cnt_gp_limp FROM HudCache",
            ).fetchone()
            assert cache == (None, 0, 0)
            assert conn.execute("SELECT street0OpenLimpChance FROM HandsPlayers").fetchone()[0] is None
            conn.execute(
                "UPDATE HudCache SET street0OpenLimpChance = 2, street0OpenLimp = 1, cnt_gp_limp = 1",
            )
            db.ensure_handsplayers_columns()
            assert conn.execute(
                "SELECT street0OpenLimpChance, street0OpenLimp, cnt_gp_limp FROM HudCache",
            ).fetchone() == (2, 1, 1)

    def test_legacy_limp_cache_invalidation_retries_after_a_failed_update(self) -> None:
        with closing(sqlite3.connect(":memory:")) as conn:
            conn.execute("CREATE TABLE HandsPlayers (id INTEGER PRIMARY KEY, handId INT, playerId INT)")
            conn.execute(
                "CREATE TABLE HudCache (id INTEGER PRIMARY KEY, street0OpenLimpChance INT, "
                "street0OpenLimp INT, cnt_gp_limp INT)"
            )
            conn.execute("INSERT INTO HudCache VALUES (1, 19, 4, 4)")
            conn.execute(
                "CREATE TRIGGER reject_limp_cache_update BEFORE UPDATE ON HudCache "
                "BEGIN SELECT RAISE(FAIL, 'cache locked'); END"
            )

            db = Database.Database.__new__(Database.Database)
            db.backend = Database.Database.SQLITE
            db.connection = conn
            db._in_transaction = 0
            db.ensure_hudcache_columns()
            db.ensure_handsplayers_columns()

            assert conn.execute("SELECT street0OpenLimpChance, street0OpenLimp, cnt_gp_limp FROM HudCache").fetchone() == (
                19,
                4,
                4,
            )
            assert conn.execute(
                "SELECT value FROM AnalyticsMeta WHERE name = 'limp_opportunity_cache_invalidation_v1'",
            ).fetchone() is None

            conn.execute("DROP TRIGGER reject_limp_cache_update")
            db.ensure_handsplayers_columns()
            assert conn.execute("SELECT street0OpenLimpChance, street0OpenLimp, cnt_gp_limp FROM HudCache").fetchone() == (
                None,
                0,
                0,
            )
            assert conn.execute(
                "SELECT value FROM AnalyticsMeta WHERE name = 'limp_opportunity_cache_invalidation_v1'",
            ).fetchone() == ("1",)

    @pytest.mark.parametrize("backend", ("mysql", "postgresql", "sqlite"))
    def test_open_limp_opportunity_is_in_each_supported_schema(self, backend: str) -> None:
        ddl = hand_player_schema_queries(backend)["createHandsPlayersTable"]
        assert "street0OpenLimpChance" in ddl

    @pytest.mark.parametrize(
        ("backend", "expected"),
        (("sqlite", "BOOLEAN"), ("postgresql", "BOOLEAN"), ("mysql", "INT")),
    )
    def test_legacy_migration_uses_the_fresh_schema_type(self, backend: str, expected: str, monkeypatch) -> None:
        from fpdb_3_legacy import analytics_lifecycle

        db = Database.Database.__new__(Database.Database)
        db.backend = {
            "sqlite": Database.Database.SQLITE,
            "postgresql": Database.Database.PGSQL,
            "mysql": Database.Database.MYSQL_INNODB,
        }[backend]
        captured: dict = {}
        db._get_table_columns = lambda _table: {"street0OpenLimpChance"}
        db._ensure_table_columns = lambda _table, definitions: captured.update(definitions)
        db._repair_check_raise_v2_types = lambda: None
        monkeypatch.setattr(analytics_lifecycle, "ensure_analytics_meta", lambda _db: None)
        monkeypatch.setattr(
            analytics_lifecycle,
            "_read_meta",
            lambda _db: {"limp_opportunity_cache_invalidation_v1": "1"},
        )

        db.ensure_handsplayers_columns()

        assert captured["street0OpenLimpChance"] == expected
        if backend == "postgresql":
            from fpdb_3_legacy.database_migrations import CHECK_RAISE_V2_COLUMNS

            assert all(captured[column] == "BOOLEAN" for column in CHECK_RAISE_V2_COLUMNS)

    def test_postgresql_lowercase_column_name_does_not_repeat_cache_invalidation(self, monkeypatch) -> None:
        from fpdb_3_legacy import analytics_lifecycle

        db = Database.Database.__new__(Database.Database)
        db.backend = Database.Database.PGSQL
        db._get_table_columns = lambda _table: {"street0openlimpchance"}
        db._ensure_table_columns = lambda _table, _definitions: None
        db._repair_check_raise_v2_types = lambda: None
        db.get_cursor = lambda: pytest.fail("existing PostgreSQL column must not invalidate cache again")
        monkeypatch.setattr(analytics_lifecycle, "ensure_analytics_meta", lambda _db: None)
        monkeypatch.setattr(
            analytics_lifecycle,
            "_read_meta",
            lambda _db: {"limp_opportunity_cache_invalidation_v1": "1"},
        )

        db.ensure_handsplayers_columns()

    def test_check_raise_v2_columns_migrate_idempotently_without_rewriting_old_rows(self) -> None:
        """The versioned counters are additive and old rows start at zero."""
        from fpdb_3_legacy.database_caches import CACHE_KEYS
        from fpdb_3_legacy.database_migrations import HANDS_PLAYERS_KEYS

        v2_columns = [
            f"street{street}CheckRaise{suffix}V2"
            for street in range(1, 5)
            for suffix in ("Chance", "Done")
        ]
        with closing(sqlite3.connect(":memory:")) as conn:
            conn.execute("CREATE TABLE HandsPlayers (id INTEGER PRIMARY KEY, handId INT, playerId INT)")
            conn.execute("INSERT INTO HandsPlayers (handId, playerId) VALUES (10, 20)")
            conn.execute("CREATE TABLE HudCache (id INTEGER PRIMARY KEY, playerId INT)")
            conn.execute("INSERT INTO HudCache (playerId) VALUES (20)")
            db = Database.Database.__new__(Database.Database)
            db.backend = Database.Database.SQLITE
            db.connection = conn
            db._in_transaction = 0

            for _ in range(2):
                db.ensure_hudcache_columns()
                db.ensure_handsplayers_columns()

            hp_columns = {row[1] for row in conn.execute("PRAGMA table_info(HandsPlayers)")}
            hud_columns = {row[1] for row in conn.execute("PRAGMA table_info(HudCache)")}
            assert set(v2_columns) <= set(HANDS_PLAYERS_KEYS) <= hp_columns
            assert set(v2_columns) <= set(CACHE_KEYS) <= hud_columns
            assert conn.execute(
                "SELECT street1CheckRaiseChanceV2, street1CheckRaiseDoneV2 FROM HandsPlayers WHERE handId = 10",
            ).fetchone() == (0, 0)
            assert conn.execute(
                "SELECT street1CheckRaiseChanceV2, street1CheckRaiseDoneV2 FROM HudCache WHERE playerId = 20",
            ).fetchone() == (0, 0)


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
