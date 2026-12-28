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
    recipients: dict[str, set[str]] = {}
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
    board_awards = {}
    complete_boards = True
    knockouts: list[tuple[str, str, Decimal | None, Decimal | None]] = []
    names = {unescape(attrs["name"]) for attrs, _ in entries}
    for attrs, children in entries:
        name = attrs["name"]
        seat = int(attrs["seat"])
        _apply_award(hand, attrs, parse_money)
        if getattr(hand, "runItTimes", 0) >= 2:
            keys = [f"board{run}win" for run in range(1, hand.runItTimes + 1)]
            if attrs.get("cashout") == "1" or not all(key in attrs for key in keys) or "win" not in attrs:
                complete_boards = False
            else:
                amounts = [_amount(attrs[key], key, seat, parse_money) for key in keys]
                if sum(amounts, Decimal(0)) != _amount(attrs["win"], "win", seat, parse_money):
                    raise FpdbParseError(f"iPoker conflicting board awards at seat {seat}")
                board_awards[name] = amounts
        if "rakeamount" in attrs:
            reported_rake.append(_amount(attrs["rakeamount"], "rakeamount", seat, parse_money))
        knockouts.extend(_read_knockout(name, child, seat, names, parse_money) for child in children)
    if reported_rake:
        hand.ipokerReportedRake = sum(reported_rake, Decimal(0))
    if complete_boards and board_awards:
        hand.ipokerBoardAwards = board_awards
    _apply_knockouts(hand, knockouts)


def validate_cashout_accounting(hand) -> None:
    """Check explicit rake against the contested pot after uncalled returns."""
    if not hand.cashedOut:
        return
    pot = sum(hand.pot.committed.values(), Decimal(0)) + sum(hand.pot.common.values(), Decimal(0)) + hand.pot.stp
    rake = pot - hand.totalcollected
    all_cashed_out = bool(hand.pot.committed) and all(name in hand.cashOutAmounts for name in hand.pot.committed)
    reported = getattr(hand, "ipokerReportedRake", None)
    if all_cashed_out:
        # The house owns the showdown awards. Insurance payments do not
        # establish their value, so only an explicit rake can settle the hand.
        if reported is None or reported > pot:
            raise FpdbParseError(f"iPoker cashout rake unknown or invalid in hand {hand.handid}")
        rake = reported
    if rake < 0:
        raise FpdbParseError(f"iPoker cashout contested awards exceed pot in hand {hand.handid}")
    if reported is not None and reported != rake:
        raise FpdbParseError(
            f"iPoker cashout rake mismatch in hand {hand.handid}: reported {reported}, calculated {rake}"
        )
    hand.rake = rake
    hand.ipokerRakeByPlayer = _cashout_rake_shares(hand, rake, all_cashed_out)


def _cashout_rake_shares(hand, rake, all_cashed_out):
    # Insurance payments are not pot awards. Allocate rake only to actual
    # contested winners, in cents, leaving house-owned rake unassigned.
    awards = {
        name: amount - hand.cashOutAmounts.get(name, Decimal(0))
        for name, amount in hand.collectees.items()
        if amount > hand.cashOutAmounts.get(name, Decimal(0))
    }
    shares = {name: 0 for name in hand.collectees}
    if awards and hand.totalcollected > 0:
        remaining = int(rake * 100)
        for name, amount in list(awards.items())[:-1]:
            shares[name] = int(rake * 100 * amount / hand.totalcollected)
            remaining -= shares[name]
        shares[next(reversed(awards))] = remaining
    elif all_cashed_out:
        # No player receives a reported pot award. For the existing per-player
        # rake column, attribute the house's rake by contributions.
        contributions = {
            name: amount + hand.pot.common.get(name, Decimal(0))
            for name, amount in hand.pot.committed.items()
            if amount + hand.pot.common.get(name, Decimal(0)) > 0
        }
        total = sum(contributions.values(), Decimal(0))
        remaining = int(rake * 100)
        for name, amount in list(contributions.items())[:-1]:
            shares[name] = int(rake * 100 * amount / total)
            remaining -= shares[name]
        if contributions:
            shares[next(reversed(contributions))] = remaining
    return shares


def set_knockout_flags(hand, tournament_name) -> None:
    """Retain evidenced knockout flags after tournament defaults are applied."""
    label = tournament_name or ""
    events = getattr(hand, "ipokerKnockouts", [])
    progressive_label = bool(re.search(r"\b(?:PKO|Progressive\s+Knockout)\b", label, re.IGNORECASE))
    knockout_label = bool(re.search(r"\bKnockout\b", label, re.IGNORECASE))
    hand.isKO = bool(events or progressive_label or knockout_label)
    hand.isProgressive = progressive_label or any(added for _name, _kicked, _paid, added in events)
    hand.isProgressive = bool(hand.isProgressive)
