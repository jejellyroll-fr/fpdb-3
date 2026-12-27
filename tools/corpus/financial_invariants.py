"""Read-only financial checks for completed cash hands in the corpus.

Checks use exact Decimal amounts. Unsupported cases remain visible and never
change import behavior. Source checks currently cover standard PokerStars
river actions and collection lines.
"""

from __future__ import annotations

import re
from collections import defaultdict
from decimal import Decimal
from typing import Any

ZERO = Decimal(0)
CENT = Decimal("0.01")
CASH_CURRENCIES = {"USD", "EUR", "GBP", "CAD", "AUD"}
MONEY_ACTIONS = {
    "calls",
    "bets",
    "ante",
    "bringin",
    "small blind",
    "big blind",
    "both",
    "secondsb",
    "button blind",
    "straddle",
}


def _money(value: Any) -> Decimal | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        amount = Decimal(str(value))
    except (ValueError, ArithmeticError):
        return None
    try:
        return amount if amount.is_finite() and amount == amount.quantize(CENT) else None
    except ArithmeticError:
        return None


def _financial_inputs(hand: Any) -> dict[str, Any] | tuple[Any, ...]:
    game = getattr(hand, "gametype", {}) or {}
    pot = getattr(hand, "pot", None)
    if game.get("type") != "ring":
        return {"status": "not_applicable", "reason": "tournament_or_unknown_type"}
    if game.get("currency") not in CASH_CURRENCIES:
        return {"status": "unknown", "reason": "unsupported_currency"}
    if (
        getattr(hand, "isCashOut", False)
        or getattr(hand, "cashOutAmounts", None)
        or getattr(hand, "cashOutFees", None)
        or getattr(pot, "stp", 0)
        or getattr(hand, "rakes", None)
    ):
        return {"status": "not_applicable", "reason": "external_money_or_additional_deductions"}
    players = sorted(getattr(hand, "players", ()) or (), key=lambda p: p[0])
    seats = {p[1]: i + 1 for i, p in enumerate(players)}
    if not seats or len(seats) != len(players) or pot is None:
        return {"status": "unknown", "reason": "missing_players_or_pot"}
    actions = getattr(hand, "actions", None)
    returned = getattr(pot, "returned", None)
    collected = getattr(hand, "collectees", None)
    total, rake = _money(getattr(hand, "totalpot", None)), _money(getattr(hand, "rake", None))
    if actions is None or returned is None or collected is None or total is None or rake is None:
        return {"status": "unknown", "reason": "missing_money_evidence"}
    return game, pot, seats, actions, returned, collected, total, rake


def financial_checks(  # noqa: C901, PLR0912, PLR0915 - ordered reconciliation of one hand
    hand: Any, source: str = "", profits: dict[str, int] | None = None
) -> dict[str, Any]:
    """Return sanitized checks with seat-based identities and no source text."""
    inputs = _financial_inputs(hand)
    if isinstance(inputs, dict):
        return inputs
    game, pot, seats, actions, returned, collected, total, rake = inputs
    gross: dict[str, Decimal] = defaultdict(Decimal)
    issues: list[dict[str, Any]] = []

    def mismatch(
        reason: str, expected: Any, observed: Any, name: str | None = None, street: str = "", action: str = ""
    ) -> None:
        issues.append(
            {
                "reason": reason,
                "seat": seats.get(name, 0),
                "street": street,
                "action": action,
                "expected": str(expected),
                "observed": str(observed),
            }
        )

    for street, events in actions.items():
        for event in events:
            if len(event) < 2:
                return {"status": "unknown", "reason": "malformed_action"}
            name, kind = event[:2]
            if name not in seats:
                mismatch("unknown_actor", "seated", "unseated", street=street, action=kind)
                continue
            if kind not in MONEY_ACTIONS | {"raises", "completes"}:
                continue
            amount = _money(event[2] if len(event) > 2 else None)
            call = _money(event[4]) if kind in {"raises", "completes"} and len(event) > 4 else ZERO
            if amount is None or call is None or amount < 0 or call < 0:
                return {"status": "unknown", "reason": "invalid_action_amount"}
            gross[name] += amount + call
    net = {}
    for name in seats:
        back = _money(returned.get(name, ZERO))
        award = _money(collected.get(name, ZERO))
        if back is None or award is None or back < 0 or award < 0:
            return {"status": "unknown", "reason": "invalid_return_or_award"}
        net[name] = award - (gross[name] - back)
        if back > gross[name]:
            mismatch("return_exceeds_commitment", gross[name], back, name)
        if award and name in (getattr(hand, "folded", None) or ()):
            mismatch("folded_winner", 0, award, name)
        committed = getattr(pot, "committed", None)
        common = getattr(pot, "common", None)
        if committed is not None and common is not None:
            committed_amount = _money(committed.get(name, ZERO))
            common_amount = _money(common.get(name, ZERO))
            if committed_amount is None or common_amount is None:
                return {"status": "unknown", "reason": "invalid_pot_components"}
            stored = committed_amount + common_amount
            if stored != gross[name] - back:
                mismatch("actor_commitment", gross[name] - back, stored, name)
    for name in set(returned) | set(collected):
        if name not in seats:
            mismatch("unknown_money_actor", "seated", "unseated")
    paid = sum(gross.values(), ZERO) - sum((_money(v) or ZERO for v in returned.values()), ZERO)
    awards = sum((_money(v) or ZERO for v in collected.values()), ZERO)
    if paid != total:
        mismatch("commitments_minus_returns", total, paid)
    if awards + rake != total:
        mismatch("awards_plus_rake", total, awards + rake)
    if total > 0 and awards == 0:
        mismatch("missing_beneficiary", "positive award", 0)
    if rake < 0 or rake > total:
        mismatch("invalid_rake", f"0..{total}", rake)
    if sum(net.values(), ZERO) != -rake:
        mismatch("profit_conservation", -rake, sum(net.values(), ZERO))
    if profits is not None:
        for name, value in net.items():
            observed = profits.get(name)
            if observed != int(value * 100):
                mismatch("actor_profit", int(value * 100), observed, name)
    source_coverage = "unsupported_source"
    if source.startswith(("PokerStars Hand #", "PokerStars Game #")) and not game.get("split"):
        _stars_source_checks(hand, source, seats, mismatch)
        source_coverage = "pokerstars_standard_lines"
    return {
        "status": "fail" if issues else "pass",
        "issues": issues,
        "source_coverage": source_coverage,
        "profits_by_seat": {str(seats[name]): str(value) for name, value in net.items()},
    }


def _stars_source_checks(hand: Any, source: str, seats: dict[str, int], mismatch: Any) -> None:  # noqa: C901
    """Compare ordered river decisions and individual awards to source lines."""
    river = re.search(r"(?ms)^\*\*\* RIVER \*\*\*[^\n]*\n(.*?)(?=^\*\*\* |\Z)", source)
    if river:
        expected = []
        for line in river[1].splitlines():
            match = re.match(r"^(.+?): (bets|calls|folds|checks|raises)\b(?: [$€£]([\d.]+))?", line)
            if match:
                name, kind, amount = match.groups()
                expected.append((seats.get(name, 0), kind, _money(amount) if kind in {"bets", "calls"} else None))
        observed = []
        for event in (getattr(hand, "actions", {}) or {}).get("RIVER", ()):
            if len(event) < 2 or event[1] not in {"bets", "calls", "folds", "checks", "raises"}:
                continue
            name, kind = event[:2]
            observed.append(
                (seats.get(name, 0), kind, _money(event[2]) if kind in {"bets", "calls"} and len(event) > 2 else None)
            )
        if expected != observed:
            # Values contain only seat ordinals, action types and amounts.
            mismatch("river_source_order", expected, observed, street="RIVER", action="sequence")
    expected_awards = _stars_awards(source, seats, mismatch)
    total = _money(getattr(hand, "totalpot", None))
    if not expected_awards and total is not None and total != ZERO:
        mismatch("missing_source_award", "source collection", "unavailable")
    if expected_awards:
        observed_awards = {seats.get(name, 0): value for name, value in (getattr(hand, "collectees", {}) or {}).items()}
        for name, seat in seats.items():
            if expected_awards.get(seat, ZERO) != observed_awards.get(seat, ZERO):
                mismatch("source_award", expected_awards.get(seat, ZERO), observed_awards.get(seat, ZERO), name)


def _stars_awards(source: str, seats: dict[str, int], mismatch: Any) -> dict[int, Decimal]:
    """Read one award representation, avoiding duplicate summary entries."""
    expected_awards: dict[int, Decimal] = defaultdict(Decimal)
    for match in re.finditer(r"(?m)^(.+?) collected ([^\r\n]+)", source):
        if match[1].startswith("Seat "):
            continue  # Summary repeats the award.
        amount = re.match(r"[$€£]([\d.]+) from (?:main |side )?pot", match[2])
        value = _money(amount[1]) if amount else None
        if value is None:
            mismatch("invalid_source_award", "valid currency amount", "unrecognized")
            continue
        expected_awards[seats.get(match[1], 0)] += value
    if not expected_awards:
        # Some exports only list collections in the seat summary.
        for match in re.finditer(r"(?m)^Seat \d+: (.+?) collected \(([$€£][\d.]+)\)", source):
            name = next((name for name in seats if match[1] == name or match[1].startswith(name + " (")), None)
            value = _money(match[2][1:])
            if name is None or value is None:
                mismatch("invalid_source_award", "known seat and valid amount", "unrecognized")
            else:
                expected_awards[seats[name]] += value
    return expected_awards
