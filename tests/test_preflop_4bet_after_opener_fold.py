"""Preflop 4-bet actions remain visible after the original opener folds (#1451)."""

from pathlib import Path

import pytest

from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.DerivedStats import DerivedStats
from fpdb_3_legacy.Importer import Importer
from fpdb_3_legacy.PokerStarsToFpdb import PokerStars
from tests.helpers import analytics_golden as golden
from tests.helpers.declared_history import add_declared_fixture


class _Config:
    def get_import_parameters(self):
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

    def get_site_id(self, _site_name):
        return 32


@pytest.mark.parametrize(
    ("hand_id", "later_actions", "expected_c4b_done", "expected_fold_to_4b", "summary"),
    [
        (
            "99000000003",
            "Btn: folds\nUncalled bet ($0.70) returned to Small\nSmall collected $1.00 from pot",
            False,
            (False, False),
            "Total pot $1.00 | Rake $0\nSeat 1: Co folded before Flop\nSeat 2: Btn folded before Flop\n"
            "Seat 3: Small collected ($1.00)\nSeat 4: Big folded before Flop",
        ),
        (
            "99000000013",
            "Btn: raises $1.40 to $2.40\nSmall: folds\nUncalled bet ($1.40) returned to Btn\nBtn collected $2.40 from pot",
            True,
            (True, True),
            "Total pot $2.40 | Rake $0\nSeat 1: Co folded before Flop\nSeat 2: Btn collected ($2.40)\n"
            "Seat 3: Small folded before Flop\nSeat 4: Big folded before Flop",
        ),
        (
            "99000000013",
            "Btn: folds\nSmall collected $1.75 from pot",
            False,
            (False, False),
            "Total pot $1.75 | Rake $0\nSeat 1: Co folded before Flop\nSeat 2: Btn folded before Flop\n"
            "Seat 3: Small collected ($1.75)\nSeat 4: Big folded before Flop",
        ),
        (
            "99000000013",
            "Btn: calls $0.70\n*** FLOP *** [9h Kd 9d]\nSmall: bets $0.30 to $0.30\nBtn: folds\n"
            "Uncalled bet ($0.30) returned to Small\nSmall collected $2.40 from pot",
            False,
            (False, False),
            "Total pot $2.40 | Rake $0\nBoard [9h Kd 9d]\nSeat 1: Co folded before Flop\n"
            "Seat 2: Btn folded on the Flop\nSeat 3: Small collected ($2.40)\nSeat 4: Big folded before Flop",
        ),
        (
            "99000000013",
            "Btn: raises $1.40 to $2.40\nSmall: raises $1.60 to $4.00\nBtn: folds\n"
            "Uncalled bet ($1.60) returned to Small\nSmall collected $5.20 from pot",
            True,
            (True, False),
            "Total pot $5.20 | Rake $0\nSeat 1: Co folded before Flop\nSeat 2: Btn folded before Flop\n"
            "Seat 3: Small collected ($5.20)\nSeat 4: Big folded before Flop",
        ),
    ],
    ids=[
        "no-further-action-negative-control",
        "caller-4bets-then-squeezer-folds",
        "caller-folds-after-opener",
        "caller-calls-squeeze",
        "squeezer-5bets",
    ],
)
def test_squeeze_actions_continue_after_opener_folds(
    hand_id, later_actions, expected_c4b_done, expected_fold_to_4b, summary
):
    parser = PokerStars(config=_Config())
    parser.obs = f"""PokerStars Game #{hand_id}: Hold'em No Limit ($0.05/$0.10 USD) - 2009/11/25 6:21:05 ET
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
Big: folds
Co: folds
{later_actions}
*** SUMMARY ***
{summary}
"""
    parser.index = 0
    parser.readFile = lambda: True
    raw_hands = parser.allHandsAsList()
    assert len(raw_hands) == 1
    hand = parser.processHand(raw_hands[0])

    stats = DerivedStats()
    stats.getStats(hand)

    assert stats.handsplayers["Co"]["street0_FoldTo3BChance"] is True
    assert stats.handsplayers["Co"]["street0_FoldTo3BDone"] is True
    assert stats.handsplayers["Btn"]["street0_C4BChance"] is True
    assert stats.handsplayers["Btn"].get("street0_C4BDone", False) is expected_c4b_done
    assert stats.handsplayers["Btn"].get("street0_FoldTo4BChance", False) is False
    assert stats.handsplayers["Btn"].get("street0_FoldTo4BDone", False) is False
    assert stats.handsplayers["Small"].get("street0_FoldTo4BChance", False) is expected_fold_to_4b[0]
    assert stats.handsplayers["Small"].get("street0_FoldTo4BDone", False) is expected_fold_to_4b[1]


def test_real_import_persists_c4b_and_fold_to_4b_after_opener_fold(tmp_path: Path) -> None:
    hand_path = tmp_path / "squeeze_then_caller_4bets.txt"
    hand_path.write_text(
        """PokerStars Game #99000000013:  Hold'em No Limit ($0.05/$0.10 USD) - 2009/11/25 6:21:05 ET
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
Big: folds
Co: folds
Btn: raises $1.40 to $2.40
Small: folds
Uncalled bet ($1.40) returned to Btn
Btn collected $2.40 from pot
*** SUMMARY ***
Total pot $2.40 | Rake $0
Seat 1: Co folded before Flop
Seat 2: Btn collected ($2.40)
Seat 3: Small folded before Flop
Seat 4: Big folded before Flop
""",
        encoding="utf-8",
    )
    db_dir = tmp_path / "db"
    db_dir.mkdir()
    config = golden.build_config(db_dir)
    database = Database(config)
    database.recreate_tables()
    importer = Importer(caller=None, settings={"testData": False, "threads": 1}, config=config, sql=None)
    importer.database = database
    add_declared_fixture(importer, hand_path, "PokerStars", "PokerStars.COM")
    importer.runImport()

    cursor = database.get_cursor()

    def hand_player_rows():
        rows = cursor.execute(
            """SELECT p.name, hp.street0_FoldTo3BChance, hp.street0_FoldTo3BDone,
                      hp.street0_C4BChance, hp.street0_C4BDone,
                      hp.street0_FoldTo4BChance, hp.street0_FoldTo4BDone,
                      hp.enum_p_4bet_action
               FROM HandsPlayers hp JOIN Hands h ON h.id = hp.handId
               JOIN Players p ON p.id = hp.playerId WHERE h.siteHandNo = ?""",
            ("99000000013",),
        ).fetchall()
        return {name: tuple(values) for name, *values in rows}

    expected_rows = {
        "Co": (True, True, False, False, False, False, "N"),
        "Btn": (False, False, True, True, False, False, "N"),
        "Small": (False, False, False, False, True, True, "F"),
    }
    assert {name: hand_player_rows()[name] for name in expected_rows} == expected_rows

    def hud_counters(player_name: str):
        player_id = cursor.execute("SELECT id FROM Players WHERE name = ?", (player_name,)).fetchone()[0]
        return cursor.execute(
            """SELECT sum(street0_C4BChance), sum(street0_C4BDone),
                      sum(street0_FoldTo4BChance), sum(street0_FoldTo4BDone),
                      sum(cnt_p_face_4bet), sum(cnt_p_call_4bet), sum(cnt_p_raise_4bet)
               FROM HudCache WHERE playerId = ?""",
            (player_id,),
        ).fetchone()

    assert hud_counters("Btn") == (1, 1, 0, 0, 0, 0, 0)
    assert hud_counters("Small") == (0, 0, 1, 1, 1, 0, 0)
    database.rebuild_cache(None, None, "HudCache")
    assert {name: hand_player_rows()[name] for name in expected_rows} == expected_rows
    assert hud_counters("Btn") == (1, 1, 0, 0, 0, 0, 0)
    assert hud_counters("Small") == (0, 0, 1, 1, 1, 0, 0)
    database.disconnect()
