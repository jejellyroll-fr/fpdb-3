"""Regression probes for FPDB-3, based on the formats discussed in PokeitCo/fpdb-chaz #138, #140 and #142.

All three histories are synthetic. Run from an FPDB-3 checkout with the usual dependencies:
    python -m pytest -o addopts= -q /path/to/test_fpdb3_parser_regressions.py
The assertions describe the wanted behaviour. Several intentionally fail on 0d94c786 and v3.11.1.
No DB, network, player data or external fixture is required by these tests.
"""

from decimal import Decimal
from unittest import TestCase

from fpdb_3_legacy.EverleafToFpdb import Everleaf
from fpdb_3_legacy.HandHistoryConverter import FpdbHandPartial, FpdbParseError
from fpdb_3_legacy.PokerStarsToFpdb import PokerStars
from fpdb_3_legacy.WinningToFpdb import Winning


class ProbeConfig:
    def get_site_id(self, name):
        return {"PokerStars": 32, "WinningPoker": 24}.get(name, 0)

    def get_import_parameters(self):
        return {
            "timezone": "UTC", "importFilters": [], "saveActions": True,
            "callFpdbHud": False, "cacheSessions": False, "publicDB": False,
        }


def parse(converter, text):
    site, path = ("WinningPoker", "HH20160510 G9000123.txt") if converter is Winning else ("PokerStars", "example.txt")
    reader = converter(ProbeConfig(), in_path=path, autostart=False, sitename=site)
    reader.setFileType("", "utf8")
    reader.whole_file = text
    return reader.processHand(text)


WINNING = """Game started at: 2016/5/10 14:25:11
Game ID: 9000123 0.02/0.05 Testroom - 6-Max (PRR) - 16 (Hold'em)
Seat 3 is the button
Seat 1: Blue (5.00).
Seat 2: Green (4.10).
Seat 3: Hero (8.80).
Seat 4: Red (4.00).
Seat 5: Gold (6.00).
Player Red has small blind (0.02)
Player Gold has big blind (0.05)
Player Blue straddle (0.10)
Player Red received a card.
Player Gold received a card.
Player Blue received a card.
Player Green received a card.
Player Hero received card: [5d]
Player Red received a card.
Player Gold received a card.
Player Blue received a card.
Player Green received a card.
Player Hero received card: [8h]
Player Green folds
Player Hero folds
Player Red calls (0.08)
Player Gold folds
Player Blue checks
*** FLOP ***: [2d 7s Kh]
Player Red checks
Player Blue bets (0.18)
Player Red folds
Uncalled bet (0.18) returned to Blue
Player Blue mucks cards
------ Summary ------
Pot: 0.24. Rake 0.01
Board: [2d 7s Kh]
*Player Blue mucks (does not show cards). Bets: 0.10. Collects: 0.24. Wins: 0.14.
Player Green does not show cards. Bets: 0. Collects: 0. Loses: 0.
Player Hero does not show cards. Bets: 0. Collects: 0. Loses: 0.
Player Red does not show cards. Bets: 0.10. Collects: 0. Loses: 0.10.
Player Gold does not show cards. Bets: 0.05. Collects: 0. Loses: 0.05.
Game ended at: 2016/5/10 14:25:38"""


STARS = """PokerStars Hand #230000088812:  6 Card Omaha Pot Limit ($0.05/$0.10 USD) - 2022/09/21 18:00:00 EET [2022/09/21 11:00:00 ET]
Table 'Test Table' 6-max Seat #1 is the button
Seat 1: Atlas ($12 in chips)
Seat 2: Hero ($20 in chips)
Seat 3: Nova ($16 in chips)
Hero: posts small blind $0.05
Nova: posts big blind $0.10
*** HOLE CARDS ***
Dealt to Hero [2h 3h 4h 5h 6h Kh]
Atlas: calls $0.10
Hero: folds
Nova: checks
*** FLOP *** [4c 5d 8h]
Nova: bets $0.20
Atlas: calls $0.20
*** TURN *** [4c 5d 8h] [Ts]
Nova: checks
Atlas: checks
*** RIVER *** [4c 5d 8h Ts] [6s]
Nova: bets $0.40
Atlas: calls $0.40
*** SHOW DOWN ***
Nova: shows [7h 9c Ah Kd 3d 3c] (a straight, Six to Ten)
Atlas: mucks hand
Nova collected $1.39 from pot
*** SUMMARY ***
Total pot $1.45 | Rake $0.06
Board [4c 5d 8h Ts 6s]
Seat 1: Atlas (button) mucked [Ac Ad Kc Qh Tc 9s]
Seat 2: Hero (small blind) folded before Flop
Seat 3: Nova (big blind) showed [7h 9c Ah Kd 3d 3c] and won ($1.39) with a straight, Six to Ten"""


class TestStraddle(TestCase):
    def assert_hand(self, hand, who):
        self.assertEqual((hand.totalpot, hand.rake), (Decimal("0.25"), Decimal("0.01")))
        self.assertEqual(len(hand.players), 5)
        self.assertEqual({p[1] for p in hand.players}, {who, "Green", "Hero", "Red", "Gold"})
        self.assertEqual(hand.actions["PREFLOP"][0][0], who)
        self.assertEqual(dict(hand.collectees), {who: Decimal("0.24")})

    def test_control(self):
        self.assert_hand(parse(Winning, WINNING), "Blue")

    def test_posts_straddle(self):
        hand = parse(Winning, WINNING.replace("Blue straddle", "Blue posts straddle"))
        self.assert_hand(hand, "Blue")
        self.assertEqual(hand.actions, parse(Winning, WINNING).actions)

    def test_seated_name_ending_in_posts(self):
        self.assert_hand(parse(Winning, WINNING.replace("Blue", "Blue posts")), "Blue posts")

    def test_seated_name_and_explicit_posts(self):
        text = WINNING.replace("Blue", "Blue posts").replace("posts straddle", "posts posts straddle")
        self.assert_hand(parse(Winning, text), "Blue posts")


class TestPLO6River(TestCase):
    def assert_river(self, text):
        hand = parse(PokerStars, text)
        self.assertEqual(hand.gametype["category"], "6_omahahi")
        self.assertEqual((hand.totalpot, hand.rake), (Decimal("1.45"), Decimal("0.06")))
        self.assertEqual(hand.board["RIVER"], ["6s"])
        self.assertEqual(
            [tuple(a[:3]) for a in hand.actions["RIVER"]],
            [("Nova", "bets", Decimal("0.40")), ("Atlas", "calls", Decimal("0.40"))],
        )
        self.assertEqual(hand.actions, parse(PokerStars, STARS).actions)

    def test_control(self):
        self.assert_river(STARS)

    def test_blank_river(self):
        self.assert_river(STARS.replace("Ts] [6s]", "Ts] []"))

    def test_pocket_instead_of_river(self):
        self.assert_river(STARS.replace("Ts] [6s]", "Ts] [2h 3h 4h 5h 6h Kh]"))

    def test_conflicting_prefix_should_not_be_accepted(self):
        text = STARS.replace("Ts] [6s]", "Ts] []").replace("Board [4c 5d 8h Ts 6s]", "Board [4c 5d 8h Td 6s]")
        with self.assertRaises((FpdbHandPartial, FpdbParseError)):
            parse(PokerStars, text)

    def test_no_summary_card_should_not_be_accepted(self):
        text = STARS.replace("Ts] [6s]", "Ts] []").replace("Board [4c 5d 8h Ts 6s]", "Board [4c 5d 8h Ts]")
        with self.assertRaises((FpdbHandPartial, FpdbParseError)):
            parse(PokerStars, text)


def derive(reader, text):
    hand = parse(reader, text)
    # Unique, deterministic IDs for the in-memory statistics calculation only.
    hand.playerIds = {player[1]: player[0] for player in hand.players}
    hand.assembleHand()
    return hand


class TestDerivedStatistics(TestCase):
    def assert_straddle(self, text):
        h = derive(Winning, text)
        self.assertEqual(h.handsplayers["Blue"]["totalProfit"], 14)
        self.assertEqual(h.hands["seats"], 5)
        self.assertNotIn("Blue posts", h.handsplayers)
        self.assertTrue(h.handsplayers["Blue"]["street0VPI"])
        self.assertTrue(h.handsplayers["Blue"]["street0Aggr"])

    def test_straddle_control(self):
        self.assert_straddle(WINNING)

    def test_straddle_profit_and_attribution(self):
        self.assert_straddle(WINNING.replace("Blue straddle", "Blue posts straddle"))

    def assert_profits(self, card):
        h = derive(PokerStars, STARS.replace("Ts] [6s]", "Ts] " + card))
        profits = {name: row["totalProfit"] for name, row in h.handsplayers.items()}
        self.assertEqual(sum(profits.values()), -6, profits)
        self.assertEqual(profits, {"Nova": 69, "Atlas": -70, "Hero": -5})
        self.assertEqual(h.handsplayers["Atlas"]["street3Calls"], 1)
        self.assertTrue(h.handsplayers["Nova"]["street3Aggr"])
        self.assertEqual(h.hands["street3Pot"], 145)

    def test_river_control(self):
        self.assert_profits("[6s]")

    def test_river_profit_blank(self):
        self.assert_profits("[]")

    def test_river_profit_pocket(self):
        self.assert_profits("[2h 3h 4h 5h 6h Kh]")


EVERLEAF = """- - Grand Poker - Game #12000234
***** Hand history for game #12000234 *****
Blinds $1/$2 PL Omaha Hi/Lo - 9 Max - 2020/08/05 - 13:15:00
Table Ledger
Seat 2 is the button
Total number of players: 2
Seat 1: Coral ( $ 100 USD )
Seat 2: Hero ( $ 110 USD )
Hero: posts small blind [$ 1 USD]
Coral: posts big blind [$ 2 USD]
** Dealing down cards **
Dealt to Hero [ 4s, 2h, 5s, 8s ]
Hero raises [$ 5 USD]
Coral calls [$ 4 USD]
** Dealing Flop ** [ 2d, Qd, 6h ]
Coral checks
Hero checks
** Dealing Turn ** [ 6s ]
Coral checks
Hero checks
** Dealing River ** [ Ac ]
Coral: bets [$ 10 USD]
Hero calls [$ 10 USD]
Coral shows [ 9s, 4d, Kd, 5d ] a pair of sixes
Hero shows [ 4s, 2h, 5s, 8s ] two pairs, sixes and twos
Hero wins high $ 15.80 USD from main pot with two pairs, sixes and twos [ 8s, 6h, 6s, 2h, 2d ]
Hero wins low $ 7.90 USD from main pot with 6, 5, 4, 2, A [ Ac, 6h, 5s, 4s, 2d ]
Coral wins low $ 7.90 USD from main pot with 6, 5, 4, 2, A [ Ac, 6h, 5d, 4d, 2d ]
"""


class TestEverleaf(TestCase):
    def assert_payouts(self, text):
        reader = Everleaf(ProbeConfig(), in_path="example.txt", autostart=False, sitename="Everleaf")
        reader.setFileType("", "utf8")
        reader.whole_file = text
        h = reader.processHand(text)
        self.assertEqual(h.totalpot, Decimal("32.00"))
        self.assertEqual(h.rake, Decimal("0.40"), dict(h.collectees))
        self.assertEqual(dict(h.collectees), {"Hero": Decimal("23.70"), "Coral": Decimal("7.90")})

    def test_double_space_control(self):
        self.assert_payouts(EVERLEAF.replace(" high ", "  high  ").replace(" low ", "  low  "))

    def test_single_space_split(self):
        self.assert_payouts(EVERLEAF)
