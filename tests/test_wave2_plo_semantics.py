"""Independent synthetic checks for the checked-through river populations."""
from __future__ import annotations

import pytest

from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.hand_provenance import SourceDeclaration, SourceKind
from fpdb_3_legacy.Importer import Importer
from fpdb_3_legacy.plo_checkthrough_research import RiverBet, _events, classify_bet, measure_checkthrough
from tests.helpers.plo_river_golden import build_config


@pytest.mark.parametrize(
    ("bet", "kind"),
    [
        (RiverBet(750, 1500, 10000, 9650, False), "pot"),
        (RiverBet(750, 1499, 9986, 9650, False), "other_size"),
        (RiverBet(750, 1500, 10000, 750, True), "pot_no_raise_rights"),
        (RiverBet(750, 1250, 6666, 500, True), "short_all_in"),
        (RiverBet(750, 1501, 10013, 9650, False), "over_pot"),
        (RiverBet(750, 1500, 10000, None, False), "unknown"),
        (RiverBet(750, 1500, 9999, 9650, False), "unknown"),
        (RiverBet(0, 750, 10000, 9650, False), "unknown"),
    ],
)
def test_sizing_uses_original_cents_and_preserves_unknowns(bet, kind):
    assert classify_bet(bet) == kind


def _history(number, line, response, size="7.50", multiway=False, bet_first=False):
    # Synthetic cash hand. The pot on the river is 7.50 before the bet.
    bettor, responder = ("Cara", "Erin") if line == "R1" else ("Erin", "Cara")
    river = ["Erin: checks"] if line == "R1" else []
    river.append(f"{bettor}: bets ${size}")
    river.append(f"{responder}: {response}")
    if response == "raises $7.50 to $15.00":
        river.append(f"{bettor}: calls $7.50")
    preflop = ["Frank: folds", "Anna: folds", "Boris: folds", "Cara: raises $2.50 to $3.50"]
    preflop += ["Dave: calls $3.00"] if multiway else ["Dave: folds"]
    preflop += ["Erin: calls $2.50"]
    flop = ["Dave: checks"] if multiway else []
    flop += ["Erin: checks", "Cara: checks"]
    if bet_first:
        flop = ["Erin: checks", "Cara: bets $3.75", "Erin: calls $3.75"]
    return "\n".join(
        [
            f"PokerStars Hand #{8800000000 + number}:  Omaha Pot Limit ($0.50/$1.00 USD) - 2026/09/19 12:00:00 ET",
            f"Table 'WAVE2 SYNTH {number}' 6-max Seat #3 is the button",
            "Seat 1: Anna ($100.00 in chips)",
            "Seat 2: Boris ($100.00 in chips)",
            "Seat 3: Cara ($100.00 in chips)",
            "Seat 4: Dave ($100.00 in chips)",
            "Seat 5: Erin ($100.00 in chips)",
            "Seat 6: Frank ($100.00 in chips)",
            "Dave: posts small blind $0.50",
            "Erin: posts big blind $1.00",
            "*** HOLE CARDS ***",
            "Dealt to Cara [Ad Ks 9h 7c]",
            *preflop,
            "*** FLOP *** [Kd 8d 4c]",
            *flop,
            "*** TURN *** [Kd 8d 4c] [2h]",
            "Erin: checks",
            "Cara: checks",
            "*** RIVER *** [Kd 8d 4c 2h] [Qd]",
            *river,
            "*** SUMMARY ***",
            "Total pot $15.00 | Rake $0.00",
            "Board [Kd 8d 4c 2h Qd]",
            "Seat 3: Cara (button)",
            "Seat 5: Erin (big blind)",
            "",
        ]
    )


@pytest.fixture(scope="module")
def synthetic_db(tmp_path_factory):
    directory = tmp_path_factory.mktemp("wave2-plo")
    config = build_config(directory)
    db = Database(config)
    db.recreate_tables()
    importer = Importer(caller=None, settings={"testData": False, "threads": 1}, config=config, sql=None)
    importer.database = db
    for number, (line, response) in enumerate(
        [(line, response) for line in ("R1", "R2") for response in ("folds", "calls $7.50", "raises $7.50 to $15.00")],
        start=1,
    ):
        path = directory / f"{number}.txt"
        path.write_text(_history(number, line, response), encoding="utf-8")
        importer.addImportFile(str(path), "PokerStars", source_declaration=SourceDeclaration("PokerStars.COM", SourceKind.NATIVE))
    for number, kwargs in ((7, {"size": "7.49"}), (8, {"multiway": True}), (9, {"bet_first": True})):
        path = directory / f"{number}.txt"
        path.write_text(_history(number, "R1", "folds", **kwargs), encoding="utf-8")
        importer.addImportFile(str(path), "PokerStars", source_declaration=SourceDeclaration("PokerStars.COM", SourceKind.NATIVE))
    importer.runImport()
    yield db


def test_exact_lines_and_first_responses(synthetic_db):
    report = measure_checkthrough(synthetic_db)
    for line in ("R1", "R2"):
        counts = report["lines"][line]
        assert [counts[f"D{i:02}"] for i in range(9, 14)] == [3, 3, 1, 1, 1]
        assert counts["censored"] == 0
    assert report["lines"]["R1"]["sizing"]["other_size"] == 1
    assert report["denominators"]["D01"] == 8
    assert report["denominators"]["D02"] == 8
    assert report["denominators"]["D03"] == 7
    assert report["denominators"]["D04"] == 7
    assert report["denominators"]["D06"] == 7
    assert report["denominators"]["D07"] == report["denominators"]["D08"] == 4


def test_window_excludes_all_without_inventing_zero_rates(synthetic_db):
    report = measure_checkthrough(synthetic_db, date_from="2099-01-01")
    assert all(value == 0 for value in report["denominators"].values())
    assert report["lines"]["R1"]["D09"] == report["lines"]["R2"]["D09"] == 0


def test_missing_first_response_is_censored_and_not_replaced_by_a_later_action(synthetic_db):
    db = synthetic_db
    before = measure_checkthrough(db)
    bet = _events(db, "srp_btn_checks_through_bb_checked", "river", "BTN", "bets")[0]
    cursor = db.get_cursor()
    cursor.execute("SAVEPOINT wave2_missing")
    try:
        cursor.execute(
            "DELETE FROM HandsActions WHERE handId = ? AND actionNo = ?",
            (bet.hand, bet.action_no + 1),
        )
        after = measure_checkthrough(db)
        assert after["lines"]["R1"]["D09"] == before["lines"]["R1"]["D09"]
        assert after["lines"]["R1"]["D10"] == before["lines"]["R1"]["D10"] - 1
        assert after["lines"]["R1"]["censored"] == 1
    finally:
        cursor.execute("ROLLBACK TO wave2_missing")
        cursor.execute("RELEASE wave2_missing")


def test_showdown_and_winnings_do_not_select_the_population(synthetic_db):
    db = synthetic_db
    before = measure_checkthrough(db)
    cursor = db.get_cursor()
    cursor.execute("SAVEPOINT wave2_outcome")
    try:
        cursor.execute("UPDATE HandsPlayers SET sawShowdown = 1, wonAtSD = 1")
        assert measure_checkthrough(db) == before
    finally:
        cursor.execute("ROLLBACK TO wave2_outcome")
        cursor.execute("RELEASE wave2_outcome")


def test_seat_role_aliases_are_limited_to_compiler_identifiers():
    from fpdb_3_legacy.analytics_query import _seat_role_column

    assert "L12.position" in _seat_role_column("L12")
    for alias in ("A; DROP TABLE Hands", "L1 OR 1=1", "", "L", "L１"):
        with pytest.raises(ValueError):
            _seat_role_column(alias)


def test_date_filters_remain_bound_parameters():
    from fpdb_3_legacy.analytics_query import Query, compile_decision_ids

    injected = "2026-01-01' OR 1=1 --"
    compiled = compile_decision_ids(Query("opportunities", {"date_from": injected}), "?", "sqlite")
    assert injected not in compiled.sql
    assert injected in compiled.params


def test_missing_street_action_number_is_censored(synthetic_db):
    event = _events(synthetic_db, "srp_btn_checks_through_bb_checked", "river", "BTN", "bets")[0]
    cursor = synthetic_db.get_cursor()
    cursor.execute("SAVEPOINT missing_street_number")
    try:
        before = measure_checkthrough(synthetic_db)["lines"]["R1"]
        cursor.execute("UPDATE HandsActions SET streetActionNo = NULL WHERE handId = ? AND actionNo = ?",
                       (event.hand, event.action_no))
        after = measure_checkthrough(synthetic_db)["lines"]["R1"]
        assert after["D09"] == before["D09"]
        assert after["censored"] == before["censored"] + 1
    finally:
        cursor.execute("ROLLBACK TO missing_street_number")
        cursor.execute("RELEASE missing_street_number")


def test_identical_and_conflicting_responses(monkeypatch):
    from types import SimpleNamespace

    from fpdb_3_legacy import plo_checkthrough_research as study

    row = (1, 9, -2, "calls", 750, 3, 2, 4)

    class Cursor:
        rows = [row, row]

        def execute(self, *_):
            pass

        def fetchall(self):
            return self.rows

    cursor = Cursor()
    db = SimpleNamespace(get_cursor=lambda: cursor)
    monkeypatch.setattr(study, "_placeholder", lambda _: "?")
    bet = study.StageEvent(1, 8, 0, "bets", 750, 1500, 10000, 9650, False, 0, 6, 100, None, 17, 1, None)
    assert study._responses(db, [bet])[(1, 9)][1] == "calls"
    cursor.rows = [row, (*row[:3], "folds", *row[4:])]
    assert study._responses(db, [bet])[(1, 9)] == (None,) * 6


def test_flop_fold_after_multiway_and_intervening_raise_are_excluded(tmp_path):
    config = build_config(tmp_path)
    db = Database(config)
    db.recreate_tables()
    importer = Importer(caller=None, settings={"testData": False, "threads": 1}, config=config, sql=None)
    importer.database = db
    valid = _history(101, "R1", "folds")
    multiway = _history(102, "R1", "folds", multiway=True).replace(
        "Dave: checks\nErin: checks\nCara: checks",
        "Dave: checks\nErin: bets $3.75\nCara: calls $3.75\nDave: folds",
    )
    raised = _history(103, "R1", "folds", bet_first=True).replace(
        "Erin: calls $3.75", "Erin: raises $3.75 to $7.50\nCara: calls $3.75",
    )
    path = tmp_path / "line-gaps.txt"
    path.write_text("\n\n".join((valid, multiway, raised)), encoding="utf-8")
    try:
        importer.addImportFile(str(path), "PokerStars", source_declaration=SourceDeclaration("PokerStars.COM", SourceKind.NATIVE))
        result = importer.runImport()
        assert result[0] == 3 and result[4] == 0
        report = measure_checkthrough(db)
        assert report["denominators"]["D04"] == 1
        assert report["lines"]["R1"]["D09"] == 1
    finally:
        importer.close()
        db.disconnect()


def test_single_board_rejects_ambiguous_values():
    from fpdb_3_legacy.analytics_query import compile_filters

    assert compile_filters({"single_board": "no"}, "?", "sqlite") == compile_filters(
        {"single_board": False}, "?", "sqlite"
    )
    with pytest.raises(ValueError, match="boolean"):
        compile_filters({"single_board": "maybe"}, "?", "sqlite")


def test_short_stacked_call_is_not_an_exact_pot_raise_opportunity(synthetic_db):
    from fpdb_3_legacy.analytics_query import Query, run_hand_ids
    from fpdb_3_legacy.plo_checkthrough_research import _responses
    from fpdb_3_legacy.research_studies import builtin_studies

    study = builtin_studies().get("plo_river_srp_bb_facing_pot_after_checks")
    query = Query("opportunities", study.base_filters)
    events = _events(synthetic_db, "srp_btn_checks_through_bb_checked", "river", "BTN", "bets")
    responses = _responses(synthetic_db, events)
    event = next(e for e in events if responses[(e.hand, e.action_no + 1)][1] == "calls")
    cursor = synthetic_db.get_cursor()
    cursor.execute("SAVEPOINT short_call")
    try:
        before = set(run_hand_ids(synthetic_db, query))
        cursor.execute("UPDATE HandsActions SET allIn = 1 WHERE handId = ? AND actionNo = ?",
                       (event.hand, event.action_no + 1))
        assert event.hand in before
        assert event.hand not in set(run_hand_ids(synthetic_db, query))
    finally:
        cursor.execute("ROLLBACK TO short_call")
        cursor.execute("RELEASE short_call")
