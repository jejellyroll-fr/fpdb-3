"""Who could steal, who did, and how the blinds answered, counted by hand (#968).

A steal is the first raise into an unopened pot from the cutoff, the button or
the small blind. The blinds then have an opportunity to fold to it or to
re-raise it, and only while the steal stands. Each column is checked for the
six players of the hand, so an opportunity that is missing, or that is given to
the wrong seat, shows up as well as a wrong outcome.
"""

from pathlib import Path

import pytest

GOLDEN = Path(__file__).resolve().parent / "fixtures" / "analytics" / "golden"

COLUMNS = (
    "stealChance",
    "stealDone",
    "success_Steal",
    "foldSbToStealChance",
    "foldBbToStealChance",
    "raiseToStealChance",
    "foldedSbToSteal",
    "foldedBbToSteal",
    "raiseToStealDone",
)
QUERY = (
    "SELECT p.name, hp.stealChance, hp.stealDone, hp.success_Steal, hp.foldSbToStealChance, "
    "hp.foldBbToStealChance, hp.raiseToStealChance, hp.foldedSbToSteal, hp.foldedBbToSteal, "
    "hp.raiseToStealDone FROM HandsPlayers hp JOIN Players p ON p.id = hp.playerId"
)

# Boris, in the cutoff, opens and the button and both blinds fold.
STOLEN = {
    "stealChance": {"Boris"},
    "stealDone": {"Boris"},
    "success_Steal": {"Boris"},
    "foldSbToStealChance": {"Dave"},
    "foldBbToStealChance": {"Erin"},
    "raiseToStealChance": {"Dave", "Erin"},
    "foldedSbToSteal": {"Dave"},
    "foldedBbToSteal": {"Erin"},
    "raiseToStealDone": set(),
}
# The same steal, re-raised by the big blind and given up by the cutoff.
RERAISED = {
    "stealChance": {"Boris"},
    "stealDone": {"Boris"},
    "success_Steal": set(),
    "foldSbToStealChance": {"Dave"},
    "foldBbToStealChance": {"Erin"},
    "raiseToStealChance": {"Dave", "Erin"},
    "foldedSbToSteal": {"Dave"},
    "foldedBbToSteal": set(),
    "raiseToStealDone": {"Erin"},
}
# Everyone folds to the small blind, who folds too: nobody opened, so nobody stole.
FOLDED_AROUND = {**dict.fromkeys(COLUMNS, set()), "stealChance": {"Boris", "Cara", "Dave"}}
# Anna opens from the hijack, which is not a steal seat: nobody is stealing.
NOT_A_STEAL: dict[str, set[str]] = dict.fromkeys(COLUMNS, set())


def _reraised_steal() -> str:
    text = (GOLDEN / "01_rfi_open.txt").read_text(encoding="utf-8")
    opened = (
        "Cara: folds\nDave: folds\nErin: folds\n"
        "Uncalled bet ($3.00) returned to Boris\nBoris collected $5.00 from pot\n"
    )
    reraised = (
        "Cara: folds\nDave: folds\nErin: raises $13.00 to $18.00\nBoris: folds\n"
        "Uncalled bet ($13.00) returned to Erin\nErin collected $11.00 from pot\n"
    )
    assert opened in text
    return text.replace(opened, reraised).replace("Total pot $5.00", "Total pot $11.00")


def _folded_to_the_big_blind() -> str:
    text = (GOLDEN / "01_rfi_open.txt").read_text(encoding="utf-8")
    opened = (
        "Boris: raises $3.00 to $5.00\nCara: folds\nDave: folds\nErin: folds\n"
        "Uncalled bet ($3.00) returned to Boris\nBoris collected $5.00 from pot\n"
    )
    folded = (
        "Boris: folds\nCara: folds\nDave: folds\nUncalled bet ($1.00) returned to Erin\nErin collected $2.00 from pot\n"
    )
    assert opened in text
    return text.replace(opened, folded).replace("Total pot $5.00", "Total pot $2.00")


EDITED = {"reraised": _reraised_steal, "folded around": _folded_to_the_big_blind}


@pytest.mark.parametrize(
    ("label", "expected"),
    [
        ("01_rfi_open.txt", STOLEN),
        ("reraised", RERAISED),
        ("folded around", FOLDED_AROUND),
        ("04_open_3bet.txt", NOT_A_STEAL),
    ],
)
def test_each_player_s_steal_opportunity_and_answer(importer, fresh_db, tmp_path, label, expected) -> None:
    if label in EDITED:
        path = tmp_path / "edited.txt"
        path.write_text(EDITED[label](), encoding="utf-8")
    else:
        path = GOLDEN / label
    importer.addBulkImportImportFileOrDir(str(path))
    importer.runImport()
    cursor = fresh_db.get_cursor()
    cursor.execute(QUERY)
    rows = cursor.fetchall()

    assert len(rows) == 6
    seen = {column: {row[0] for row in rows if row[i]} for i, column in enumerate(COLUMNS, start=1)}
    assert seen == expected


def test_short_all_in_big_blind_cannot_raise_first_in_or_steal(importer, fresh_db) -> None:
    fixture = (
        Path(__file__).resolve().parents[1]
        / "regression-test-files/cash/Bovada/Flop/NLHE-USD-ZONE - $0.02-$0.05 - 201411.Allin.blind.txt"
    )
    importer.addBulkImportImportFileOrDir(str(fixture))
    importer.runImport()

    cursor = fresh_db.get_cursor()
    cursor.execute(
        """
        SELECT p.name, hp.position, hp.raiseFirstInChance, hp.stealChance,
               hp.foldSbToStealChance, hp.foldBbToStealChance,
               hp.street0OpenLimpChance, hp.cnt_gp_open_opp, hp.cnt_gp_limp
        FROM HandsPlayers hp JOIN Players p ON p.id = hp.playerId
        """
    )
    rows = cursor.fetchall()
    small_blind = [row[2:] for row in rows if row[1] == "S"]

    assert small_blind == [(False, False, False, False, True, 0, 0)]


def test_all_in_stealer_leaves_big_blind_fold_chance_without_raise_chance(importer, fresh_db, tmp_path) -> None:
    hand = """PokerStars Game #99000000012: Hold'em No Limit ($0.05/$0.10 USD) - 2009/11/25 6:21:05 ET
Table 'Test IV' 6-max Seat #2 is the button
Seat 1: Co ($10 in chips)
Seat 2: Btn ($10 in chips)
Seat 3: Small ($1 in chips)
Seat 4: Big ($10 in chips)
Small: posts small blind $0.05
Big: posts big blind $0.10
*** HOLE CARDS ***
Dealt to Big [4c 8h]
Co: folds
Btn: folds
Small: raises $0.90 to $1 and is all-in
Big: folds
Uncalled bet ($0.90) returned to Small
Small collected $0.20 from pot
*** SUMMARY ***
Total pot $0.20 | Rake $0
Seat 1: Co folded before Flop
Seat 2: Btn folded before Flop
Seat 3: Small collected ($0.20)
Seat 4: Big folded before Flop
"""
    path = tmp_path / "short_all_in_steal.txt"
    path.write_text(hand, encoding="utf-8")
    importer.addBulkImportImportFileOrDir(str(path))
    importer.runImport()

    cursor = fresh_db.get_cursor()
    cursor.execute(
        """
        SELECT p.name, hp.stealChance, hp.stealDone, hp.foldBbToStealChance,
               hp.foldedBbToSteal, hp.raiseToStealChance, hp.raiseToStealDone
        FROM HandsPlayers hp JOIN Players p ON p.id = hp.playerId
        """
    )
    rows = {row[0]: row[1:] for row in cursor.fetchall()}

    assert rows["Small"] == (True, True, False, False, False, False)
    assert rows["Big"] == (False, False, True, True, False, False)


def test_small_blind_can_resteal_after_btn_shove_with_big_blind_behind(importer, fresh_db, tmp_path) -> None:
    hand = """PokerStars Game #99000000013: Hold'em No Limit ($0.05/$0.10 USD) - 2009/11/25 6:21:05 ET
Table 'Test V' 6-max Seat #4 is the button
Seat 1: UTG ($10 in chips)
Seat 2: HJ ($10 in chips)
Seat 3: CO ($10 in chips)
Seat 4: Btn ($1 in chips)
Seat 5: Small ($10 in chips)
Seat 6: Big ($10 in chips)
Small: posts small blind $0.05
Big: posts big blind $0.10
*** HOLE CARDS ***
Dealt to Small [4c 8h]
UTG: folds
HJ: folds
CO: folds
Btn: raises $0.90 to $1 and is all-in
Small: raises $2.00 to $3
Big: folds
Uncalled bet ($2.00) returned to Small
Small collected $2.10 from pot
*** SUMMARY ***
Total pot $2.10 | Rake $0
Seat 1: UTG folded before Flop
Seat 2: HJ folded before Flop
Seat 3: CO folded before Flop
Seat 4: Btn folded before Flop
Seat 5: Small collected ($2.10)
Seat 6: Big folded before Flop
"""
    path = tmp_path / "btn_all_in_steal_with_deep_blinds.txt"
    path.write_text(hand, encoding="utf-8")
    importer.addBulkImportImportFileOrDir(str(path))
    importer.runImport()

    cursor = fresh_db.get_cursor()
    cursor.execute(
        """
        SELECT p.name, hp.stealChance, hp.stealDone, hp.foldSbToStealChance,
               hp.raiseToStealChance, hp.raiseToStealDone
        FROM HandsPlayers hp JOIN Players p ON p.id = hp.playerId
        """
    )
    rows = {row[0]: row[1:] for row in cursor.fetchall()}

    assert rows["Btn"] == (True, True, False, False, False)
    assert rows["Small"] == (False, False, True, True, True)


def test_heads_up_short_sb_steal_keeps_fold_chance_without_bb_raise_option(importer, fresh_db, tmp_path) -> None:
    hand = """PokerStars Game #99000000014: Hold'em No Limit ($0.05/$0.10 USD) - 2009/11/25 6:21:05 ET
Table 'Test HU' 2-max Seat #1 is the button
Seat 1: Small ($1 in chips)
Seat 2: Big ($10 in chips)
Small: posts small blind $0.05
Big: posts big blind $0.10
*** HOLE CARDS ***
Dealt to Big [4c 8h]
Small: raises $0.95 to $1 and is all-in
Big: folds
Uncalled bet ($0.90) returned to Small
Small collected $0.20 from pot
*** SUMMARY ***
Total pot $0.20 | Rake $0
Seat 1: Small collected ($0.20)
Seat 2: Big folded before Flop
"""
    path = tmp_path / "heads_up_short_sb_steal.txt"
    path.write_text(hand, encoding="utf-8")
    importer.addBulkImportImportFileOrDir(str(path))
    importer.runImport()

    cursor = fresh_db.get_cursor()
    cursor.execute(
        """
        SELECT p.name, hp.raiseFirstInChance, hp.stealChance, hp.stealDone,
               hp.foldBbToStealChance, hp.foldedBbToSteal,
               hp.raiseToStealChance, hp.raiseToStealDone
        FROM HandsPlayers hp JOIN Players p ON p.id = hp.playerId
        """
    )
    rows = {row[0]: row[1:] for row in cursor.fetchall()}

    assert rows["Small"] == (True, True, True, False, False, False, False)
    assert rows["Big"] == (False, False, False, True, True, False, False)


def test_intervening_caller_does_not_create_btn_steal_or_gp_open_opportunity(importer, fresh_db, tmp_path) -> None:
    hand = """PokerStars Game #99000000015: Hold'em No Limit ($0.05/$0.10 USD) - 2009/11/25 6:21:05 ET
Table 'Test VI' 6-max Seat #4 is the button
Seat 1: UTG ($10 in chips)
Seat 2: HJ ($10 in chips)
Seat 3: CO ($10 in chips)
Seat 4: Btn ($10 in chips)
Seat 5: Small ($10 in chips)
Seat 6: Big ($10 in chips)
Small: posts small blind $0.05
Big: posts big blind $0.10
*** HOLE CARDS ***
Dealt to Btn [4c 8h]
UTG: calls $0.10
HJ: folds
CO: folds
Btn: raises $0.30 to $0.40
Small: folds
Big: folds
UTG: folds
Uncalled bet ($0.30) returned to Btn
Btn collected $0.35 from pot
*** SUMMARY ***
Total pot $0.35 | Rake $0
Seat 1: UTG folded before Flop
Seat 2: HJ folded before Flop
Seat 3: CO folded before Flop
Seat 4: Btn collected ($0.35)
Seat 5: Small folded before Flop
Seat 6: Big folded before Flop
"""
    path = tmp_path / "intervening_limper_before_btn.txt"
    path.write_text(hand, encoding="utf-8")
    importer.addBulkImportImportFileOrDir(str(path))
    importer.runImport()

    cursor = fresh_db.get_cursor()
    cursor.execute(
        """
        SELECT p.name, hp.raiseFirstInChance, hp.raisedFirstIn,
               hp.stealChance, hp.stealDone, hp.cnt_gp_open_opp
        FROM HandsPlayers hp JOIN Players p ON p.id = hp.playerId
        """
    )
    rows = {row[0]: row[1:] for row in cursor.fetchall()}

    assert rows["Btn"] == (False, False, False, False, 0)
    assert rows["UTG"] == (True, False, False, False, 1)
