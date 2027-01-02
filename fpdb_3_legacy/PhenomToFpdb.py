"""Import the evidenced Phenom fixed-limit Triple Draw text format.

The observed text format is documented from the public sample in
PokeitCo/fpdb-chaz at b26d859a0643281f64bc751b51f21138864df16a:
https://github.com/PokeitCo/fpdb-chaz/blob/b26d859a0643281f64bc751b51f21138864df16a/pyfpdb/regression-test-files/cash/Phenom/Draw/3-Draw-Limit-6max-USD-50-100-202605.hero.draws.txt
The sample is not redistributed. See the import evidence document for limits.

The exported draw count is an observed outcome. A bare stand-pat line does not
establish whether the player chose it or timed out.
"""

from __future__ import annotations

import datetime
import re
from decimal import Decimal

from fpdb_3_legacy import phenom_stud
from fpdb_3_legacy.draw_exchange import DrawExchangeKey, reconstruct_exchange
from fpdb_3_legacy.draw_replacement_storage import STREETS
from fpdb_3_legacy.HandHistoryConverter import FpdbHandPartial, FpdbParseError, HandHistoryConverter
from fpdb_3_legacy.loggingFpdb import get_logger
from fpdb_3_legacy.parse_logging import scoped_private_hand_parse
from fpdb_3_legacy.phenom_hand_id import phenom_hand_id_to_legacy

log = get_logger("phenom")

_HEADER = re.compile(r"^Phenom Poker Hand #(?P<id>[0-9a-f]{12}):", re.MULTILINE)
_CASH = re.compile(
    r"^Phenom Poker Hand #[0-9a-f]+: (?P<game>2-7|A-5) Triple Draw Limit "
    r"\(\$(?P<small>[\d.]+)/\$(?P<big>[\d.]+) USD\) - "
)
_STUD_CASH = re.compile(
    r"^Phenom Poker Hand #[0-9a-f]+: (?P<game>7 Card Stud Hi/Lo|7 Card Stud|2-7 Razz|Razz) Limit "
    r"\(\$(?P<small>[\d.]+)/\$(?P<big>[\d.]+) USD\) - "
)
_DRAW_CASH = re.compile(
    r"^Phenom Poker Hand #[0-9a-f]+: (?P<game>Badugi Limit|Badeucy Limit|2-7 Single Draw No Limit) "
    r"\(\$(?P<small>[\d.]+)/\$(?P<big>[\d.]+) USD\) - "
)
_HOLD_CASH = re.compile(
    r"^Phenom Poker Hand #[0-9a-f]{12}: "
    r"(?P<game>5 Card Omaha Hi/Lo|5 Card Omaha|Omaha Hi/Lo|Omaha) "
    r"(?P<limit>Pot Limit|Limit) \(\$(?P<small>[\d.]+)/\$(?P<big>[\d.]+) USD\) - "
)
_HOLDEM_CASH = re.compile(
    r"^Phenom Poker Hand #[0-9a-f]{12}: (?P<game>Hold'em) "
    r"(?P<limit>No Limit|Limit) \(\$(?P<small>[\d.]+)/\$(?P<big>[\d.]+) USD\) - "
)
_HOLD_CATEGORIES = {
    "Hold'em": "holdem",
    "Omaha": "omahahi",
    "Omaha Hi/Lo": "omahahilo",
    "5 Card Omaha": "5_omahahi",
    "5 Card Omaha Hi/Lo": "5_omaha8",
}
_HOLD_MARKER = re.compile(
    r"^\*\*\* (HOLE CARDS|FLOP|TURN|RIVER|SHOW DOWN|SUMMARY) \*\*\*[^\r\n]*$", re.MULTILINE
)
_DRAW_CATEGORIES = {"Badugi Limit": ("badugi", "fl"), "Badeucy Limit": ("badeucey", "fl"),
                    "2-7 Single Draw No Limit": ("27_1draw", "nl")}
_ANTE = re.compile(r"^(?P<name>.+?): posts (?:the )?ante \$?(?P<amount>[\d.,]+)\s*$", re.MULTILINE)
_BRINGIN = re.compile(r"^(?P<name>.+?): brings[ -]in(?: low)? for \$?(?P<amount>[\d.,]+)\s*$", re.MULTILINE)
_COMPLETE = re.compile(r"completes(?: to)? \$?(?P<amount>[\d.,]+)(?: and is all-in)?\s*$")
_TOUR = re.compile(
    r"^Phenom Poker Hand #[0-9a-f]+: Tournament #(?P<tour>[\w-]+), "
    r"(?P<game>2-7|A-5) Triple Draw Limit - Level (?P<level>\d+) "
    r"\((?P<small>\d+)/(?P<big>\d+)\) - "
)
_DATE = re.compile(r"(?P<date>\d{4}/\d\d/\d\d \d\d:\d\d:\d\d) ET\s*$", re.MULTILINE)
_TABLE = re.compile(
    r"^Table '(?P<table>[^\r\n]+)' (?P<max>\d+)-max"
    r"(?: Seat #(?P<button>\d+) is the button)?\s*$",
    re.MULTILINE,
)
_SEAT = re.compile(r"^Seat (?P<seat>\d+): (?P<name>.+?) \(\$?(?P<stack>[\d.,]+) in chips\)\s*$", re.MULTILINE)
_POST = re.compile(r"^(?P<name>.+?): posts (?P<blind>small|big) blind \$?(?P<amount>[\d.,]+)\s*$", re.MULTILINE)
_SUMMARY_MONEY = re.compile(r"^Total pot \$(?P<total>[\d.,]+) \| Rake \$(?P<rake>[\d.,]+)\s*$", re.MULTILINE)
_MARKER = re.compile(r"^\*\*\* (FIRST DRAW|SECOND DRAW|THIRD DRAW|SHOW DOWN|SUMMARY) \*\*\*\s*$", re.MULTILINE)
_CARDS = re.compile(r"\[([2-9TJQKA][cdhs](?: [2-9TJQKA][cdhs])*)\]")
_ACTION = re.compile(
    r"(?P<verb>checks|folds|stands pat|calls|bets|raises|discards|draws)"
    r"(?: \$?(?P<amount>[\d.,]+))?"
    r"(?: to \$?(?P<to>[\d.,]+))?"
    r"(?: cards?)?(?: \[[^\]]+\])?"
    r"(?: and is all-in)?\s*$"
)


class _DrawForcedBetHooks:
    """The supported draw format has no antes, bring-in or stud pot."""

    def readSTP(self, hand):
        pass

    def readAntes(self, hand):
        pass

    def readBringIn(self, hand):
        pass


class Phenom(_DrawForcedBetHooks, HandHistoryConverter):
    """Fixed-limit 2-7 Triple Draw cash text with fixed-width hand IDs."""

    sitename = "Phenom"
    siteId = 154
    codepage = ("utf8", "cp1252")
    re_identify = _HEADER
    re_SplitHands = re.compile(r"\n(?=Phenom Poker Hand #)")
    _players: re.Pattern[str] | None = None

    def readSupportedGames(self):
        return [["ring", "draw", "fl"], ["ring", "draw", "nl"], ["ring", "stud", "fl"],
                ["ring", "hold", "pl"], ["ring", "hold", "fl"], ["ring", "hold", "nl"]]

    def parseHeader(self, handText: str, whole_file: str) -> dict[str, object]:
        """Return the same game type as the ordinary per-hand header parser."""
        del whole_file
        return self.determineGameType(handText)

    @scoped_private_hand_parse
    def processHand(self, handText):
        hand = super().processHand(handText)
        if hand.gametype["base"] == "hold":
            boards = re.findall(r"^Board \[([^\]]+)\]\s*$", handText, re.MULTILINE)
            actual = [card for street in ("FLOP", "TURN", "RIVER") for card in hand.board.get(street, [])]
            if len(boards) > 1 or (boards and boards[0].split() != actual):
                raise FpdbHandPartial("Phenom summary board differs from the streets")
        summary = list(_SUMMARY_MONEY.finditer(handText))
        if len(summary) != 1:
            raise FpdbHandPartial("Phenom hand lacks a unique pot and rake summary")
        total = self._decimal(summary[0]["total"])
        rake = self._decimal(summary[0]["rake"])
        committed = sum(hand.pot.committed.values()) + sum(hand.pot.common.values()) + hand.pot.stp
        returned = sum(hand.pot.returned.values())
        # The observed export includes the uncalled wager in its summary.
        totals = {committed + returned}
        if hand.gametype["base"] in {"stud", "hold"} or hand.gametype["category"] in {"badugi", "badeucey", "27_1draw"}:
            totals.add(committed)
        if total not in totals or hand.totalcollected + rake != committed:
            raise FpdbHandPartial(
                f"Phenom hand {int(hand.handid):012x} pot, payout and rake do not reconcile: "
                f"summary={total}, committed={committed}, "
                f"returned={returned}, collected={hand.totalcollected}, rake={rake}"
            )
        if total == committed and returned:
            log.warning("Phenom summary excludes an uncalled return of %s", returned)
        return hand

    def determineGameType(self, handText):
        hold = _HOLD_CASH.match(handText) or _HOLDEM_CASH.match(handText)
        if hold:
            stakes = {side: self._decimal(hold[side]) for side in ("small", "big")}
            self._validate_posts(handText, stakes)
            return {"type": "ring", "base": "hold", "category": _HOLD_CATEGORIES[hold["game"]],
                    "limitType": {"Pot Limit": "pl", "Limit": "fl", "No Limit": "nl"}[hold["limit"]],
                    "sb": str(stakes["small"]), "bb": str(stakes["big"]), "currency": "USD"}
        draw = _DRAW_CASH.match(handText)
        if draw:
            stakes = {side: self._decimal(draw[side]) for side in ("small", "big")}
            self._validate_posts(handText, stakes)
            category, limit = _DRAW_CATEGORIES[draw["game"]]
            return {"type": "ring", "base": "draw", "category": category, "limitType": limit,
                    "sb": str(stakes["small"]), "bb": str(stakes["big"]), "currency": "USD"}
        stud = _STUD_CASH.match(handText)
        if stud:
            stakes = {side: self._decimal(stud[side]) for side in ("small", "big")}
            if not 0 < stakes["small"] <= stakes["big"]:
                raise FpdbHandPartial("Invalid Phenom Stud stakes")
            return {
                "type": "ring", "base": "stud", "category": phenom_stud.STUD_GAMES[stud["game"]],
                "limitType": "fl", "sb": str(stakes["small"]), "bb": str(stakes["big"]), "currency": "USD",
            }
        cash = _CASH.match(handText)
        tour = _TOUR.match(handText)
        match = cash or tour
        if match is None:
            raise FpdbParseError("Unsupported Phenom game or header")
        if tour:
            raise FpdbParseError("Phenom tournament UUIDs cannot be stored losslessly")
        if match["game"] != "2-7":
            raise FpdbParseError("Phenom A-5 cash format has not been verified")
        # Header amounts describe the betting limits. Use the actual posted
        # blinds only to validate this evidenced format, not to infer raise caps.
        stakes = {side: self._decimal(match[side]) for side in ("small", "big")}
        self._validate_posts(handText, stakes)
        return {
            "type": "tour" if tour else "ring",
            "base": "draw",
            "category": "27_3draw" if match["game"] == "2-7" else "a5_3draw",
            "limitType": "fl",
            "sb": str(stakes["small"]),
            "bb": str(stakes["big"]),
            "currency": "T$" if tour else "USD",
        }

    def _validate_posts(self, hand_text, stakes):
        posts = list(_POST.finditer(hand_text))
        kinds = [post["blind"] for post in posts]
        if (
            kinds not in (["small", "big"], ["small", "big", "big"])
            or len({post["name"] for post in posts}) != len(posts)
            or any(self._decimal(post["amount"]) != stakes[post["blind"]] for post in posts)
            or any(amount <= 0 for amount in stakes.values())
        ):
            raise FpdbHandPartial("Phenom hand lacks complete blind posts")
        if len(posts) == 3:
            # The evidenced extra big blind checks before the first raise.
            # Without that action its live/dead status is ambiguous.
            if "*** HOLE CARDS ***" in hand_text:
                deal = hand_text.partition("*** HOLE CARDS ***")[2].partition("*** FLOP ***")[0]
            else:
                deal = hand_text.partition("*** DEALING HANDS ***")[2].partition("*** FIRST DRAW ***")[0]
            extra_check = re.search(r"^" + re.escape(posts[2]["name"]) + r": checks\s*$", deal, re.MULTILINE)
            aggression = re.search(r"^.+?: (?:raises|bets)\b", deal, re.MULTILINE)
            if not extra_check or (aggression and extra_check.start() > aggression.start()):
                raise FpdbHandPartial("Phenom extra big blind is not proven live")

    def readHandInfo(self, hand):
        if "*** SUMMARY ***" not in hand.handText:
            raise FpdbHandPartial("Phenom hand has no summary")
        header = _HEADER.search(hand.handText)
        date = _DATE.search(hand.handText)
        table = _TABLE.search(hand.handText)
        if not header or not date or not table:
            raise FpdbHandPartial("Incomplete Phenom hand metadata")
        # The site emits fixed-width 12-digit hexadecimal IDs. BIGINT storage
        # is reversible with format(id, "012x"), including leading zeroes.
        hand.handid = str(phenom_hand_id_to_legacy(header["id"]))
        try:
            parsed_date = datetime.datetime.strptime(date["date"], "%Y/%m/%d %H:%M:%S")
        except ValueError as exc:
            raise FpdbHandPartial("Invalid Phenom hand date") from exc
        hand.startTime = self.changeTimezone(parsed_date, "ET", "UTC")
        hand.tablename = table["table"]
        self.maxseats = int(table["max"])
        hand.maxseats = self.maxseats
        hand.buttonpos = int(table["button"]) if table["button"] else None
        tour = _TOUR.match(hand.handText)
        if tour:
            hand.tourNo = tour["tour"]
            hand.level = int(tour["level"])

    @staticmethod
    def _decimal(amount):
        if not re.fullmatch(r"[0-9]+(?:,[0-9]{3})*(?:\.[0-9]+)?", amount):
            raise FpdbHandPartial("Invalid Phenom monetary amount")
        return Decimal(amount.replace(",", ""))

    @classmethod
    def _money(cls, hand, amount):
        value = cls._decimal(amount)
        return str(value * 100 if hand.tourNo is not None else value)

    def readPlayerStacks(self, hand):
        for seat in _SEAT.finditer(hand.handText.split("*** SUMMARY ***", 1)[0]):
            hand.addPlayer(int(seat["seat"]), seat["name"], self._money(hand, seat["stack"]))

    def compilePlayerRegexs(self, hand):
        names = sorted((p[1] for p in hand.players), key=lambda name: (-len(name), name))
        if len(names) < 2:
            raise FpdbHandPartial("Phenom hand has fewer than two players")
        self._players = re.compile(r"^(?P<name>" + "|".join(map(re.escape, names)) + r"): (?P<action>.+)$")

    def markStreets(self, hand):
        if hand.gametype["base"] == "stud":
            phenom_stud.mark_streets(hand)
            return
        if hand.gametype["base"] == "hold":
            self._mark_hold_streets(hand)
            return
        if "*** DEALING HANDS ***" not in hand.handText:
            raise FpdbHandPartial("Phenom hand lacks a dealing marker")
        body = hand.handText.split("*** DEALING HANDS ***", 1)[1]
        parts = _MARKER.split(body)
        hand.streets["DEAL"] = parts[0]
        street_names = {"FIRST DRAW": "DRAWONE", "SECOND DRAW": "DRAWTWO", "THIRD DRAW": "DRAWTHREE"}
        expected = ["FIRST DRAW", "SECOND DRAW", "THIRD DRAW"]
        if hand.gametype["category"] == "27_1draw":
            expected = expected[:1]
        for marker, text in zip(parts[1::2], parts[2::2], strict=True):
            if marker in {"SHOW DOWN", "SUMMARY"}:
                break
            if not expected or marker != expected.pop(0):
                raise FpdbHandPartial("Phenom draw markers out of order")
            hand.streets[street_names[marker]] = text

    def _mark_hold_streets(self, hand):
        markers = list(_HOLD_MARKER.finditer(hand.handText))
        names = [m[1] for m in markers]
        expected = ["HOLE CARDS", "FLOP", "TURN", "RIVER"]
        streets = [name for name in names if name in expected]
        if (not streets or streets != expected[:len(streets)]
                or names.count("SUMMARY") != 1 or names.count("SHOW DOWN") > 1
                or names != streets + (["SHOW DOWN"] if "SHOW DOWN" in names else []) + ["SUMMARY"]):
            raise FpdbHandPartial("Invalid Phenom community street markers")
        for index, marker in enumerate(markers):
            if marker[1] in expected:
                street_name = "PREFLOP" if marker[1] == "HOLE CARDS" else marker[1]
                hand.streets[street_name] = hand.handText[marker.end():markers[index + 1].start()]

    def readBlinds(self, hand):
        if hand.gametype["base"] == "stud":
            return
        for post in _POST.finditer(hand.handText):
            hand.addBlind(post["name"], post["blind"] + " blind", self._money(hand, post["amount"]))

    def readButton(self, hand):
        pass

    def readAntes(self, hand):
        if hand.gametype["base"] in {"stud", "hold"} or hand.gametype["category"] in {"badugi", "badeucey", "27_1draw"}:
            for ante in _ANTE.finditer(hand.handText):
                hand.addAnte(ante["name"], self._money(hand, ante["amount"]))

    def readBringIn(self, hand):
        if hand.gametype["base"] == "stud":
            bringins = list(_BRINGIN.finditer(hand.handText))
            if len(bringins) != 1:
                raise FpdbHandPartial("Phenom Stud requires one explicit bring-in")
            hand.addBringIn(bringins[0]["name"], self._money(hand, bringins[0]["amount"]))

    def readHoleCards(self, hand):
        if hand.gametype["base"] == "stud":
            phenom_stud.read_cards(hand)
            return
        if hand.gametype["base"] == "hold":
            deals = list(re.finditer(r"^Dealt to (.+?) (\[[^\]]+\])\s*$", hand.streets["PREFLOP"], re.MULTILINE))
            if len(deals) > 1:
                raise FpdbHandPartial("Duplicate Phenom deal")
            for dealt in deals:
                cards = _CARDS.fullmatch(dealt[2])
                size = self._hold_size(hand)
                if not cards or len(cards[1].split()) != size or len(set(cards[1].split())) != size:
                    raise FpdbHandPartial("Invalid Phenom dealt cards")
                hand.hero = dealt[1]
                hand.addHoleCards("PREFLOP", dealt[1], closed=cards[1].split(), dealt=True)
            return
        deals = list(re.finditer(r"^Dealt to (.+?) (\[[^\]]+\])\s*$", hand.handText, re.MULTILINE))
        first_draw = _MARKER.search(hand.handText)
        if hand.gametype["category"] in {"badugi", "badeucey", "27_1draw"}:
            deals = [deal for deal in deals if not first_draw or deal.start() < first_draw.start()]
        if len(deals) > 1 or (deals and first_draw and deals[0].start() > first_draw.start()):
            raise FpdbHandPartial("Duplicate or late Phenom deal")
        for dealt in deals:
            cards = _CARDS.fullmatch(dealt[2])
            size = self._hand_size(hand)
            if not cards or len(cards[1].split()) != size or len(set(cards[1].split())) != size:
                raise FpdbHandPartial("Invalid Phenom dealt cards")
            hand.hero = dealt[1]
            hand.addHoleCards("DEAL", dealt[1], closed=cards[1].split(), dealt=True)

    def readAction(self, hand, street):  # noqa: C901
        if self._players is None:
            raise FpdbHandPartial("Phenom player patterns have not been compiled")
        drawn: set[str] = set()
        discarded: dict[str, tuple[int, list[str]]] = {}
        for line in hand.streets[street].splitlines():
            if line.startswith("Dealt to ") and hand.gametype["category"] in {"badugi", "badeucey", "27_1draw"}:
                if street != "DEAL":
                    self._read_draw_deal(hand, street, line, drawn)
                continue
            player_line = self._players.fullmatch(line)
            if not player_line:
                if ": " in line:
                    raise FpdbHandPartial("Unknown Phenom player")
                continue
            player, action = player_line["name"], player_line["action"]
            if hand.gametype["base"] == "stud" and self._read_stud_post(hand, street, player, action, line):
                continue
            if ("[" in action or "]" in action) and (
                action.count("[") != 1 or action.count("]") != 1 or len(_CARDS.findall(action)) != 1
            ):
                raise FpdbHandPartial("Invalid Phenom action cards")
            match = _ACTION.fullmatch(action)
            if match is None:
                if _POST.fullmatch(line) or _ANTE.fullmatch(line) or action.startswith(("shows ", "mucks ")):
                    continue
                raise FpdbHandPartial("Unrecognized Phenom action")
            if hand.gametype["base"] == "stud" and match["verb"] in ("stands pat", "discards", "draws"):
                raise FpdbHandPartial("Unexpected Phenom Stud draw")
            self._apply_action(hand, street, player, match, drawn, discarded)

    def readCommunityCards(self, hand, street):  # pylint: disable=invalid-name
        pattern = rf"^\*\*\* {street} \*\*\*([^\r\n]*)$"
        lines = list(re.finditer(pattern, hand.handText, re.MULTILINE))
        text = lines[0][1].strip() if len(lines) == 1 else ""
        groups = _CARDS.findall(text)
        if not groups or " ".join(f"[{group}]" for group in groups) != text:
            raise FpdbHandPartial("Invalid Phenom community cards")
        prior = [card for s in ("FLOP", "TURN", "RIVER") if s != street and hand.board.get(s)
                 for card in hand.board[s]]
        expected = 3 if street == "FLOP" else 1
        cards = groups[-1].split() if groups else []
        dealt = {card for groups in hand.holecards.get("PREFLOP", {}).values() for group in groups for card in group}
        if len(cards) != expected or len(set(cards + prior)) != len(cards + prior) or dealt.intersection(cards):
            raise FpdbHandPartial("Invalid Phenom community cards")
        if street == "FLOP" and len(groups) != 1:
            raise FpdbHandPartial("Invalid Phenom community cards")
        if street != "FLOP" and (len(groups) != 2 or groups[0].split() != prior):
            raise FpdbHandPartial("Invalid Phenom community cards")
        hand.setCommunityCards(street, cards)

    def _read_draw_deal(self, hand, street, line, drawn):
        match = re.fullmatch(r"Dealt to (.+?) (\[[^\]]+\])", line)
        cards = _CARDS.fullmatch(match[2]) if match else None
        if not match or not cards or match[1] not in drawn:
            raise FpdbHandPartial("Unpaired Phenom draw deal")
        player, current = match[1], cards[1].split()
        if len(current) != self._hand_size(hand) or len(set(current)) != len(current):
            raise FpdbHandPartial("Invalid Phenom draw deal")
        existing = hand.holecards.get(street, {}).get(player)
        previous = self._previous_cards(hand, street, player)
        discards = [a for a in hand.actions[street] if a[0] == player and a[1] == "discards"]
        if len(discards) != 1:
            raise FpdbHandPartial("Unpaired Phenom draw deal")
        count = int(discards[0][2])
        explicit = set(discards[0][3].split()) if len(discards[0]) > 3 and discards[0][3] else set()
        current_set = set(current)
        if previous is not None:
            previous_set = set(previous)
            if len(current_set - previous_set) > count or (explicit and not (previous_set - explicit) <= current_set):
                raise FpdbHandPartial("Phenom draw deal differs from count or discard")
        if existing:
            known = {card for group in existing for card in group if card != "0x"}
            if not known <= current_set:
                raise FpdbHandPartial("Conflicting Phenom draw deal")
            if all(card != "0x" for group in existing for card in group):
                return
            replacements = [card for card in existing[0] if card != "0x"]
            hand.addHoleCards(street, player, open=replacements, closed=[c for c in current if c not in replacements])
            return
        if previous is not None and len(current_set - set(previous)) == count:
            hand.addHoleCards(street, player, closed=[c for c in current if c in previous],
                              open=[c for c in current if c not in previous])
        else:
            hand.addHoleCards(street, player, closed=current)

    def _read_stud_post(self, hand, street, player, action, line):
        if _BRINGIN.fullmatch(line) or _ANTE.fullmatch(line):
            return True
        complete = _COMPLETE.fullmatch(action)
        if complete:
            hand.addComplete(street, player, self._money(hand, complete["amount"]))
            return True
        return False

    def _apply_action(self, hand, street, player, match, drawn, discarded):
        verb, amount, to = match["verb"], match["amount"], match["to"]
        if verb == "checks":
            hand.addCheck(street, player)
        elif verb == "folds":
            hand.addFold(street, player)
        elif verb == "stands pat":
            if player in drawn:
                raise FpdbHandPartial("Duplicate Phenom draw")
            drawn.add(player)
            hand.addStandsPat(street, player)
        elif verb in {"discards", "draws"}:
            self._read_draw(hand, street, player, verb, amount, match.string, drawn, discarded)
        else:
            self._read_wager(hand, street, player, verb, amount, to)

    def _read_wager(self, hand, street, player, verb, amount, to):
        if amount is None:
            raise FpdbHandPartial("Phenom wager lacks amount")
        if verb == "calls":
            hand.addCall(street, player, self._money(hand, amount))
        elif verb == "raises" and to is not None:
            total = self._money(hand, to)
            increment = Decimal(self._money(hand, amount))
            if increment <= 0 or Decimal(total) - hand.lastBet[street] != increment:
                raise FpdbHandPartial("Phenom raise increment differs from total")
            hand.addRaiseTo(street, player, total)
        elif verb == "raises":
            raise FpdbHandPartial("Phenom raise lacks a total")
        elif verb == "bets":
            hand.addBet(street, player, self._money(hand, amount))

    def _read_draw(self, hand, street, player, verb, amount, line, drawn, discarded):
        cards = _CARDS.findall(line)
        if "[" in line and not cards:
            raise FpdbHandPartial("Invalid Phenom draw cards")
        if verb == "discards":
            self._read_discard(hand, street, player, amount, cards, drawn, discarded)
            return
        # A draw line describes the replacement for the already recorded
        # discard. Record its visible cards without creating a second event.
        if player in drawn and player not in discarded:
            raise FpdbHandPartial("Duplicate Phenom replacement")
        if player not in drawn:
            if amount is None or not amount.isdigit() or not 1 <= int(amount) <= self._hand_size(hand):
                raise FpdbHandPartial("Phenom draw lacks a valid count")
            hand.addDiscard(street, player, amount)
            drawn.add(player)
            discarded[player] = (int(amount), [])
        count, prior_cards = discarded.pop(player)
        if (amount is not None and (not amount.isdigit() or int(amount) != count)) or (
            cards and len(cards[0].split()) != count
        ):
            raise FpdbHandPartial("Phenom replacement count differs from discard")
        if cards:
            self._record_replacement(hand, street, player, cards[0].split(), prior_cards)

    def _record_replacement(self, hand, street, player, replacement, prior_cards):
        previous = self._previous_cards(hand, street, player) if prior_cards else None
        try:
            exchange = reconstruct_exchange(
                DrawExchangeKey(str(hand.handid), hand.gametype["category"], player, street),
                count=len(replacement), hand_size=self._hand_size(hand),
                previous=tuple(previous) if previous is not None else None,
                discarded=tuple(prior_cards), replacements=tuple(replacement),
                source_actions=tuple(
                    i for i, action in enumerate(hand.actions[street], 1) if action[0] == player and action[1] == "discards"
                ),
            )
        except ValueError as exc:
            if str(exc) == "discard_not_in_previous":
                raise FpdbHandPartial("Phenom discarded cards were not in the previous hand") from exc
            raise FpdbHandPartial("Duplicate Phenom replacement cards") from exc
        if street in STREETS:
            key = (street, player)
            existing = hand.drawReplacementEvidence.get(key)
            if existing is not None and existing != exchange.replacements:
                raise FpdbHandPartial("Conflicting Phenom replacement cards")
            # Only the explicit draws line establishes replacement provenance.
            hand.drawReplacementEvidence[key] = exchange.replacements
        hand.addHoleCards(street, player, closed=list(exchange.kept), open=list(exchange.replacements), dealt=False)

    def _read_discard(self, hand, street, player, amount, cards, drawn, discarded):
        if player in drawn or amount is None or not amount.isdigit() or not 1 <= int(amount) <= self._hand_size(hand):
            raise FpdbHandPartial("Invalid Phenom discard")
        drawn.add(player)
        visible = cards[0].split() if cards else []
        if visible and (len(visible) != int(amount) or len(set(visible)) != len(visible)):
            raise FpdbHandPartial("Phenom discard count differs from cards")
        if visible:
            constraints = self._shown_constraints(hand, street, player)
            if any(len(set(visible) - known) > self._hand_size(hand) - minimum for known, minimum in constraints):
                raise FpdbHandPartial("Phenom discarded cards were not in the previous hand")
        discarded[player] = (int(amount), visible)
        hand.addDiscard(street, player, amount, cards[0] if cards else None)

    @staticmethod
    def _hold_size(hand):
        category = hand.gametype["category"]
        return 2 if category == "holdem" else 5 if category.startswith("5_") else 4

    @staticmethod
    def _hand_size(hand):
        return 4 if hand.gametype["category"] == "badugi" else 5

    @staticmethod
    def _previous_cards(hand, street, player):
        earlier = hand.holeStreets[: hand.holeStreets.index(street)]
        for prior in reversed(earlier):
            if player in hand.holecards[prior]:
                cards = hand.join_holecards(player, True, prior)
                return cards if "0x" not in cards else None
            if any(action[0] == player and action[1] == "discards" for action in hand.actions[prior]):
                return None
        return None

    def readCollectPot(self, hand):
        collected = list(re.finditer(r"^(.+?) collected \$?([\d.,]+) from pot\s*$", hand.handText, re.MULTILINE))
        if not collected:
            raise FpdbHandPartial("Phenom hand lacks a supported payout")
        for match in collected:
            hand.addCollectPot(match[1], self._money(hand, match[2]))
        rake = re.search(r"\| Rake \$?([\d.,]+)", hand.handText)
        if rake:
            hand.rakes["rake"] = Decimal(self._money(hand, rake[1]))
        hand.adjustCollected = False

    def readShownCards(self, hand):
        if hand.gametype["base"] == "stud":
            phenom_stud.read_shows(hand)
            return
        if hand.gametype["base"] == "hold":
            size = self._hold_size(hand)
            seen: set[str] = set()
            board = {card for cards in hand.board.values() for card in cards}
            private = hand.holecards.get("PREFLOP", {})
            for match in re.finditer(r"^(.+?): shows \[([^\]]+)\]", hand.handText, re.MULTILINE):
                player, cards = match[1], match[2].split()
                other_cards = {card for name, groups in private.items() if name != player
                               for group in groups for card in group}
                if not _CARDS.fullmatch(f"[{match[2]}]") or len(cards) != size or len(set(cards)) != size:
                    raise FpdbHandPartial("Invalid Phenom shown cards")
                if seen.intersection(cards) or board.intersection(cards) or other_cards.intersection(cards):
                    raise FpdbHandPartial("Invalid Phenom shown cards")
                if player == hand.hero and set(cards) != set(hand.holecards["PREFLOP"][player][1]):
                    raise FpdbHandPartial("Invalid Phenom shown cards")
                seen.update(cards)
                hand.addShownCards(cards, player)
            return
        for match in re.finditer(r"^(.+?): shows \[([^\]]+)\]", hand.handText, re.MULTILINE):
            player, cards = match[1], match[2].split()
            street = next((s for s in reversed(hand.actionStreets) if hand.actions.get(s)), "DEAL")
            constraints = self._shown_constraints(hand, street, player)
            if (
                not _CARDS.fullmatch(f"[{match[2]}]")
                or len(cards) != self._hand_size(hand)
                or len(set(cards)) != self._hand_size(hand)
                or any(len(known.intersection(cards)) < minimum for known, minimum in constraints)
            ):
                raise FpdbHandPartial("Phenom shown cards conflict with the recorded draw")
            existing = hand.holecards.get(street, {}).get(player)
            if existing and existing[0]:
                replacement, kept = existing
                # Preserve the replacement cards so draw exports retain the exchange.
                closed = [card for card in kept if card != "0x"]
                closed.extend(card for card in cards if card not in replacement and card not in closed)
                hand.addHoleCards(street, player, open=list(replacement), closed=closed, shown=True)
            else:
                hand.addShownCards(cards, player, shown=True)

    @staticmethod
    def _shown_constraints(hand, street, player):
        """Track minimum retained cards across draws with unknown identities."""
        streets = hand.holeStreets[: hand.holeStreets.index(street) + 1]
        constraints: list[tuple[set[str], int]] = []
        discarded = set()
        for prior in streets:
            for action in hand.actions.get(prior, []):
                if action[0] == player and action[1] == "discards":
                    discarded = set(action[3].split()) if len(action) > 3 else set()
                    count = int(action[2])
                    updated = []
                    for known, minimum in constraints:
                        lost = len(known & discarded) if discarded else count
                        if minimum > lost:
                            updated.append((known - discarded, minimum - lost))
                    constraints = updated
            existing = hand.holecards.get(prior, {}).get(player)
            if existing is not None:
                known = {card for group in existing for card in group if card != "0x"}
                if known:
                    constraints.append((known, len(known)))
        return constraints

    def readShowdownActions(self, hand):
        pass

    def readOther(self, hand):
        pass

    def readTourneyResults(self, hand):
        pass

    def readSummaryInfo(self, summaryInfoList):
        return True
