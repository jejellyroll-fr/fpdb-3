"""Consumers of the NULL-stakes DB feed (#1311 follow-up; review threads on #1336).

The #1311 fix stores NULL smallBlind/bigBlind for hands whose text states no
blind level. These tests pin the consumers of that feed:

- the Limits filter stake keys (``"Nonefl"``) must parse, label and compile to
  SQL instead of raising ``ValueError`` (review thread P1: every report using
  ``<limit_test>`` crashed on the default-checked stake selection);
- the historical HUD aggregation query must keep unknown-stakes gametypes
  eligible -- matching themselves, never known levels (review thread P2);
- the analytics stake filter must accept ``(limit type, None)`` pairs and
  compile them to ``IS NULL`` instead of crashing on ``int(None)``;
- the BB-denominated cash graph must skip hands whose stakes are unknown
  (their InBB profit is NULL) instead of crashing on ``float(None)``.

Red on the parent head (9d11dd10a, the #1311 head without these consumer
fixes), quoted in the PR: ``ValueError: Not a stake key: 'Nonefl'``,
``TypeError: int() argument must be ... not 'NoneType'``,
``TypeError: float() argument must be ... not 'NoneType'``, and the HUD
subquery returning ``[]`` for a NULL-bigBlind gametype (not even itself).
"""

from __future__ import annotations

import re
from typing import Any

import pytest

from fpdb_3_legacy.analytics_query import _stake_fragment, _stake_pairs
from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.filter_builtin_presets import _structure
from fpdb_3_legacy.filter_options import stake_option
from fpdb_3_legacy.Filters import Filters
from fpdb_3_legacy.stake_keys import parse_stake_key, parse_stake_keys
from tests.test_placeholder_gametype_stakes import _make_config

STUD_FILE = "regression-test-files/cash/Bovada/Stud/7-Stud-USD-2.00-4.00-201205.txt"
HOLDEM_FILE = "regression-test-files/cash/Bovada/Flop/FLHE-6max-USD - $30-$60 - 201512.new.blinds.txt"


def _import(db_file: str, files: list[str]) -> Database:
    """Import the given files into a fresh sqlite database."""
    from fpdb_3_legacy.Importer import Importer

    cfg = _make_config(db_file)
    db = Database(cfg)
    db.recreate_tables()
    importer = Importer(caller=None, settings={"testData": False, "threads": 1}, config=cfg, sql=None)
    importer.setCallHud(False)
    importer.database = db
    for path in files:
        importer.addImportFile(path, "auto")
    _stored, _dups, _partial, _skipped, errors, _t = importer.runImport()
    assert errors == 0
    return db


def test_parse_stake_key_accepts_unknown_big_blind() -> None:
    """``"Nonefl"`` parses to ``("fl", None)``; known keys are unchanged."""
    assert parse_stake_key("Nonefl") == ("fl", None)
    assert parse_stake_key("100nl") == ("nl", 100)  # control: known keys unchanged
    assert parse_stake_keys(["Nonefl", "100nl"]) == [("fl", None), ("nl", 100)]
    with pytest.raises(ValueError):
        parse_stake_key("not-a-stake")  # control: garbage is still refused


def test_structure_of_unknown_stake_key() -> None:
    """A preset asking for a betting structure matches unknown-stakes hands of
    that structure (they ARE fixed-limit hands; only the level is unknown)."""
    assert _structure("Nonefl") == "fl"
    assert _structure("100nl") == "nl"  # control


def test_get_limits_where_clause_unknown_stakes() -> None:
    """The checked unknown-stakes box compiles to an IS NULL predicate; the
    known-only clause text stays byte-identical to the parent."""
    clause = Filters.get_limits_where_clause(None, ["Nonefl"])
    assert "gt.limitType = 'fl'" in clause
    assert "gt.bigBlind IS NULL" in clause

    mixed = Filters.get_limits_where_clause(None, ["100nl", "Nonefl"])
    assert "gt.bigBlind in (100)" in mixed
    assert "gt.bigBlind IS NULL" in mixed

    known_only = Filters.get_limits_where_clause(None, ["100nl"])
    assert known_only == "AND ( (gt.limitType = 'nl' and gt.bigBlind in (100)) )"


def test_stake_option_labels_unknown_stakes() -> None:
    """The checkbox for an unknown-stakes gametype gets an honest label and
    sorts with the other unknowns, not as the raw key."""
    option = stake_option("Nonefl")
    assert option.label == "Unknown stakes"
    assert option.group == "Fixed Limit"
    assert option.sort_key == (-1,)
    known = stake_option("100nl")  # control: known labels unchanged
    assert known.label != "Unknown stakes"


def test_cash_limits_end_to_end(tmp_path: Any) -> None:
    """P1 end-to-end: import an affected stud file, build the stake keys the
    way ``fillLimitsFrame`` does from ``getCashLimits``, and compile the
    default-checked selection -- no ValueError, IS NULL predicate present."""
    db = _import(str(tmp_path / "p1.sqlite3"), [STUD_FILE])
    c = db.get_cursor()
    c.execute(db.sql.query["getCashLimits"])
    rows = c.fetchall()
    assert rows, "getCashLimits returned no rows"
    keys = [str(row[2]) + row[1] for row in rows]  # exactly what fillLimitsFrame builds
    assert "Nonefl" in keys
    clause = Filters.get_limits_where_clause(None, keys)  # parent: ValueError here
    assert "gt.bigBlind IS NULL" in clause
    db.disconnect()


def _hud_subqueries(db: Database) -> list[str]:
    """The hero and opponent gametype-matching subqueries of the historical
    HUD aggregation query, with their outer parens stripped."""
    query = db.sql.query["get_stats_from_hand_aggregated"]
    placeholder = re.escape(db.sql.query["placeholder"])
    found = re.findall(
        r"\(SELECT gt1\.id from Gametypes gt1, Gametypes gt2.*?gt2\.id = " + placeholder + r"\)",
        query,
        re.DOTALL,
    )
    assert len(found) == 2, "expected the hero and opponent subqueries"
    return [sub.strip()[1:-1] for sub in found]


def test_hud_aggregated_null_gametype_matches_itself(tmp_path: Any) -> None:
    """P2: an unknown-stakes gametype aggregates with itself (same site, type,
    category, limitType) and never with known levels; a known-stakes gametype
    keeps matching only its own level band -- never NULL rows."""
    db = _import(str(tmp_path / "p2.sqlite3"), [STUD_FILE, HOLDEM_FILE])
    c = db.get_cursor()
    c.execute("SELECT id, bigBlind FROM Gametypes ORDER BY id")
    gametypes = c.fetchall()
    null_ids = [gid for gid, bb in gametypes if bb is None]
    known_ids = [gid for gid, bb in gametypes if bb is not None]
    assert null_ids and known_ids, "test needs both a NULL and a known bigBlind gametype"

    for subquery in _hud_subqueries(db):
        for gid, bb in gametypes:
            c.execute(subquery, (2.0, 2.0, gid))
            matches = [row[0] for row in c.fetchall()]
            if bb is None:
                # Unknown matches unknown (itself here), never a known level.
                assert matches == null_ids, f"gt2={gid} (NULL bb) matched {matches}"
                assert not set(matches) & set(known_ids)
            else:
                # Known levels keep their band; NULL rows stay out.
                assert gid in matches
                assert not set(matches) & set(null_ids)
    db.disconnect()


def test_analytics_stake_filter_accepts_unknown_pairs() -> None:
    """The analytics engine compiles ``(limit type, None)`` pairs to an IS NULL
    predicate instead of crashing on ``int(None)`` or silently matching nothing."""
    assert _stake_pairs([("fl", None)]) == [("fl", None)]
    assert _stake_pairs([("nl", 100)]) == [("nl", 100)]  # control

    fragments, params = _stake_fragment([("fl", None)], "?")
    assert fragments == ["((G.limitType = ? AND G.bigBlind IS NULL))"]  # outer wrap is the established shape
    assert params == ["fl"]

    fragments, params = _stake_fragment([("nl", 100), ("fl", None)], "?")
    assert fragments == ["((G.limitType = ? AND G.bigBlind = ?) OR (G.limitType = ? AND G.bigBlind IS NULL))"]
    assert params == ["nl", 100, "fl"]


def test_graph_bb_rows_skip_unknown_stakes() -> None:
    """The BB cash graph drops rows whose InBB profit is NULL (unknown stakes)
    instead of crashing on ``float(None)``; known rows pass through unchanged."""
    from fpdb_3_legacy.GuiGraphViewer import _bb_plot_rows

    rows = [
        (1, 250.0, 1, 250.0, 0.0, "USD"),  # known stakes: kept
        (2, None, 0, None, None, "USD"),  # unknown stakes: NULL InBB profit
        (3, -100.0, 0, -100.0, 0.0, "USD"),  # known stakes: kept
    ]
    assert _bb_plot_rows(rows) == [rows[0], rows[2]]
    assert _bb_plot_rows([]) == []


MERGE_HORSE_FILE = "regression-test-files/tour/Merge/Mixed/HORSE-Tournament-Freeroll.201107.xml"


def test_gametype_null_check_params_carry_an_explicit_type() -> None:
    """Review P1 (sql_queries_game_types): the params used only in an
    ``IS NULL`` check give psycopg 3 no type context under server-side
    binding, so the lookup raises IndeterminateDatatype on PostgreSQL.
    Each backend must render those params with an explicit type cast."""
    from fpdb_3_legacy.sql_queries_game_types import game_type_queries

    pg = game_type_queries("postgresql")["getGametypeNL"]
    assert "<nullblind>" not in pg, "token must be replaced before the query is used"
    assert "%s::bigint IS NULL" in pg or "CAST(%s AS" in pg, (
        "NULL-only params need an explicit type for psycopg 3 server-side binding"
    )
    my = game_type_queries("mysql")["getGametypeNL"]
    assert "CAST(%s AS SIGNED) IS NULL" in my
    lite = game_type_queries("sqlite")["getGametypeNL"]
    assert "%s IS NULL" in lite  # sqlite placeholders need no cast
    # The bind sites (Database.gtinfo, tools/repair_wpn_cash_gametypes.py)
    # pass 17 params: the cast must not change the placeholder count.
    assert pg.count("%s") == 17
    assert my.count("%s") == 17
    assert lite.count("%s") == 17


def test_tournament_stack_stats_unknown_blinds_are_na(tmp_path) -> None:
    """Review P2 (stats_tournament): with the blinds stored as NULL the keys
    exist with value None, so ``float(hand.gametype.get(..., 0))`` raises
    TypeError (the .get default never applies). m_ratio and bbstack must
    report NA for unknown blinds instead of crashing or treating them as 0."""
    from fpdb_3_legacy import stats_tournament
    from fpdb_3_legacy.Hand import hand_factory
    from fpdb_3_legacy.stats_context import set_hand_instance

    db_file = str(tmp_path / "hud.sqlite3")
    db = _import(db_file, [MERGE_HORSE_FILE])
    try:
        c = db.get_cursor()
        c.execute(
            "SELECT h.id FROM Hands h JOIN Gametypes g ON h.gametypeId = g.id"
            " WHERE g.bigBlind IS NULL AND g.type = 'tour' LIMIT 1"
        )
        row = c.fetchone()
        assert row is not None, "expected a stored tournament hand with NULL blinds"
        hand = hand_factory(row[0], _make_config(db_file), db)
        assert hand is not None
        assert hand.gametype["bb"] is None and hand.gametype["sb"] is None

        set_hand_instance(hand)
        try:
            m = stats_tournament.m_ratio({}, 1)
            b = stats_tournament.bbstack({}, 1)
        finally:
            set_hand_instance(None)
    finally:
        db.disconnect()

    assert m[1] == "NA" and "M=NA" in m, f"m_ratio must report NA, got {m}"
    assert b[1] == "NA" and "bb's=NA" in b, f"bbstack must report NA, got {b}"
