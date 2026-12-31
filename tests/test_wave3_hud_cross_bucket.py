"""The HUD must not turn incomplete V2 buckets into measured rates."""

import sqlite3

import pytest

from fpdb_3_legacy.sql_queries_hud_aggregated_stats import hud_aggregated_stats_queries
from fpdb_3_legacy.sql_queries_hud_current_stats import hud_current_stats_queries
from tests import test_wave3_cache_nulls

cache_connection = test_wave3_cache_nulls.cache_connection

HUD_SCHEMA = (
    "CREATE TABLE HudCache ("
    "amt_bet_f, amt_bet_p, amt_bet_r, amt_bet_t, amt_bet_ttl, amt_blind, cnt_f_2bet_facing, "
    "cnt_f_3bet_facing, cnt_f_4bet_facing, cnt_f_bet_facing, cnt_f_bet_made, cnt_f_call_3bet, "
    "cnt_f_call_4bet, cnt_f_call_cbet, cnt_f_call_donk, cnt_f_face_3bet, cnt_f_face_4bet, "
    "cnt_f_face_cbet, cnt_f_face_donk, cnt_f_raise_3bet, cnt_f_raise_4bet, cnt_f_raise_cbet, "
    "cnt_f_raise_donk, cnt_f_raise_facing, cnt_f_raise_made, cnt_f_raise_made_2, cnt_f_spr, "
    "cnt_gp_2x, cnt_gp_limp, cnt_gp_open_opp, cnt_gp_os, cnt_p_2bet_facing, "
    "cnt_p_3bet_facing, cnt_p_4bet_facing, cnt_p_5bet_facing, cnt_p_call_3bet, "
    "cnt_p_call_4bet, cnt_p_call_squeeze, cnt_p_face_3bet, cnt_p_face_4bet, "
    "cnt_p_face_squeeze, cnt_p_raise_3bet, cnt_p_raise_4bet, cnt_p_raise_facing, "
    "cnt_p_raise_made, cnt_p_raise_made_2, cnt_p_raise_squeeze, cnt_r_2bet_facing, "
    "cnt_r_3bet_facing, cnt_r_4bet_facing, cnt_r_bet_facing, cnt_r_bet_made, cnt_r_call_3bet, "
    "cnt_r_call_4bet, cnt_r_call_cbet, cnt_r_call_donk, cnt_r_call_float, cnt_r_face_3bet, "
    "cnt_r_face_4bet, cnt_r_face_cbet, cnt_r_face_donk, cnt_r_face_float, cnt_r_raise_3bet, "
    "cnt_r_raise_4bet, cnt_r_raise_cbet, cnt_r_raise_donk, cnt_r_raise_facing, "
    "cnt_r_raise_float, cnt_r_raise_made, cnt_r_raise_made_2, cnt_r_spr, cnt_t_2bet_facing, "
    "cnt_t_3bet_facing, cnt_t_4bet_facing, cnt_t_bet_facing, cnt_t_bet_made, cnt_t_call_3bet, "
    "cnt_t_call_4bet, cnt_t_call_cbet, cnt_t_call_donk, cnt_t_call_float, cnt_t_face_3bet, "
    "cnt_t_face_4bet, cnt_t_face_cbet, cnt_t_face_donk, cnt_t_face_float, cnt_t_raise_3bet, "
    "cnt_t_raise_4bet, cnt_t_raise_cbet, cnt_t_raise_donk, cnt_t_raise_facing, "
    "cnt_t_raise_float, cnt_t_raise_made, cnt_t_raise_made_2, cnt_t_spr, flg_blind_db, "
    "flg_blind_ds, flg_blind_k, flg_f_fold, flg_faced_allin, flg_fold_to_allin, flg_r_float, "
    "flg_r_float_def_opp, flg_r_float_opp, flg_r_fold, flg_t_float, flg_t_float_def_opp, "
    "flg_t_float_opp, flg_t_fold, foldbbtostealchance, foldedbbtosteal, foldedsbtosteal, "
    "foldsbtostealchance, foldtootherraisedstreet1, foldtootherraisedstreet2, "
    "foldtootherraisedstreet3, foldtootherraisedstreet4, foldtostreet1cbchance, "
    "foldtostreet1cbdone, foldtostreet2cbchance, foldtostreet2cbdone, foldtostreet3cbchance, "
    "foldtostreet3cbdone, foldtostreet4cbchance, foldtostreet4cbdone, gametypeid, n, "
    "otherraisedstreet1, otherraisedstreet2, otherraisedstreet3, otherraisedstreet4, "
    "playerid, position, raisedfirstin, raisefirstinchance, raisetostealchance, "
    "raisetostealdone, sawshowdown, seats, stealchance, stealdone, street0_3bchance, "
    "street0_3bdone, street0_4bchance, street0_4bdone, street0_c4bchance, street0_c4bdone, "
    "street0_facelimpers, street0_foldto3bchance, street0_foldto3bdone, "
    "street0_foldto4bchance, street0_foldto4bdone, street0_foldtosqueezechance, "
    "street0_foldtosqueezedone, street0_squeezechance, street0_squeezedone, street0aggr, "
    "street0aggrchance, street0bets, street0calledraisechance, street0calledraisedone, "
    "street0calls, street0faceraise, street0limp, street0openlimp, street0openlimpchance, "
    "street0raises, street0vpi, street0vpichance, street1_3bchance, street1_3bdone, "
    "street1_4bchance, street1_4bdone, street1_foldto3bchance, street1_foldto3bdone, "
    "street1aggr, street1bets, street1calls, street1cbchance, street1cbdone, "
    "street1checkcalldone, street1checkraisechancev2, street1checkraisedonev2, "
    "street1faceraise, street1firstraise, street1inposition, street1openchance, "
    "street1opendone, street1raises, street1seen, street2_3bchance, street2_3bdone, "
    "street2_4bchance, street2_4bdone, street2_foldto3bchance, street2_foldto3bdone, "
    "street2aggr, street2bets, street2calls, street2cbchance, street2cbdone, "
    "street2checkcalldone, street2checkraisechancev2, street2checkraisedonev2, "
    "street2delayedcbchance, street2delayedcbdone, street2faceraise, street2firstraise, "
    "street2inposition, street2openchance, street2opendone, street2probechance, "
    "street2probedone, street2raises, street2seen, street3_3bchance, street3_3bdone, "
    "street3_4bchance, street3_4bdone, street3_foldto3bchance, street3_foldto3bdone, "
    "street3aggr, street3bets, street3calls, street3cbchance, street3cbdone, "
    "street3checkcalldone, street3checkraisechancev2, street3checkraisedonev2, "
    "street3faceraise, street3firstraise, street3inposition, street3openchance, "
    "street3opendone, street3raises, street3seen, street4aggr, street4bets, street4calls, "
    "street4cbchance, street4cbdone, street4checkcalldone, street4checkraisechancev2, "
    "street4checkraisedonev2, street4inposition, street4raises, street4seen, stylekey, "
    "success_steal, totalprofit, val_f_2bet_facing_bp, val_f_3bet_facing_bp, "
    "val_f_4bet_facing_bp, val_f_bet_facing_bp, val_f_bet_made_bp, val_f_raise_facing_bp, "
    "val_f_raise_made_2_bp, val_f_raise_made_bp, val_f_spr, val_p_2bet_facing_bp, "
    "val_p_3bet_facing_bp, val_p_4bet_facing_bp, val_p_5bet_facing_bp, val_p_raise_facing_bp, "
    "val_p_raise_made_2_bp, val_p_raise_made_bp, val_r_2bet_facing_bp, val_r_3bet_facing_bp, "
    "val_r_4bet_facing_bp, val_r_bet_facing_bp, val_r_bet_made_bp, val_r_raise_facing_bp, "
    "val_r_raise_made_2_bp, val_r_raise_made_bp, val_r_spr, val_t_2bet_facing_bp, "
    "val_t_3bet_facing_bp, val_t_4bet_facing_bp, val_t_bet_facing_bp, val_t_bet_made_bp, "
    "val_t_raise_facing_bp, val_t_raise_made_2_bp, val_t_raise_made_bp, val_t_spr, wonatsd, "
    "wonwhenseenstreet1"
    ")"
)

GAME_SCHEMA = "CREATE TABLE Gametypes (bigblind, category, currency, id, limittype, siteid, type)"

HUD_INSERT = (
    "INSERT INTO HudCache ("
    "playerId, gametypeId, styleKey, seats, street1CheckRaiseChanceV2, street1CheckRaiseDoneV2, street2CheckRaiseChanceV2, street2CheckRaiseDoneV2, street3CheckRaiseChanceV2, street3CheckRaiseDoneV2, street4CheckRaiseChanceV2, street4CheckRaiseDoneV2"
    ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
)


@pytest.mark.parametrize("aggregated", [False, True])
@pytest.mark.parametrize("second", [None, 0, 1])
def test_hud_v2_aggregate_requires_complete_buckets(aggregated, second):
    query = (
        hud_aggregated_stats_queries()["get_stats_from_hand_aggregated"]
        if aggregated
        else hud_current_stats_queries()["get_stats_from_hand"]
    )
    query = query.replace("<chipev_columns>", "").replace("%s", "?")
    with sqlite3.connect(":memory:") as db:
        db.execute(HUD_SCHEMA)
        db.execute("CREATE TABLE Hands (id INTEGER, gametypeId INTEGER, sourceResolved INTEGER DEFAULT 1, sourceProvenance TEXT)")
        db.execute("CREATE TABLE HandsPlayers (handId INTEGER, playerId INTEGER, seatNo INTEGER)")
        db.execute("CREATE TABLE Players (id INTEGER, name TEXT)")
        db.execute(GAME_SCHEMA)
        db.execute("INSERT INTO Hands (id, gametypeId) VALUES (1, 1)")
        db.execute("INSERT INTO HandsPlayers VALUES (1, 1, 1)")
        db.execute("INSERT INTO Players VALUES (1, 'Hero')")
        db.execute(
            "INSERT INTO Gametypes (id, siteid, type, category, limittype, bigblind) VALUES (1, 1, 'ring', 'holdem', 'nl', 1)"
        )
        for style, value in (("d20260101", 1), ("d20260102", second)):
            db.execute(HUD_INSERT, [1, 1, style, 2] + [value] * 8)
        args = (1, 1, "d00000000", 1, 1, 1, 0, 10, 1, "d00000000", 1, 1, 1, 0, 10) if aggregated else (1, "d00000000")
        cursor = db.execute(query, args)
        row = dict(zip((col[0] for col in cursor.description), cursor.fetchone(), strict=True))
        expected = None if second is None else 1 + second
        for street in range(1, 5):
            assert row[f"ccr_opp_{street}"] == expected
            assert row[f"cr_{street}"] == expected


PROBE_EXPRESSIONS = (
    "CASE WHEN COUNT(hc.street1CheckRaiseChanceV2) < COUNT(*) THEN NULL ELSE SUM(hc.street1CheckRaiseChanceV2) END",
    "CASE WHEN COUNT(hc.street1CheckRaiseDoneV2) < COUNT(*) THEN NULL ELSE SUM(hc.street1CheckRaiseDoneV2) END",
    "CASE WHEN COUNT(hc.street2CheckRaiseChanceV2) < COUNT(*) THEN NULL ELSE SUM(hc.street2CheckRaiseChanceV2) END",
    "CASE WHEN COUNT(hc.street2CheckRaiseDoneV2) < COUNT(*) THEN NULL ELSE SUM(hc.street2CheckRaiseDoneV2) END",
    "CASE WHEN COUNT(hc.street3CheckRaiseChanceV2) < COUNT(*) THEN NULL ELSE SUM(hc.street3CheckRaiseChanceV2) END",
    "CASE WHEN COUNT(hc.street3CheckRaiseDoneV2) < COUNT(*) THEN NULL ELSE SUM(hc.street3CheckRaiseDoneV2) END",
    "CASE WHEN COUNT(hc.street4CheckRaiseChanceV2) < COUNT(*) THEN NULL ELSE SUM(hc.street4CheckRaiseChanceV2) END",
    "CASE WHEN COUNT(hc.street4CheckRaiseDoneV2) < COUNT(*) THEN NULL ELSE SUM(hc.street4CheckRaiseDoneV2) END",
)

PROBE_SELECT = (
    "SELECT "
    "CASE WHEN COUNT(hc.street1CheckRaiseChanceV2) < COUNT(*) THEN NULL ELSE SUM(hc.street1CheckRaiseChanceV2) END, "
    "CASE WHEN COUNT(hc.street1CheckRaiseDoneV2) < COUNT(*) THEN NULL ELSE SUM(hc.street1CheckRaiseDoneV2) END, "
    "CASE WHEN COUNT(hc.street2CheckRaiseChanceV2) < COUNT(*) THEN NULL ELSE SUM(hc.street2CheckRaiseChanceV2) END, "
    "CASE WHEN COUNT(hc.street2CheckRaiseDoneV2) < COUNT(*) THEN NULL ELSE SUM(hc.street2CheckRaiseDoneV2) END, "
    "CASE WHEN COUNT(hc.street3CheckRaiseChanceV2) < COUNT(*) THEN NULL ELSE SUM(hc.street3CheckRaiseChanceV2) END, "
    "CASE WHEN COUNT(hc.street3CheckRaiseDoneV2) < COUNT(*) THEN NULL ELSE SUM(hc.street3CheckRaiseDoneV2) END, "
    "CASE WHEN COUNT(hc.street4CheckRaiseChanceV2) < COUNT(*) THEN NULL ELSE SUM(hc.street4CheckRaiseChanceV2) END, "
    "CASE WHEN COUNT(hc.street4CheckRaiseDoneV2) < COUNT(*) THEN NULL ELSE SUM(hc.street4CheckRaiseDoneV2) END FROM wave3_hud_bucket_probe hc"
)

PROBE_SCHEMA = "CREATE TEMPORARY TABLE wave3_hud_bucket_probe (street1CheckRaiseChanceV2 INTEGER, street1CheckRaiseDoneV2 INTEGER, street2CheckRaiseChanceV2 INTEGER, street2CheckRaiseDoneV2 INTEGER, street3CheckRaiseChanceV2 INTEGER, street3CheckRaiseDoneV2 INTEGER, street4CheckRaiseChanceV2 INTEGER, street4CheckRaiseDoneV2 INTEGER)"


def test_v2_hud_expressions_on_native_backends(cache_connection):
    connection, placeholder = cache_connection
    cursor = connection.cursor()
    cursor.execute(PROBE_SCHEMA)
    insert = {
        "?": "INSERT INTO wave3_hud_bucket_probe VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        "%s": "INSERT INTO wave3_hud_bucket_probe VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
    }[placeholder]
    cursor.execute(insert, (1,) * 8)
    cursor.execute(insert, (None,) * 8)
    for query in (
        hud_current_stats_queries()["get_stats_from_hand"],
        hud_aggregated_stats_queries()["get_stats_from_hand_aggregated"],
    ):
        for expression in PROBE_EXPRESSIONS:
            assert expression in query
        cursor.execute(PROBE_SELECT)
        assert cursor.fetchone() == (None,) * 8
    connection.commit()
