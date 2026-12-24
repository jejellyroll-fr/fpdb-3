"""iPoker awards, cash-out insurance and explicitly reported bounty amounts."""

from __future__ import annotations

import re
from decimal import Decimal
from html import unescape

from fpdb_3_legacy.HandHistoryConverter import FpdbParseError


def _amount(value, field, seat, parse_money):
    amount = Decimal(parse_money(value, field, seat))
    if not amount.is_finite() or amount < 0:
        raise FpdbParseError(f"iPoker invalid {field} at seat {seat}")
    return amount


def _apply_award(hand, attrs, parse_money):
    name = attrs["name"]
    seat = int(attrs["seat"])
    cashout = attrs.get("cashout")
    if cashout not in (None, "0", "1"):
        raise FpdbParseError(f"iPoker invalid cashout at seat {seat}")
    if cashout == "1":
        hand.cashedOut = True
    if "cashout_fee" in attrs:
        fee = _amount(attrs["cashout_fee"], "cashout_fee", seat, parse_money)
        if cashout != "1" and fee:
            raise FpdbParseError(f"iPoker cashout fee without cashout at seat {seat}")
        if cashout == "1":
            hand.cashOutFees[name] = fee
    if "win" in attrs:
        win = _amount(attrs["win"], "win", seat, parse_money)
        if cashout == "1":
            hand.addCashOutPot(name, str(win))
        else:
            hand.addCollectPot(player=name, pot=str(win))


def _read_knockout(name, child, seat, names, parse_money):
    kicked = child.get("kicked", "")
    if not kicked or kicked not in names or kicked == unescape(name):
        raise FpdbParseError(f"iPoker invalid knockout recipient or victim at seat {seat}")
    paid = _amount(child["tobalance"], "tobalance", seat, parse_money) if "tobalance" in child else None
    added = _amount(child["tobounty"], "tobounty", seat, parse_money) if "tobounty" in child else None
    if paid is not None and paid * 100 != (paid * 100).to_integral_value():
        raise FpdbParseError(f"iPoker knockout amount exceeds cents at seat {seat}")
    return name, kicked, paid, added


def _apply_knockouts(hand, knockouts):
    if not knockouts:
        return
    # Keep the explicit reinvestment as an increment. An absolute end
    # bounty cannot be derived without the player's previous bounty.
    hand.ipokerKnockouts = knockouts
    recipients = {}
    for name, kicked, _paid, _added in knockouts:
        recipients.setdefault(kicked, set()).add(name)
    seen = set()
    for name, kicked, paid, added in knockouts:
        if (name, kicked) in seen:
            raise FpdbParseError("iPoker duplicate knockout")
        seen.add((name, kicked))
        # A shared knockout has no unambiguous integer count per recipient.
        if len(recipients[kicked]) == 1:
            hand.koCounts[name] = hand.koCounts.get(name, 0) + 1
        if paid is not None:
            hand.koWinnings[name] = hand.koWinnings.get(name, 0) + int(paid * 100)
        if added:
            hand.isProgressive = True


def apply_player_awards(hand, entries, parse_money) -> None:
    """Apply aggregate wins once, keeping insurance and bounty money separate.

    boardNwin describes the allocation of win and is never an additional
    award. The source win on a cash-out seat is the reported insurance payment.
    A fee is stored only when supplied, without guessing whether it was already
    deducted from that payment.
    """
    entries = list(entries)
    reported_rake = []
    knockouts = []
    names = {unescape(attrs["name"]) for attrs, _ in entries}
    for attrs, children in entries:
        name = attrs["name"]
        seat = int(attrs["seat"])
        _apply_award(hand, attrs, parse_money)
        if "rakeamount" in attrs:
            reported_rake.append(_amount(attrs["rakeamount"], "rakeamount", seat, parse_money))
        knockouts.extend(_read_knockout(name, child, seat, names, parse_money) for child in children)
    if reported_rake:
        hand.ipokerReportedRake = sum(reported_rake, Decimal(0))
    _apply_knockouts(hand, knockouts)


def validate_cashout_accounting(hand) -> None:
    """Check explicit rake against the contested pot after uncalled returns."""
    if not hand.cashedOut:
        return
    pot = sum(hand.pot.committed.values(), Decimal(0)) + sum(hand.pot.common.values(), Decimal(0)) + hand.pot.stp
    rake = pot - hand.totalcollected
    if rake < 0:
        raise FpdbParseError(f"iPoker cashout contested awards exceed pot in hand {hand.handid}")
    reported = getattr(hand, "ipokerReportedRake", None)
    if reported is not None and reported != rake:
        raise FpdbParseError(
            f"iPoker cashout rake mismatch in hand {hand.handid}: reported {reported}, calculated {rake}"
        )
    hand.rake = rake


def set_knockout_flags(hand, tournament_name) -> None:
    """Retain evidenced knockout flags after tournament defaults are applied."""
    label = tournament_name or ""
    events = getattr(hand, "ipokerKnockouts", [])
    progressive_label = bool(re.search(r"\b(?:PKO|Progressive\s+Knockout)\b", label, re.IGNORECASE))
    knockout_label = bool(re.search(r"\bKnockout\b", label, re.IGNORECASE))
    hand.isKO = bool(events or progressive_label or knockout_label)
    hand.isProgressive = progressive_label or any(added for _name, _kicked, _paid, added in events)
    hand.isProgressive = bool(hand.isProgressive)
