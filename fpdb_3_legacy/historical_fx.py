"""Offline dated currency projections. Native amounts are never modified."""

from __future__ import annotations

import argparse
import csv
import os
import tempfile
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from decimal import ROUND_HALF_EVEN, Decimal, InvalidOperation, localcontext
from fractions import Fraction
from pathlib import Path
from urllib.request import urlopen

from defusedxml.ElementTree import fromstring

CURRENCIES = frozenset({"EUR", "USD", "BTC"})
ECB_HISTORY = "https://www.ecb.europa.eu/stats/eurofxref/eurofxref-hist.xml"
RATE_FIELDS = ("date", "base", "quote", "rate", "source")


def _decimal_amount(value: Fraction) -> Decimal:
    with localcontext() as context:
        context.prec = 34
        return Decimal(value.numerator) / Decimal(value.denominator)


def _round_exact(value: Fraction, target: str) -> Decimal:
    places = 8 if target == "BTC" else 2
    return Decimal(round(value * 10**places)).scaleb(-places)


def _positive(value: str | Decimal) -> Decimal:
    try:
        number = Decimal(value)
    except InvalidOperation as exc:
        raise ValueError("Invalid decimal rate") from exc
    if not number.is_finite() or number <= 0:
        raise ValueError("Rate must be positive and finite")
    return number


@dataclass(frozen=True)
class Rate:
    day: date
    base: str
    quote: str
    rate: Decimal
    source: str

    def __post_init__(self):
        if self.base not in CURRENCIES or self.quote not in CURRENCIES or self.base == self.quote:
            raise ValueError("Unsupported currency pair")
        if not self.source.strip():
            raise ValueError("A rate source is required")
        object.__setattr__(self, "rate", _positive(self.rate))


@dataclass(frozen=True)
class UnitRule:
    """An explicitly evidenced native-unit multiplier over an inclusive date range."""

    site: str
    stored_unit: str
    first: date
    last: date
    currency: str
    multiplier: Decimal
    source: str

    def __post_init__(self):
        if not self.site or not self.stored_unit or self.first > self.last or self.currency not in CURRENCIES:
            raise ValueError("Invalid unit rule")
        if not self.source.strip():
            raise ValueError("A unit-rule source is required")
        object.__setattr__(self, "multiplier", _positive(self.multiplier))


@dataclass(frozen=True)
class NativeAmount:
    amount: Decimal
    unit: str
    timestamp: datetime
    site: str = ""

    @property
    def day(self) -> date:
        if self.timestamp.tzinfo is None:
            raise ValueError("An aware UTC timestamp is required")
        return self.timestamp.astimezone(UTC).date()


@dataclass(frozen=True)
class Projection:
    native: NativeAmount
    target: str
    day: date
    amount: Decimal | None
    sources: tuple[str, ...]
    reason: str = ""
    exact_amount: Fraction | None = field(default=None, repr=False, compare=False)

    def rounded(self) -> Decimal | None:
        """Round only for display, to cents or eight BTC decimal places."""
        if self.amount is None:
            return None
        if self.exact_amount is not None:
            return _round_exact(self.exact_amount, self.target)
        quantum = Decimal("0.00000001") if self.target == "BTC" else Decimal("0.01")
        return self.amount.quantize(quantum, rounding=ROUND_HALF_EVEN)


@dataclass
class ProjectedTotal:
    target: str
    amount: Decimal = Decimal(0)
    count: int = 0
    covered: int = 0
    unconverted: dict[tuple[str, str, date, str], Decimal] = field(default_factory=dict)
    sources: dict[date, set[str]] = field(default_factory=dict)
    exact_amount: Fraction | None = field(default=None, repr=False)

    def rounded(self) -> Decimal | None:
        if not self.covered:
            return None
        if self.exact_amount is not None:
            return _round_exact(self.exact_amount, self.target)
        quantum = Decimal("0.00000001") if self.target == "BTC" else Decimal("0.01")
        return self.amount.quantize(quantum, rounding=ROUND_HALF_EVEN)


class RateBook:
    def __init__(self, rates: Iterable[Rate] = (), rules: Iterable[UnitRule] = ()):
        self.rates: dict[tuple[date, str, str], Rate] = {}
        self.rules = tuple(rules)
        for rate in rates:
            key = (rate.day, rate.base, rate.quote)
            if (rate.day, rate.quote, rate.base) in self.rates:
                raise ValueError("Both directions supplied for the same date and pair")
            if key in self.rates and self.rates[key] != rate:
                raise ValueError("Conflicting rates for the same date and pair")
            self.rates[key] = rate
        for index, rule in enumerate(self.rules):
            for other in self.rules[:index]:
                if (rule.site, rule.stored_unit) == (other.site, other.stored_unit) and (
                    rule.first <= other.last and other.first <= rule.last
                ):
                    raise ValueError("Overlapping unit rules")

    def _pair(self, day, base, quote):
        if base == quote:
            return Fraction(1), Fraction(1), ()
        if rate := self.rates.get((day, base, quote)):
            return Fraction(rate.rate), Fraction(1), (rate.source,)
        if rate := self.rates.get((day, quote, base)):
            return Fraction(1), Fraction(rate.rate), (rate.source,)
        return None

    def project(self, native: NativeAmount, target: str) -> Projection:
        if not isinstance(native, NativeAmount):
            raise TypeError("Only native amounts may be projected")
        day = native.day
        if target not in CURRENCIES or not native.amount.is_finite():
            raise ValueError("Invalid target or native amount")
        base, amount = native.unit, Fraction(native.amount)
        sources: tuple[str, ...] = ()
        # SwC's stored mBTC or USD label alone is not proof of a denomination.
        if native.site == "SealsWithClubs" or base not in CURRENCIES:
            rule = next(
                (r for r in self.rules if r.site == native.site and r.stored_unit == base and r.first <= day <= r.last),
                None,
            )
            if rule is None:
                return Projection(native, target, day, None, (), "unverified_unit")
            base, amount, sources = rule.currency, amount * Fraction(rule.multiplier), (rule.source,)
        with localcontext() as context:
            context.prec = 34
            pair = self._pair(day, base, target)
            if pair is None:
                for bridge in ("EUR", "USD", "BTC"):
                    if bridge in (base, target):
                        continue
                    first, second = self._pair(day, base, bridge), self._pair(day, bridge, target)
                    if first and second:
                        pair = first[0] * second[0], first[1] * second[1], first[2] + second[2]
                        break
            if pair is None:
                return Projection(native, target, day, None, sources, "missing_rate")
            # Divide only after applying the amount so exact half-cent values
            # are not displaced by a rounded reciprocal.
            exact = amount * pair[0] / pair[1]
            return Projection(native, target, day, _decimal_amount(exact), sources + pair[2], exact_amount=exact)


def project_totals(book: RateBook, amounts: Iterable[NativeAmount], target: str) -> ProjectedTotal:
    """Keep unpriced amounts visible and round only after summing."""
    if target not in CURRENCIES:
        raise ValueError("Unsupported target currency")
    total = ProjectedTotal(target)
    exact_total = Fraction(0)
    with localcontext() as context:
        context.prec = 34
        for native in amounts:
            result = book.project(native, target)
            total.count += 1
            if result.amount is None:
                key = (native.site, native.unit, result.day, result.reason)
                total.unconverted[key] = total.unconverted.get(key, Decimal(0)) + native.amount
            else:
                total.covered += 1
                if result.exact_amount is None:
                    raise ValueError("A converted amount must have an exact value")
                exact_total += result.exact_amount
                total.sources.setdefault(result.day, set()).update(result.sources)
    total.exact_amount = exact_total
    total.amount = _decimal_amount(exact_total)
    return total


def _csv_rows(stream, fields):
    reader = csv.DictReader(stream)
    if tuple(reader.fieldnames or ()) != fields:
        raise ValueError("Invalid CSV header")
    for row in reader:
        if None in row or any(value is None or value == "" for value in row.values()):
            raise ValueError("Incomplete or extra CSV fields")
        yield row


def read_rates(path: Path) -> list[Rate]:
    with path.open(encoding="utf-8", newline="") as stream:
        return [
            Rate(date.fromisoformat(row["date"]), row["base"], row["quote"], Decimal(row["rate"]), row["source"])
            for row in _csv_rows(stream, RATE_FIELDS)
        ]


def read_rules(path: Path) -> list[UnitRule]:
    fields = ("site", "stored_unit", "first", "last", "currency", "multiplier", "source")
    with path.open(encoding="utf-8", newline="") as stream:
        return [
            UnitRule(
                r["site"],
                r["stored_unit"],
                date.fromisoformat(r["first"]),
                date.fromisoformat(r["last"]),
                r["currency"],
                Decimal(r["multiplier"]),
                r["source"],
            )
            for r in _csv_rows(stream, fields)
        ]


def write_cache(path: Path, rates: Iterable[Rate]) -> None:
    book = RateBook(rates)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", newline="", dir=path.parent, delete=False) as out:
            temporary = Path(out.name)
            writer = csv.writer(out)
            writer.writerow(RATE_FIELDS)
            for key in sorted(book.rates):
                rate = book.rates[key]
                writer.writerow((rate.day.isoformat(), rate.base, rate.quote, str(rate.rate), rate.source))
            out.flush()
            os.fsync(out.fileno())
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def parse_ecb_history(data: bytes) -> list[Rate]:
    root = fromstring(data)
    result = []
    for day in root.iter():
        if "time" not in day.attrib:
            continue
        for item in day:
            if item.get("currency") == "USD":
                result.append(
                    Rate(
                        date.fromisoformat(day.attrib["time"]),
                        "EUR",
                        "USD",
                        Decimal(item.attrib["rate"]),
                        "ECB reference rate",
                    )
                )
    if not result:
        raise ValueError("No EUR/USD reference rates found")
    return result


def fetch_ecb_history(*, consent: bool = False) -> list[Rate]:
    """Fetch the public ECB file only after explicit consent, with no user data."""
    if not consent:
        raise PermissionError("Explicit network consent is required")
    with urlopen(ECB_HISTORY, timeout=30) as response:  # noqa: S310  # nosec B310 - fixed HTTPS source
        data = response.read(16 * 1024 * 1024 + 1)
    if len(data) > 16 * 1024 * 1024:
        raise ValueError("ECB response exceeds the size limit")
    return parse_ecb_history(data)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path, required=True)
    commands = parser.add_subparsers(dest="command", required=True)
    local = commands.add_parser("import-rates")
    local.add_argument("file", type=Path)
    network = commands.add_parser("fetch-ecb")
    network.add_argument("--allow-network", action="store_true")
    args = parser.parse_args(argv)
    existing = read_rates(args.cache) if args.cache.exists() else []
    added = read_rates(args.file) if args.command == "import-rates" else fetch_ecb_history(consent=args.allow_network)
    write_cache(args.cache, [*existing, *added])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
