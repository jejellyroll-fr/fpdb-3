"""Independent preflop betting-right controls for #1449 and #1450."""

from decimal import Decimal

import pytest

from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.DerivedStats import DerivedStats
from fpdb_3_legacy.Importer import Importer
from fpdb_3_legacy.PokerStarsToFpdb import PokerStars
from fpdb_3_legacy.raise_eligibility import hand_decision_timeline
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


def _parse(text):
    parser = PokerStars(config=_Config())
    parser.obs = text
    parser.index = 0
    parser.readFile = lambda: True
    raw = parser.allHandsAsList()
    assert len(raw) == 1
    hand = parser.processHand(raw[0])
    stats = DerivedStats()
    stats.getStats(hand)
    return hand, stats


def _opener_response(big_stack="1", multiway=False):
    # Big puts in exactly 1.00. With a 1.00 starting stack and Small
    # already folded, no opponent can respond to a further raise.
    # A deep Big or a still-live Small supplies a responsive opponent.
    small_action = "calls $0.25" if multiway else "folds"
    small_after = "Small: folds\n" if multiway else ""
    allin = " and is all-in" if big_stack == "1" else ""
    total = "0.90" if multiway else "0.65"
    return f"""PokerStars Game #99000000005:  Hold'em No Limit ($0.05/$0.10 USD) - 2009/11/25 6:21:05 ET
Table 'Test IV' 6-max Seat #2 is the button
Seat 1: Co ($10 in chips)
Seat 2: Btn ($10 in chips)
Seat 3: Small ($10 in chips)
Seat 4: Big (${big_stack} in chips)
Small: posts small blind $0.05
Big: posts big blind $0.10
*** HOLE CARDS ***
Dealt to Big [4c 8h]
Co: folds
Btn: raises $0.20 to $0.30
Small: {small_action}
Big: raises $0.70 to $1{allin}
Btn: folds
{small_after}Uncalled bet ($0.70) returned to Big
Big collected ${total} from pot
*** SUMMARY ***
Total pot ${total} | Rake $0
Seat 1: Co folded before Flop
Seat 2: Btn folded before Flop
Seat 3: Small folded before Flop
Seat 4: Big collected (${total})
"""


@pytest.mark.parametrize(
    ("big_stack", "multiway", "expected_raise"),
    [
        ("1", False, False),
        ("10", False, True),
        ("1", True, True),
    ],
    ids=["heads-up-shove", "deep-raiser", "live-side-pot-opponent"],
)
def test_99000000005_opener_separate_decisions(big_stack, multiway, expected_raise):
    hand, stats = _parse(_opener_response(big_stack, multiway))
    actions = hand.actions[hand.actionStreets[1]]
    index = next(i for i, a in enumerate(actions) if a[0] == "Btn" and a[1] == "folds")
    timeline = hand_decision_timeline(hand)
    assert timeline.decisions is not None
    response = timeline.decisions[(hand.actionStreets[1], index)]
    assert response.to_call == Decimal("0.70")
    assert response.can_raise is expected_raise
    assert response.reason == ("raise_open" if expected_raise else "no_responsive_opponent")
    btn = stats.handsplayers["Btn"]
    assert bool(btn["street0AggrChance"]) is True
    assert bool(btn["street0Aggr"]) is True
    assert bool(btn["street0_FoldTo3BChance"]) is True
    assert bool(btn["street0_FoldTo3BDone"]) is True
    assert bool(btn.get("street0_4BChance", False)) is expected_raise
    assert bool(btn.get("street0_4BDone", False)) is False


def test_99000000005_stored_opener_rights(tmp_path):
    hand_path = tmp_path / "synthetic.txt"
    hand_path.write_text(_opener_response(), encoding="utf-8")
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

    def stored():
        return cursor.execute(
            """SELECT hp.street0AggrChance, hp.street0Aggr, hp.street0_FoldTo3BChance,
                      hp.street0_FoldTo3BDone, hp.street0_4BChance, hp.street0_4BDone
               FROM HandsPlayers hp JOIN Players p ON p.id=hp.playerId
               JOIN Hands h ON h.id=hp.handId WHERE h.siteHandNo=? AND p.name=?""",
            ("99000000005", "Btn"),
        ).fetchone()

    assert tuple(stored()) == (1, 1, 1, 1, 0, 0)
    database.rebuild_cache(None, None, "HudCache")
    assert tuple(stored()) == (1, 1, 1, 1, 0, 0)
    database.disconnect()


def _squeeze_history(stack):
    # BB has already posted 0.10 and faces a price of 0.30 after BTN
    # opens and SB calls. Only the deep stack can put in a raise.
    return f"""PokerStars Game #99000000011: Hold'em No Limit ($0.05/$0.10 USD) - 2009/11/25 6:21:05 ET
Table 'Test IV' 6-max Seat #2 is the button
Seat 1: Co ($10 in chips)
Seat 2: Btn ($10 in chips)
Seat 3: Small ($10 in chips)
Seat 4: Big (${stack} in chips)
Small: posts small blind $0.05
Big: posts big blind $0.10
*** HOLE CARDS ***
Dealt to Big [4c 8h]
Co: folds
Btn: raises $0.20 to $0.30
Small: calls $0.25
Big: folds
*** FLOP *** [2s 7d 9c]
Small: checks
Btn: bets $0.40
Small: folds
Uncalled bet ($0.40) returned to Btn
Btn collected $0.70 from pot
*** SUMMARY ***
Total pot $0.70 | Rake $0
Board [2s 7d 9c]
Seat 1: Co folded before Flop
Seat 2: Btn collected ($0.70)
Seat 3: Small folded on the Flop
Seat 4: Big folded before Flop
"""


@pytest.mark.parametrize(("stack", "expected"), [("0.20", False), ("0.30", False), ("10", True)])
def test_99000000011_squeeze_requires_chips_beyond_call(stack, expected):
    _, stats = _parse(_squeeze_history(stack))
    big = stats.handsplayers["Big"]
    assert bool(big["street0VPIChance"]) is True
    assert bool(big["street0AggrChance"]) is expected
    assert bool(big.get("street0_3BChance", False)) is expected
    assert bool(big.get("street0_SqueezeChance", False)) is expected


def test_99000000011_deep_squeeze_is_counted():
    history = _squeeze_history("10")
    history = (
        history[: history.index("Big: folds")]
        + """Big: raises $0.70 to $1
Btn: folds
Small: folds
Uncalled bet ($0.70) returned to Big
Big collected $0.90 from pot
*** SUMMARY ***
Total pot $0.90 | Rake $0
Seat 1: Co folded before Flop
Seat 2: Btn folded before Flop
Seat 3: Small folded before Flop
Seat 4: Big collected ($0.90)
"""
    )
    _, stats = _parse(history)
    big = stats.handsplayers["Big"]
    for field in ("street0_3BChance", "street0_3BDone", "street0_SqueezeChance", "street0_SqueezeDone"):
        assert bool(big[field]) is True


@pytest.mark.parametrize(("stack", "expected"), [("0.20", 0), ("0.30", 0), ("10", 1)])
def test_99000000011_stored_squeeze_denominators(tmp_path, stack, expected):
    history = tmp_path / "synthetic.txt"
    history.write_text(_squeeze_history(stack), encoding="utf-8")
    db_dir = tmp_path / "db"
    db_dir.mkdir()
    config = golden.build_config(db_dir)
    database = Database(config)
    database.recreate_tables()
    importer = Importer(caller=None, settings={"testData": False, "threads": 1}, config=config, sql=None)
    importer.database = database
    add_declared_fixture(importer, history, "PokerStars", "PokerStars.COM")
    importer.runImport()
    cursor = database.get_cursor()

    def counters():
        return cursor.execute(
            """SELECT hp.street0_3BChance, hp.street0_SqueezeChance, hc.street0_3BChance,
                      hc.street0_SqueezeChance
               FROM HandsPlayers hp JOIN Players p ON p.id=hp.playerId
               JOIN Hands h ON h.id=hp.handId JOIN HudCache hc ON hc.playerId=p.id
               WHERE h.siteHandNo=? AND p.name=?""",
            ("99000000011", "Big"),
        ).fetchone()

    assert tuple(counters()) == (expected,) * 4
    database.rebuild_cache(None, None, "HudCache")
    assert tuple(counters()) == (expected,) * 4
    database.disconnect()


def _fixed_limit_squeeze_history():
    # The opener and caller are both all-in. Big cannot raise into a dry side pot.
    history = _squeeze_history("10")
    history = (
        history.replace("Hold'em No Limit", "Hold'em Limit")
        .replace("Seat 2: Btn ($10 in chips)", "Seat 2: Btn ($0.20 in chips)")
        .replace("Seat 3: Small ($10 in chips)", "Seat 3: Small ($0.20 in chips)")
        .replace("Btn: raises $0.20 to $0.30", "Btn: raises $0.10 to $0.20 and is all-in")
        .replace("Small: calls $0.25", "Small: calls $0.15 and is all-in")
    )
    history = (
        history[: history.index("*** FLOP ***")]
        + """Small collected $0.50 from pot
*** SUMMARY ***
Total pot $0.50 | Rake $0
Seat 1: Co folded before Flop
Seat 2: Btn showed [As Ad] and lost
Seat 3: Small showed [Ks Kd] and won ($0.50)
Seat 4: Big folded before Flop
"""
    )
    return history


def test_fixed_limit_squeeze_without_responsive_opponent():
    hand, stats = _parse(_fixed_limit_squeeze_history())
    assert hand.gametype["limitType"] == "fl"
    big = stats.handsplayers["Big"]
    assert bool(big["street0_3BChance"]) is False
    assert bool(big["street0_SqueezeChance"]) is False
