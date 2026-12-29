"""Recognise structured English PokerStars split-showdown descriptions."""

import re

_CARDS = r"\[(?:[2-9TJQKA][cdhs] ?)+\]"
_AMOUNT = r"[$€£]?[\d,]+(?:\.\d+)?"
_WORDS = frozenset(
    "hi lo a an and with of high low card cards pair pairs two three four five six seven eight nine "
    "ten jack queen king ace aces kings queens jacks tens nines eights sevens sixes fives fours threes twos "
    "kind full house straight flush royal wheel nothing qualifying kicker kickers to from deuces".split()
) | frozenset("akqjt" + "23456789")
_DESCRIPTION = re.compile(r"(?:HI: [^;]+(?:; LO: [^;]+)?|LO: [^;]+)", re.IGNORECASE)
_SHOW = re.compile(rf"shows {_CARDS}(?: \((?P<description>.+)\))?")
_SUMMARY = re.compile(
    rf"(?: \((?:button|small blind|big blind)\))? showed {_CARDS} and "
    rf"(?:(?:won \((?P<amount>{_AMOUNT})\))|lost) with (?P<description>.+)"
)


def _safe_description(text: str) -> bool:
    return bool(_DESCRIPTION.fullmatch(text)) and all(
        word.casefold() in _WORDS for word in re.findall(r"[A-Za-z]+", text)
    ) and not re.search(r"[^A-Za-z2-9 ,:;+-]|[0-9]{2}", text)


def safe_split_show_action(text: str) -> bool:
    """Accept only cards and known poker description words."""
    match = _SHOW.fullmatch(text)
    return bool(match and (match["description"] is None or _safe_description(match["description"])))


def split_summary_amount(tail: str) -> tuple[bool, str | None]:
    """Return a validated showdown tail and its explicitly reported award."""
    match = _SUMMARY.fullmatch(tail)
    if not match or not _safe_description(match["description"]):
        return False, None
    return True, match["amount"]
