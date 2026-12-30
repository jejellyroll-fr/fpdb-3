"""Measure the offline projection of synthetic daily report amounts."""

import argparse
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from time import perf_counter

from fpdb_3_legacy.historical_fx import NativeAmount, Rate, RateBook, project_totals


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rows", type=int, default=100_000)
    args = parser.parse_args()
    if args.rows < 1:
        parser.error("--rows must be positive")
    days = [date(2026, 1, 1) + timedelta(days=n) for n in range(365)]
    stamps = [datetime.combine(day, time(), tzinfo=UTC) for day in days]
    book = RateBook(Rate(day, "EUR", "USD", Decimal("1.25"), "synthetic") for day in days)

    def amounts():
        for index in range(args.rows):
            stamp = stamps[index % len(stamps)]
            if index % 20 == 0:
                yield NativeAmount(Decimal("1.23"), "mBTC", stamp, "SealsWithClubs")
            else:
                yield NativeAmount(Decimal("1.23"), "USD", stamp)

    start = perf_counter()
    result = project_totals(book, amounts(), "EUR")
    elapsed = perf_counter() - start
    print(f"rows={result.count} covered={result.covered} elapsed_seconds={elapsed:.3f}")


if __name__ == "__main__":
    main()
