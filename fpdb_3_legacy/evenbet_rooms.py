"""EvenBet skins and the text variations shared by their exports."""

import re
from decimal import Decimal

# Local FPDB IDs, with separate room ownership for hand and tournament numbers.
EVENBET_ROOMS = {
    "1WinPoker": 161,
    "BetPlay": 162,
    "PokerPlanets": 163,
    "StockPoker": 164,
    "Weplay": 165,
}
_ROOMS = {room.casefold(): room for room in EVENBET_ROOMS}
_HEADER = re.compile(
    r"^(?P<room>1WinPoker|BetPlay|PokerPlanets|StockPoker|Weplay|Poker) Hand #(?P<number>\d+):[ \t]+",
    re.IGNORECASE,
)
_SUFFIX = re.compile(r"(?<=[ (/])(?P<amount>\d[\d.,]*) (?P<symbol>[$€])(?=[\s)/]|$)")
_RAKE_NOTE = re.compile(r"[ \t]*\{Rake:[^}\n]*\}")
_BARE_STREET = re.compile(r"(?m)^[ \t]*(HOLE CARDS|FLOP|TURN|RIVER|SHOW DOWN|SUMMARY)(?=\s*$|\s+\[)")


def canonical_evenbet_room(room):
    return _ROOMS.get(room.casefold())


def normalize_evenbet(text, declared_room=None):
    """Normalize only a named or explicitly declared EvenBet export.

    The generic Poker header never establishes a room by itself.
    """
    match = _HEADER.match(text)
    if not match:
        return text, None
    header_room = canonical_evenbet_room(match["room"])
    room = header_room or canonical_evenbet_room(declared_room or "")
    if room is None:
        return text, None
    if header_room and declared_room and canonical_evenbet_room(declared_room) != header_room:
        return text, None
    text = f"{room} Hand #{match['number']}: " + text[match.end():]
    text = _SUFFIX.sub(lambda m: m["symbol"] + m["amount"], text)
    text = _RAKE_NOTE.sub("", text)
    text = _BARE_STREET.sub(lambda m: "*** " + m[1] + " ***", text)
    head, sep, body = text.partition("\n")
    head = re.sub(r"[ \t]+", " ", head)
    cash_dollar_stakes = re.search(r"\(\$[\d,.]+/\$?[\d,.]+\)(?= - )", head)
    if room == "BetPlay" and cash_dollar_stakes and not re.search(r"\bTournament\s+#", head, re.IGNORECASE):
        head = re.sub(r"(\([^()]*\))(?= - )", lambda m: m[1][:-1] + " COP)", head, count=1)
    text = head + sep + body
    text = _normalize_blind_walk(text)
    if room in ("Weplay", "StockPoker"):
        text = _normalize_gross_award(text)
    return text, room


def _normalize_blind_walk(text):
    """Return only the unmatched blind when the complete walk is explicit."""
    play, marker, summary = text.partition("*** SUMMARY ***")
    if not marker or re.search(r"(?m)^(?:Uncalled bet|\*\*\* (?:FLOP|TURN|RIVER|SHOW DOWN))|: (?:bets|calls|raises) ", play):
        return text
    blinds = list(re.finditer(
        r"(?m)^(?P<name>.+?): posts (?P<kind>small|big) blind (?P<sign>[$€])(?P<amount>[\d,.]+)$", play
    ))
    awards = list(re.finditer(r"(?m)^(?P<name>.+?) collected (?P<sign>[$€])(?P<amount>[\d,.]+) from ", play))
    total = re.search(r"Total pot (?P<sign>[$€])(?P<amount>[\d,.]+) \| Rake (?P=sign)(?P<rake>[\d,.]+)", summary)
    if len(blinds) != 2 or len(awards) != 1 or not total or Decimal(total["rake"].replace(",", "")):
        return text
    by_kind = {blind["kind"]: blind for blind in blinds}
    if set(by_kind) != {"small", "big"}:
        return text
    small, big = (Decimal(by_kind[k]["amount"].replace(",", "")) for k in ("small", "big"))
    award = awards[0]
    sign = by_kind["big"]["sign"]
    if not 0 < small < big or award["name"] != by_kind["big"]["name"] or any(
        match["sign"] != sign for match in (*blinds, award, total)
    ):
        return text
    collected = Decimal(award["amount"].replace(",", ""))
    declared = Decimal(total["amount"].replace(",", ""))
    if collected not in (small + big, small * 2) or declared not in (small + big, small * 2):
        return text
    net = str(small * 2)
    play = play[:award.start("amount")] + net + play[award.end("amount"):]
    play = play[:award.start()] + f"Uncalled bet ({sign}{big - small}) returned to {award['name']}\n" + play[award.start():]
    summary = summary[:total.start("amount")] + net + summary[total.end("amount"):]
    seat = re.compile(r"(?m)^(Seat \d+: " + re.escape(award["name"]) + r"\b[^\n]*?(?:collected|won) \(" + re.escape(sign) + r")(?P<amount>[\d,.]+)(?=\))")
    summary = seat.sub(lambda m: m[1] + net if Decimal(m["amount"].replace(",", "")) == collected else m[0], summary)
    return play + marker + summary


def _normalize_gross_award(text):
    """Deduct an explicitly recorded rake from a single gross award."""
    play, marker, summary = text.partition("*** SUMMARY ***")
    if not marker:
        return text
    total = re.search(r"Total pot \$(?P<pot>[\d,.]+) \| Rake \$(?P<rake>[\d,.]+)", summary)
    awards = list(re.finditer(r"(?m)^(?P<name>.+?) collected \$(?P<amount>[\d,.]+) from ", play))
    if not total or not awards:
        return text
    def amount(value):
        return Decimal(value.replace(",", ""))

    gross = sum((amount(award["amount"]) for award in awards), Decimal(0))
    pot, rake = amount(total["pot"]), amount(total["rake"])
    if not rake or gross < rake or gross not in (pot, pot + rake):
        return text
    if len(awards) != 1:
        from fpdb_3_legacy.HandHistoryConverter import FpdbHandPartial

        raise FpdbHandPartial("Gross EvenBet split awards need an explicit rake allocation")
    net = str(gross - rake)
    award = awards[0]
    play = play[:award.start("amount")] + net + play[award.end("amount"):]
    seat = re.compile(r"(?m)^(Seat \d+: " + re.escape(award["name"]) + r"\b[^\n]*?)(?:collected|won) \(\$(?P<amount>[\d,.]+)\)")
    summary = seat.sub(lambda m: m[1] + "collected ($" + net + ")" if amount(m["amount"]) == gross else m[0], summary)
    if gross == pot + rake:
        summary = summary[:total.start("pot")] + str(gross) + summary[total.end("pot"):]
    return play + marker + summary
