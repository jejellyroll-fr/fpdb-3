"""Verify native Triple Draw transitions using invented multiway histories."""

import os
import tempfile
from contextlib import ExitStack
from decimal import Decimal
from pathlib import Path

import pytest

from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.hand_provenance import SourceDeclaration, SourceKind
from fpdb_3_legacy.Importer import Importer
from fpdb_3_legacy.research_draw_advantage import DrawRuleProfile, run_draw_advantage_research
from tests.helpers.analytics_golden import build_config
from tools.wave9_database_parity import _server


def _engines(value):
    names = [name.strip() for name in value.split(",") if name.strip()]
    if any(name not in {"postgresql", "mariadb", "mysql"} for name in names) or len(set(names)) != len(names):
        raise pytest.UsageError("FPDB_DRAW_POSITION_ENGINES must contain unique postgresql, mariadb or mysql names")
    return names


def _history(hand_id, *, raised=False, missing=False):
    betting = (
        "Aster: raises $1.00 to $2.00\nBeryl: calls $2.00\nCedar: calls $1.00"
        if raised else "Aster: calls $1.00\nBeryl: calls $1.00"
    )
    final_aster = "" if missing else "Aster: stands pat\n"
    final_bets = "Beryl: checks\nCedar: checks\n" + ("" if missing else "Aster: checks\n")
    total = "9.00" if raised else "6.00"
    return f"""PokerStars Hand #{hand_id}: Triple Draw 2-7 Lowball Limit ($1.00/$2.00 USD) - 2026/01/01 12:00:00 ET
Table 'Synthetic draw' 3-max Seat #1 is the button
Seat 1: Aster ($100.00 in chips)
Seat 2: Beryl ($100.00 in chips)
Seat 3: Cedar ($100.00 in chips)
Beryl: posts small blind $0.50
Cedar: posts big blind $1.00
*** DEALING HANDS ***
Dealt to Aster [2c 4d 7h 9s Kc]
Aster: calls $1.00
Beryl: calls $0.50
Cedar: checks
*** FIRST DRAW ***
Beryl: stands pat
Cedar: discards 2 cards
Aster: discards 1 card
Beryl: checks
Cedar: checks
Aster: checks
*** SECOND DRAW ***
Beryl: stands pat
Cedar: discards 1 card
Aster: discards 1 card
Beryl: checks
Cedar: bets $1.00
{betting}
*** THIRD DRAW ***
Beryl: discards 3 cards
Cedar: stands pat
{final_aster}{final_bets}*** SHOW DOWN ***
Aster: shows [2c 4d 7h 9s Kc] (a King low)
Beryl: mucks
Cedar: mucks
Aster collected ${total} from pot
*** SUMMARY ***
Total pot ${total} | Rake $0.00
Seat 1: Aster showed [2c 4d 7h 9s Kc] and won (${total})
Seat 2: Beryl mucked
Seat 3: Cedar mucked
"""


def _assert_transitions(report, ids):
    rows = report.transition_ledger
    for hand_id in ids:
        hand = [row for row in rows if row["database_hand_id"] == hand_id]
        assert hand
        beryl = next(row for row in hand if row["kind"] == "break_pat" and row["player_id"] == "Beryl"
                     and row["draw_number"] == 2)
        assert beryl["outcome"] == "break" and beryl["next_count"] == 3
        aster = [row for row in hand if row["kind"] == "call_then_pat" and row["player_id"] == "Aster"]
        if hand_id == ids[1]:
            assert [(p["kind"], p["aggressor"]) for p in beryl["pressure_exposures"]] == [("raise", "Aster")]
            assert not aster
        else:
            assert not beryl["pressure_exposures"]
            assert len(aster) == 1
            row = aster[0]
            assert (row["facing_kind"], row["bettor"], row["previous_count"]) == ("bet", "Cedar", 1)
            assert row["outcome"] == ("unknown" if hand_id == ids[2] else "pat")
            assert row["bettor_next_count"] == 0 and row["bettor_final_action"] == "checks"
        terminal = [row for row in hand if row["kind"] == "break_pat" and row["draw_number"] == 3]
        assert all(row["outcome"] == "terminal" for row in terminal)
    rates = {(row["metric"], row["draw_number"], row["facing_kind"]): row for row in report.transition_rates}
    pressure = rates["break_pat_vs_raise", 2, "all"]
    assert (pressure["numerator"], pressure["denominator"], pressure["exposures"]) == (1, 1, 1)
    freeze = rates["call_then_pat", 2, "bet"]
    assert (freeze["numerator"], freeze["denominator"], freeze["unknown"]) == (1, 1, 1)


def _assert_source_actions(db, report):
    cursor = db.get_cursor()
    try:
        cursor.execute("SELECT a.handId, a.actionNo, p.name, a.street, a.actionType "
                       "FROM HandsActions a JOIN Players p ON p.id=a.playerId")
        actions = {(hand, number): (player, street, kind) for hand, number, player, street, kind in cursor.fetchall()}
    finally:
        cursor.close()
    for row in report.transition_ledger:
        hand, source = row["database_hand_id"], row["source_action_no"]
        actor, street, kind = actions[hand, source]
        assert actor == row["player_id"] and street == row["draw_number"]
        assert kind == ("calls" if row["kind"] == "call_then_pat" else "stands pat")
        if row["next_action_no"] is not None:
            actor, street, kind = actions[hand, row["next_action_no"]]
            assert actor == row["player_id"] and street == row["draw_number"] + 1
            assert kind in {"stands pat", "discards"}
        for pressure in row["pressure_exposures"]:
            actor, street, kind = actions[hand, pressure["aggression_action_no"]]
            assert (actor, street) == (pressure["aggressor"], row["draw_number"])
            assert kind == {"bet": "bets", "raise": "raises"}[pressure["kind"]]
            actor, street, kind = actions[hand, pressure["response_action_no"]]
            assert (actor, street) == (row["player_id"], row["draw_number"])
            assert kind in {"calls", "folds", "raises"}


@pytest.mark.parametrize("engine", ["sqlite", *_engines(os.environ.get("FPDB_DRAW_POSITION_ENGINES", ""))])
def test_native_position_and_pressure_after_reconnect(tmp_path, engine):
    if engine != "sqlite" and (os.name != "posix" or os.geteuid() == 0):
        pytest.skip("Disposable SQL servers require a non-root POSIX account")
    config = build_config(tmp_path, config_file="HUD_config.xml.example")
    db_params = config.get_db_parameters()
    with ExitStack() as stack:
        if engine == "sqlite":
            db_params.update({"db-backend": 4, "db-databaseName": str(tmp_path / "draw.db")})
        else:
            folder = stack.enter_context(tempfile.TemporaryDirectory(prefix="fpdb-position-", dir="/tmp"))
            params = stack.enter_context(_server(engine, Path(folder), os.environ.get("FPDB_DRAW_POSITION_MYSQL_BINARY")))
            db_params.update(params)
        assert config.get_db_parameters()["db-databaseName"] == db_params["db-databaseName"]
        db = Database(config)
        try:
            db.recreate_tables()
            source = tmp_path / "synthetic.txt"
            source.write_text("\n".join((_history(90000015041), _history(90000015042, raised=True),
                                         _history(90000015043, missing=True))), encoding="utf-8")
            importer = Importer(None, {"testData": False, "threads": 1}, config, sql=None)
            importer.database.disconnect()
            importer.database = db
            importer.setCallHud(False)
            try:
                importer.addImportFile(str(source), "PokerStars",
                                       source_declaration=SourceDeclaration("PokerStars.COM", SourceKind.NATIVE))
                assert importer.runImport()[0] == 3
            finally:
                importer.database = None
                importer.close()
            cursor = db.get_cursor()
            cursor.execute("SELECT id FROM Hands ORDER BY siteHandNo")
            ids = [row[0] for row in cursor.fetchall()]
            cursor.close()
        finally:
            db.disconnect()

        def report():
            return run_draw_advantage_research(
                db, {"game": ["27_3draw"]},
                rule_profile_for_hand=lambda _hand: DrawRuleProfile(
                    "synthetic-v1", {i: Decimal(1) for i in range(4)}, 4
                ),
            )

        db = Database(config)
        try:
            before = report()
            _assert_transitions(before, ids)
            _assert_source_actions(db, before)
        finally:
            db.disconnect()
        db = Database(config)
        try:
            assert report().as_dict() == before.as_dict()
        finally:
            db.disconnect()
