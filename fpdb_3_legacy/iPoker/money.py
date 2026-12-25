"""Strict iPoker registration amounts, expressed in major units until storage."""

import re
from dataclasses import dataclass
from decimal import Decimal

_CURRENCIES = {
    "$": "USD",
    "€": "EUR",
    "£": "GBP",
    "¥": "JPY",
    "PTS": "FPP",
    "POINTS": "FPP",
    "FPP": "FPP",
    "FUN": "play",
    "PLAY": "play",
    "RSD": "RSD",
    "KR": "kr",
}
_CODES = {"USD", "EUR", "GBP", "JPY", "CAD", "AUD", "CHF", "RUB", "SEK", "NOK", "DKK", "BRL", "INR", "RSD"}
_TOKEN = re.compile(
    r"^(?:(?P<prefix>[$€£¥]|[a-zA-Z]+)\s*)?(?P<number>[0-9][0-9., '\u00a0]*?)(?:\s*(?P<suffix>[$€£¥]|[a-zA-Z]+))?$"
)


def _parts(value: str) -> tuple[str, str | None]:
    match = _TOKEN.fullmatch(value.strip())
    if not match:
        raise ValueError(f"Invalid iPoker amount: {value!r}")
    units = []
    for token in (match["prefix"], match["suffix"]):
        if token:
            unit = _CURRENCIES.get(token.upper(), token.upper())
            if unit not in _CODES and unit not in {"FPP", "play", "kr"}:
                raise ValueError(f"Unknown iPoker unit: {token!r}")
            units.append(unit)
    if len(set(units)) > 1:
        raise ValueError(f"Conflicting iPoker units: {value!r}")
    return match["number"].strip(), units[0] if units else None


def parse_amount(value: str) -> Decimal:
    """Read one amount. Reject malformed grouping instead of discarding digits."""
    number, _ = _parts(value)
    number = number.replace("\u00a0", " ").replace("'", " ")
    if " " in number:
        if not re.fullmatch(r"[1-9]\d{0,2}(?: \d{3})+(?:[.,]\d{1,2})?", number):
            raise ValueError(f"Invalid iPoker grouping: {value!r}")
        number = number.replace(" ", "")
    if "," in number and "." in number:
        decimal_sep = "," if number.rfind(",") > number.rfind(".") else "."
        grouping = "." if decimal_sep == "," else ","
        integer, fraction = number.rsplit(decimal_sep, 1)
        if (
            integer.startswith("0")
            or not re.fullmatch(r"\d{1,3}(?:" + re.escape(grouping) + r"\d{3})+", integer)
            or not re.fullmatch(r"\d{1,2}", fraction)
        ):
            raise ValueError(f"Invalid iPoker grouping: {value!r}")
        number = integer.replace(grouping, "") + "." + fraction
    elif "," in number or "." in number:
        sep = "," if "," in number else "."
        pieces = number.split(sep)
        if len(pieces) > 1 and all(len(p) == 3 for p in pieces[1:]) and 1 <= len(pieces[0]) <= 3 and not pieces[0].startswith("0"):
            number = "".join(pieces)
        elif len(pieces) == 2 and 1 <= len(pieces[1]) <= 2 and all(p.isdigit() for p in pieces):
            number = ".".join(pieces)
        else:
            raise ValueError(f"Invalid iPoker grouping: {value!r}")
    return Decimal(number)


def amount_currency(value: str | None, fallback: str | None = None) -> str | None:
    """Return the unit of a single amount or consistently labelled components."""
    if not value:
        return fallback
    units = {_parts(part)[1] for part in value.split("+")}
    units.discard(None)
    if len(units) > 1:
        raise ValueError(f"Mixed iPoker units: {value!r}")
    unit = next(iter(units), None)
    if (
        fallback
        and fallback.lower() in {"fun", "play"}
        and (unit is None or re.fullmatch(r"\s*\$\s*[\d., '\u00a0]+(?:\s*\+\s*\$\s*[\d., '\u00a0]+)*\s*", value))
    ):
        return "play"
    if unit == "kr":
        return fallback if fallback in {"SEK", "NOK", "DKK"} else "SEK"
    # A dollar sign is also used for CAD and AUD when the XML names the currency.
    if unit == "USD" and "$" in value and fallback in {"CAD", "AUD"}:
        return fallback
    return unit or fallback


@dataclass(frozen=True)
class Entry:
    buyin: Decimal | None
    fee: Decimal | None
    currency: str | None


def _total_matches_entry(totalbuyin: str, entry: Decimal, unit: str | None) -> bool:
    try:
        total_unit = amount_currency(totalbuyin, unit)
        total = sum((parse_amount(part) for part in totalbuyin.split("+")), Decimal(0))
        return total_unit == unit and total == entry
    except ValueError:
        return False


def parse_entry(buyin: str | None, birake: str | None, totalbuyin: str | None, currency: str | None) -> Entry:  # noqa: C901, PLR0912
    """Parse the initial entry. Total buy-in may include rebuys and is not an entry.

    Two terms mean prize contribution plus fee. Three-term Twister entries
    contain prize contribution, fee and lottery contribution, in that order.
    The two contributions belong to the buy-in. A separate birake describes
    the same fee and must agree when both forms are present.
    """
    fallback = currency.strip().upper() if currency and currency.strip() else None
    if fallback in {"FUN", "PLAY"}:
        fallback = "play"
    elif fallback == "KR":
        fallback = "SEK"
    try:
        if not buyin or not buyin.strip() or buyin.strip().lower() in {"n/a", "unknown", "?"}:
            unit = amount_currency(birake, fallback)
            return Entry(None, parse_amount(birake) if birake and birake.strip() else None, unit)
        if buyin.strip().lower() in {"free", "freeroll"}:
            return Entry(Decimal(0), Decimal(0), "FREE")
        if buyin.strip().lower() == "einladung" and totalbuyin and parse_amount(totalbuyin) == 0:
            return Entry(Decimal(0), Decimal(0), "FREE")
        unit = amount_currency(buyin, fallback)
        if fallback and unit not in {fallback, "FPP"}:
            raise ValueError("Conflicting iPoker entry currency")
        parts = [parse_amount(part) for part in buyin.split("+")]
        if len(parts) not in {1, 2, 3}:
            raise ValueError("Unsupported iPoker entry components")
        entry = parts[0] + (parts[2] if len(parts) == 3 else Decimal(0))
        fee = parts[1] if len(parts) >= 2 else Decimal(0)
        if birake and birake.strip():
            separate_unit = amount_currency(birake, unit)
            if separate_unit != unit:
                raise ValueError("Conflicting iPoker fee unit")
            separate_fee = parse_amount(birake)
            if len(parts) >= 2 and separate_fee != fee:
                raise ValueError("Conflicting iPoker fee sources")
            fee = separate_fee
        elif (
            len(parts) == 1 and totalbuyin and totalbuyin.strip() and not _total_matches_entry(totalbuyin, entry, unit)
        ):
            # A different total can include a fee, rebuy or add-on. Without
            # an explicit fee source its allocation is unknown.
            return Entry(entry, None, unit)
        if entry == fee == 0:
            unit = "FREE"
        return Entry(entry, fee, unit)
    except ValueError:
        # A partial sum would silently understate the entry.
        return Entry(None, None, fallback)
