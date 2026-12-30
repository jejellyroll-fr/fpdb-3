"""Independent preflop decision reference for ordinary PokerStars cash NLHE.

Read ordered source actions and chip amounts. Unknown inputs are never treated
as a negative opportunity. Results are aggregated once per hand and player.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from tools.corpus.preflop_reference import ACTION, POST, SEAT, reference

COLUMNS = {
    "vpip": ("street0VPIChance", "street0VPI"),
    "pfr": ("street0AggrChance", "street0Aggr"),
    "steal": ("stealChance", "stealDone"),
    "three_bet": ("street0_3BChance", "street0_3BDone"),
    "four_bet": ("street0_4BChance", "street0_4BDone"),
    "squeeze": ("street0_SqueezeChance", "street0_SqueezeDone"),
}


@dataclass
class Ledger:
    paid: dict[str, Decimal]
    remaining: dict[str, Decimal]
    price: Decimal
    minimum_raise: Decimal
    folded: set[str] = field(default_factory=set)
    last_price: dict[str, Decimal] = field(default_factory=dict)


@dataclass
class BettingRound:
    level: int = 1
    opener: str | None = None
    aggressor: str | None = None
    opened: bool = False
    cold_call: bool = False
    action_number: int = 0


@dataclass
class State:
    seats: dict[str, tuple[int, Decimal]]
    steal_players: set[str]
    ledger: Ledger
    flags: dict[str, dict[str, list[bool]]]
    rows: list[dict[str, Any]] = field(default_factory=list)
    round: BettingRound = field(default_factory=BettingRound)


def _initial_state(source: str, names: dict[str, Any]) -> State | str:
    seats = {name: (int(seat), Decimal(stack)) for seat, name, stack in SEAT.findall(source) if name in names}
    button_match = re.search(r"Seat #(\d+) is the button", source)
    if not button_match:
        return "missing_button"
    button = int(button_match[1])
    order = sorted(seat for seat, _ in seats.values())
    if button not in order:
        return "button_outside_population"
    by_seat = {seat: name for name, (seat, _) in seats.items()}
    steal_players = {by_seat[button]}
    if len(order) >= 4:
        steal_players.add(by_seat[order[(order.index(button) - 1) % len(order)]])
    before = source.partition("*** HOLE CARDS ***")[0]
    paid = dict.fromkeys(seats, Decimal(0))
    for line in before.splitlines():
        post = POST.match(line)
        if post and post[1] in paid:
            paid[post[1]] += Decimal(post[3])
            if post[2] == "small":
                steal_players.add(post[1])
    price = max(paid.values())
    if price <= 0 or any(paid[n] > seats[n][1] for n in seats):
        return "invalid_blinds"
    remaining = {n: seats[n][1] - paid[n] for n in seats}
    flags = {n: {metric: [False, False] for metric in COLUMNS} for n in seats}
    return State(seats, steal_players, Ledger(paid, remaining, price, price), flags)


def _raise_reason(state: State, name: str) -> str:
    owed = max(Decimal(0), state.ledger.price - state.ledger.paid[name])
    if state.ledger.remaining[name] <= owed:
        return "stack_cannot_raise"
    if not any(n != name and n not in state.ledger.folded and state.ledger.remaining[n] > 0 for n in state.seats):
        return "no_responder"
    if (
        name in state.ledger.last_price
        and state.ledger.price - state.ledger.last_price[name] < state.ledger.minimum_raise
    ):
        return "raise_not_reopened"
    return "raise_available"


def _record(state: State, name: str, action: str) -> bool:
    reason = _raise_reason(state, name)
    can_raise = reason == "raise_available"
    eligible = {
        "vpip": True,
        "pfr": can_raise,
        "steal": can_raise and not state.round.opened and name in state.steal_players,
        "three_bet": can_raise and state.round.level == 2,
        "four_bet": can_raise and state.round.level == 3 and name == state.round.opener,
        "squeeze": can_raise and state.round.level == 2 and state.round.cold_call,
    }
    relevant = {
        "vpip": True,
        "pfr": True,
        "steal": not state.round.opened and name in state.steal_players,
        "three_bet": state.round.level == 2,
        "four_bet": state.round.level == 3 and name == state.round.opener,
        "squeeze": state.round.level == 2 and state.round.cold_call,
    }
    state.round.action_number += 1
    for metric, opportunity in eligible.items():
        done = action in {"calls", "raises", "bets"} if metric == "vpip" else action in {"raises", "bets"}
        state.flags[name][metric][0] |= opportunity
        state.flags[name][metric][1] |= opportunity and done
        primary_reason = (
            "voluntary_decision" if metric == "vpip" else (reason if relevant[metric] else "different_decision")
        )
        state.rows.append(
            {
                "action": state.round.action_number,
                "seat": state.seats[name][0],
                "metric": metric,
                "verb": action,
                "state": "eligible" if opportunity else "excluded",
                "reason": primary_reason,
                "facing_seat": state.seats[state.round.aggressor][0] if state.round.aggressor else None,
                "done": opportunity and done,
            }
        )
    return can_raise


def _call(state: State, name: str, line: str) -> str | None:
    amount = re.search(r"calls \$([\d.]+)", line)
    if not amount:
        return "unreadable_call"
    delta = Decimal(amount[1])
    owed = max(Decimal(0), state.ledger.price - state.ledger.paid[name])
    if delta != min(owed, state.ledger.remaining[name]):
        return "inconsistent_call"
    state.ledger.paid[name] += delta
    state.ledger.remaining[name] -= delta
    if state.round.level == 2 and name != state.round.opener:
        state.round.cold_call = True
    state.round.opened = True
    return None


def _raise(state: State, name: str, line: str, can_raise: bool) -> str | None:
    amount = re.search(r" to \$([\d.]+)", line)
    if not amount:
        return "unreadable_raise"
    target = Decimal(amount[1])
    delta = target - state.ledger.paid[name]
    if not can_raise or target <= state.ledger.price or delta > state.ledger.remaining[name]:
        return "inconsistent_raise"
    state.ledger.remaining[name] -= delta
    state.ledger.paid[name] = target
    increase = target - state.ledger.price
    state.ledger.minimum_raise = max(state.ledger.minimum_raise, increase)
    state.ledger.price = target
    if state.round.level == 1:
        state.round.opener = name
    state.round.aggressor = name
    state.round.level += 1
    state.round.opened = True
    return None


def _apply(state: State, name: str, action: str, line: str, can_raise: bool) -> str | None:
    error = None
    if action == "folds":
        state.ledger.folded.add(name)
    elif action == "calls":
        error = _call(state, name, line)
    elif action in {"raises", "bets"}:
        error = _raise(state, name, line, can_raise)
    state.ledger.last_price[name] = state.ledger.price
    return error


def decisions(source: str) -> dict[str, Any]:
    """Return one primary reason per action and hand-level opportunity flags."""
    base = reference(source)
    if base["status"] != "available":
        return {"status": base["status"], "reason": base["reason"]}
    state = _initial_state(source, base["rows"])
    if isinstance(state, str):
        return {"status": "unknown", "reason": state}
    after = source.partition("*** HOLE CARDS ***")[2]
    for line in after.splitlines():
        if line.startswith("*** "):
            break
        match = ACTION.match(line)
        if not match:
            continue
        name, action = match.groups()
        if name not in state.seats:
            return {"status": "unknown", "reason": "actor_outside_population"}
        if name in state.ledger.folded or state.ledger.remaining[name] <= 0:
            return {"status": "unknown", "reason": "actor_cannot_act"}
        can_raise = _record(state, name, action)
        error = _apply(state, name, action, line, can_raise)
        if error:
            return {"status": "unknown", "reason": error}
    return {"status": "available", "flags": state.flags, "rows": state.rows}


def _compare_actions(rows: list[dict[str, Any]], seats: dict[str, Any], actions: list[Any]) -> list[dict[str, Any]]:
    expected = [(r["action"], r["seat"], r["facing_seat"], r["verb"]) for r in rows if r["metric"] == "vpip"]
    actual: list[tuple[int, int | None, int | None, str]] = []
    aggressor: int | None = None
    for action in actions:
        name, verb = action[:2]
        seat = seats.get(name, {}).get("seat")
        actual.append((len(actual) + 1, seat, aggressor, verb))
        if verb in {"raises", "bets"}:
            aggressor = seat
    findings = []
    for index in range(max(len(expected), len(actual))):
        wanted = expected[index] if index < len(expected) else None
        found = actual[index] if index < len(actual) else None
        if wanted != found:
            findings.append(
                {
                    "action": index + 1,
                    "expected": wanted,
                    "observed": found,
                    "reason": "source_action_attribution_mismatch",
                }
            )
    return findings


def compare_decisions(source: str, observed: dict[str, Any], actions: list[Any] | None = None) -> dict[str, Any]:
    """Compare hand/player flags and keep only pseudonymous decision evidence."""
    from tools.corpus.source_partition import source_partition

    result = decisions(source)
    partition = source_partition(source, result, tuple(COLUMNS))
    if result["status"] != "available":
        return {**result, "partition": partition}
    seats = reference(source)["rows"]
    findings = []
    for name, metrics in result["flags"].items():
        for metric, expected in metrics.items():
            opportunity, done = COLUMNS[metric]
            actual = observed.get(name)
            columns = (opportunity, done)
            if not isinstance(actual, dict):
                actual = {}
            missing = [column for column in columns if actual.get(column) is None]
            invalid = [
                column
                for column in columns
                if column not in missing
                and (not isinstance(actual[column], (bool, int)) or actual[column] not in (0, 1))
            ]
            if missing or invalid:
                findings.append(
                    {
                        "seat": seats[name]["seat"],
                        "metric": metric,
                        "expected": expected,
                        "missing_columns": missing,
                        "invalid_columns": invalid,
                        "reason": "decision_counter_unavailable" if missing else "decision_counter_invalid",
                    },
                )
                continue
            values = [bool(actual[opportunity]), bool(actual[done])]
            if values != expected:
                findings.append(
                    {
                        "seat": seats[name]["seat"],
                        "metric": metric,
                        "expected": expected,
                        "observed": values,
                        "reason": "decision_counter_mismatch",
                    }
                )
    if actions is not None:
        findings.extend(_compare_actions(result["rows"], seats, actions))
    counts = Counter((row["metric"], row["state"]) for row in result["rows"])
    return {
        "status": "fail" if findings else "pass",
        "findings": findings,
        "decisions": result["rows"],
        "partition": partition,
        "counts": [{"metric": metric, "state": state, "count": n} for (metric, state), n in sorted(counts.items())],
    }
