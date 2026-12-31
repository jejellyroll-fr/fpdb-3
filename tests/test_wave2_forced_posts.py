"""Independent synthetic GGPoker forced-post regressions for Wave 2."""

from decimal import Decimal
from pathlib import Path

import pytest

from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.DerivedStats import DerivedStats
from fpdb_3_legacy.GGPokerToFpdb import GGPoker
from fpdb_3_legacy.Importer import Importer
from fpdb_3_legacy.raise_eligibility import PreActionBettingState, _forced_post_actions
from tests.helpers.analytics_golden import build_config
from tests.helpers.declared_history import add_declared_fixture

ROOT = Path(__file__).resolve().parents[1]
D = Decimal

# The small blind's straddle is a running total, including the small blind.
# The same player can print successive restraddles.
HISTORY = """Poker Hand #OM313718456: PLO ($0.01/$0.02) - 2022/07/10 21:30:00
Table 'Synthetic' 6-max Seat #5 is the button
Seat 1: Small ($10 in chips)
Seat 2: Big ($10 in chips)
Seat 3: Other ($10 in chips)
Small: posts small blind $0.01
Big: posts big blind $0.02
Small: {verb}$0.04
Small: {verb}$0.08
Small: {verb}$0.16
*** HOLE CARDS ***
Dealt to Small [7s Jd Qs Qh]
Other: folds
Big: calls $0.14
*** FLOP *** [Tc 9h 3h]
Big: checks
Small: checks
*** TURN *** [Tc 9h 3h] [4d]
Big: checks
Small: checks
*** RIVER *** [Tc 9h 3h 4d] [6s]
Big: checks
Small: checks
*** SHOWDOWN ***
Small collected $0.31 from pot
*** SUMMARY ***
Total pot $0.32 | Rake $0.01 | Jackpot $0 | Bingo $0
Board [Tc 9h 3h 4d 6s]
"""


def parse_history(tmp_path, text):
    path = tmp_path / "synthetic.txt"
    path.write_text(text, encoding="utf-8")
    config = build_config(tmp_path, config_file=ROOT / "HUD_config.xml.example")
    return GGPoker(config=config, in_path=str(path), autostart=True).getProcessedHands()[0]


@pytest.mark.parametrize("verb", ["straddle ", "posts straddle "])
def test_straddle_syntaxes_preserve_live_total_and_order(tmp_path, verb):
    hand = parse_history(tmp_path, HISTORY.format(verb=verb))

    assert hand.actions["BLINDSANTES"] == [
        ("Small", "straddle", D("0.16"), False),
        ("Big", "big blind", D("0.02"), False),
    ]
    assert hand.pot.committed == {"Small": D("0.16"), "Big": D("0.16"), "Other": D("0")}
    assert hand.lastBet["PREFLOP"] == D("0.16")


def test_straddle_words_in_non_action_text_do_not_create_posts():
    text = "Small: says posts straddle $0.16\nComment: mentions straddle $0.16\n"
    assert not list(GGPoker.re_post_straddle.finditer(text))


def test_forced_all_in_has_no_voluntary_street_decision(tmp_path):
    history = (
        HISTORY.format(verb="posts straddle ")
        .replace("Small ($10 in chips)", "Small ($0.16 in chips)")
        .replace("Small: checks\n", "")
    )
    hand = parse_history(tmp_path, history)
    assert hand.actions["BLINDSANTES"][0] == ("Small", "straddle", D("0.16"), True)
    assert all(action[0] != "Small" for action in hand.actions["PREFLOP"])
    stats = DerivedStats()
    stats.getStats(hand)
    player = stats.handsplayers["Small"]
    assert player["wentAllIn"] is True
    assert player["street0VPIChance"] is False
    assert player["street0VPI"] is False
    assert "street-1AllIn" not in player
    assert player["street0AllIn"] is False
    assert player["street0OpenLimpChance"] is False
    assert player["raisedFirstIn"] is False


@pytest.mark.parametrize(
    ("kind", "live", "price", "due", "minimum_to"),
    [
        ("big blind", D("0.20"), D("0.20"), D("0.20"), D("0.30")),
        ("dead blind", D("0"), D("0.10"), D("0.10"), D("0.20")),
    ],
)
def test_equal_forced_debit_different_live_price(kind, live, price, due, minimum_to):
    state = PreActionBettingState({"A": D("1"), "B": D("1"), "C": D("1")}, minimum_raise=D("0.10"))
    for post in (("B", "big blind", D("0.10"), False), ("A", kind, D("0.20"), False)):
        actions = _forced_post_actions(post, {"A", "B", "C"})
        assert actions is not None
        for action in actions:
            state.apply(action)
    assert state.remaining["A"] == D("0.80")
    assert state.street_commitment["A"] == live
    assert state.dead_contribution["A"] == D("0.20") - live
    assert sum(state.street_commitment.values()) + sum(state.dead_contribution.values()) == D("0.30")
    decision = state.decision("C")
    assert decision.live_price == price
    assert decision.to_call == due
    assert decision.live_price + decision.last_full_raise == minimum_to
    assert decision.pot_unopened is True
    assert decision.can_call and decision.can_raise


def test_ambiguous_combined_post_does_not_invent_live_dead_split():
    assert _forced_post_actions(("A", "both", D("0.15"), False), {"A"}) is None


# Independently counted first-in positive-call decisions from the public fixture.
# Seats are local to each hand. A free extra-BB check does not open the pot.
EXTRA_BB = {
    35824123646: ((3,), 3),
    35824150484: ((4,), None),
    35824195938: ((3,), 3),
    35824693077: ((2, 4, 5, 6), 6),
    35824834814: ((2, 4, 5), 5),
    35825152132: ((1, 2, 4, 5), None),
}
STARS = ROOT / "regression-test-files/cash/Stars/Flop/NLHE-6max-USD-0.05-0.10-200911.txt"


def _assert_extra_bb_rows(cursor):
    for hand_id, values in EXTRA_BB.items():
        eligible: tuple[int, ...] = values[0]
        limp_seat = values[1]
        rows = cursor.execute(
            """SELECT hp.seatNo, hp.street0OpenLimpChance, hp.street0OpenLimp,
                      hp.cnt_gp_open_opp, hp.cnt_gp_limp,
                      (SELECT min(a.actionNo) FROM HandsActions a
                       WHERE a.handId = hp.handId AND a.playerId = hp.playerId AND a.street = 0),
                      hp.raiseFirstInChance
               FROM HandsPlayers hp JOIN Hands h ON h.id = hp.handId
               WHERE h.siteHandNo = ?""",
            (hand_id,),
        ).fetchall()
        ordered = sorted((r for r in rows if r[1]), key=lambda r: r[5])
        assert tuple(r[0] for r in ordered) == eligible, hand_id
        for seat, chance, done, gp_open_chance, gp_done, _, rfi_chance in rows:
            expected_chance = seat in eligible
            expected_done = seat == limp_seat
            assert bool(chance) == expected_chance, (hand_id, seat)
            assert bool(done) == expected_done, (hand_id, seat)
            # GP open sizing retains its RFI denominator. GP limp uses
            # street0OpenLimpChance, independently of that denominator.
            assert bool(gp_open_chance) == bool(rfi_chance), (hand_id, seat)
            assert bool(gp_done) == expected_done, (hand_id, seat)


def _assert_cache_matches_players(cursor):
    expected = cursor.execute(
        """SELECT playerId, sum(street0OpenLimpChance), sum(street0OpenLimp),
                  sum(cnt_gp_open_opp), sum(cnt_gp_limp)
           FROM HandsPlayers GROUP BY playerId ORDER BY playerId"""
    ).fetchall()
    actual = cursor.execute(
        """SELECT playerId, sum(street0OpenLimpChance), sum(street0OpenLimp),
                  sum(cnt_gp_open_opp), sum(cnt_gp_limp)
           FROM HudCache GROUP BY playerId ORDER BY playerId"""
    ).fetchall()
    assert actual == expected


def test_public_extra_bb_seats_and_cache_rebuild(tmp_path):
    config = build_config(tmp_path, config_file=ROOT / "HUD_config.xml.example")
    database = Database(config)
    database.recreate_tables()
    importer = Importer(caller=None, settings={"testData": False, "threads": 1}, config=config, sql=None)
    importer.database = database
    try:
        assert add_declared_fixture(importer, STARS, "PokerStars", "PokerStars.COM")
        assert importer.runImport()[0] == 78
        cursor = database.get_cursor()
        _assert_extra_bb_rows(cursor)
        assert cursor.execute(
            """SELECT sum(street0OpenLimp), sum(street0OpenLimpChance), sum(cnt_gp_limp)
               FROM HandsPlayers"""
        ).fetchone() == (32, 230, 32)
        _assert_cache_matches_players(cursor)
        database.rebuild_cache(None, None, "HudCache")
        _assert_extra_bb_rows(cursor)
        _assert_cache_matches_players(cursor)
    finally:
        importer.close()
        database.disconnect()
