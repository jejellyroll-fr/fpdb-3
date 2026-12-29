"""Independent hand/player reference for ordinary PokerStars cash NLHE.

The reference reads source lines only. Unsupported forced posts and missing
stacks are reported as unknown. Decisions are evaluated before the action.
"""

from __future__ import annotations

import re
from decimal import Decimal
from typing import Any

SEAT = re.compile(r"^Seat (\d+): (.+?) \([$]([0-9.]+) in chips\)$", re.M)
POST = re.compile(r"^(.+): posts (small|big) blind [$]([0-9.]+)")
ACTION = re.compile(r"^(.+?): (folds|checks|calls|raises|bets)\b")


def _realised_actions(after: str, rows: dict[str, Any]) -> None:
    # Read the entire street, including decisions after the pot was entered.
    for line_no, line in enumerate(after.splitlines(), 1):
        if line.startswith("*** "):
            break
        match = ACTION.match(line)
        if match and match[1] in rows:
            name, kind = match.groups()
            for metric, kinds in (("vpip", {"calls", "raises", "bets"}), ("pfr", {"raises", "bets"})):
                if kind in kinds:
                    rows[name][f"{metric}_done"] = True
                    rows[name][f"{metric}_line"] = line_no
                    rows[name][f"{metric}_action"] = kind


def reference(source: str) -> dict[str, Any]:  # noqa: C901, PLR0912 - sequential source decisions
    if not source.startswith(("PokerStars Hand #", "PokerStars Game #")) or "*** HOLE CARDS ***" not in source:
        return {"status": "unsupported", "reason": "source_format"}
    seat_rows = SEAT.findall(source)
    seats = {name: (int(seat), Decimal(stack)) for seat, name, stack in seat_rows}
    if len(seats) != len(seat_rows) or len({seat for seat, _ in seats.values()}) != len(seats):
        return {"status": "unknown", "reason": "duplicate_seat_or_name"}
    if len(seats) < 2:
        return {"status": "unknown", "reason": "missing_stacks"}
    before, _, after = source.partition("*** HOLE CARDS ***")
    posts: dict[str, Decimal] = {}
    for line in before.splitlines():
        match = POST.match(line)
        if match and match[1] in seats:
            posts[match[1]] = posts.get(match[1], Decimal(0)) + Decimal(match[3])
        elif ": posts " in line:
            return {"status": "unsupported", "reason": "additional_forced_post"}
    if not posts:
        return {"status": "unknown", "reason": "missing_blinds"}
    inactive = set(re.findall(r"(?m)^(.+?): (?:is )?sitting out\b", source))
    for name in inactive:
        if (
            name in seats
            and name not in posts
            and not any((match := ACTION.match(line)) and match[1] == name for line in after.splitlines())
        ):
            del seats[name]
    price = max(posts.values())
    remaining = {name: stack - posts.get(name, Decimal(0)) for name, (_, stack) in seats.items()}
    result = {
        name: {
            "seat": seat,
            "rfi": (0, 0),
            "open_limp": (0, 0),
            "vpip_done": False,
            "pfr_done": False,
            "vpip_line": 0,
            "pfr_line": 0,
            "vpip_action": "none",
            "pfr_action": "none",
            "line": 0,
            "action": "none",
            "rfi_reason": "no_unopened_decision",
            "limp_reason": "no_unopened_decision",
        }
        for name, (seat, _) in seats.items()
    }
    _realised_actions(after, result)
    folded: set[str] = set()
    entered = False
    for line_no, line in enumerate(after.splitlines(), 1):
        if line.startswith("*** "):
            break
        match = ACTION.match(line)
        if not match or match[1] not in seats:
            continue
        name, kind = match.groups()
        if entered:
            break
        owed = max(Decimal(0), price - posts.get(name, Decimal(0)))
        responder = any(other != name and other not in folded and remaining[other] > 0 for other in seats)
        can_raise = remaining[name] > owed and responder
        can_call = owed > 0 and remaining[name] > 0
        row = result[name]
        row["line"] = line_no
        row["action"] = kind
        row["rfi"] = (int(can_raise), int(can_raise and kind in {"raises", "bets"}))
        row["open_limp"] = (int(can_call), int(can_call and kind == "calls"))
        row["rfi_reason"] = "raise_available" if can_raise else "no_raise_right"
        row["limp_reason"] = "positive_call_available" if can_call else "no_positive_call"
        if kind == "folds":
            folded.add(name)
        elif kind in {"calls", "raises", "bets"}:
            entered = True
    return {"status": "available", "rows": result}


def compare(source: str, game: dict[str, Any], observed: dict[str, Any]) -> dict[str, Any]:
    if game.get("type") != "ring" or game.get("category") != "holdem" or game.get("limitType") != "nl":
        return {"status": "not_applicable", "reason": "ordinary_cash_nlhe_only"}
    expected = reference(source)
    if expected["status"] != "available":
        return expected
    findings = []
    for name, row in expected["rows"].items():
        actual = observed.get(name)
        for metric, columns in (
            ("rfi", ("raiseFirstInChance", "raisedFirstIn")),
            ("open_limp", ("street0OpenLimpChance", "street0OpenLimp")),
            ("gp_limp", ("street0OpenLimpChance", "cnt_gp_limp")),
        ):
            target = row["open_limp" if metric == "gp_limp" else metric]
            values = tuple(actual.get(column) for column in columns) if actual is not None else (None, None)
            if values != target:
                position = str(actual.get("position", "")) if actual else ""
                findings.append(
                    {
                        "seat": row["seat"],
                        "position": position if re.fullmatch(r"[A-Za-z0-9+_-]{0,8}", position) else "",
                        "grain": "hand_player",
                        "street": "PREFLOP",
                        "source_line": row["line"],
                        "action": row["action"],
                        "metric": metric,
                        "expected": target,
                        "observed": values,
                        "reason": "counter_mismatch",
                        "eligibility_reason": row["rfi_reason" if metric == "rfi" else "limp_reason"],
                    }
                )
        for metric, column in (("vpip", "street0VPI"), ("pfr", "street0Aggr")):
            target = row[f"{metric}_done"]
            value = actual.get(column) if actual is not None else None
            if value != target:
                position = str(actual.get("position", "")) if actual else ""
                findings.append(
                    {
                        "seat": row["seat"],
                        "position": position if re.fullmatch(r"[A-Za-z0-9+_-]{0,8}", position) else "",
                        "grain": "hand_player",
                        "street": "PREFLOP",
                        "source_line": row[f"{metric}_line"],
                        "action": row[f"{metric}_action"],
                        "metric": metric,
                        "expected": target,
                        "observed": value,
                        "reason": "realised_action_mismatch",
                    }
                )
    if set(observed) != set(expected["rows"]):
        findings.append({"grain": "hand_player", "metric": "identity", "reason": "player_population_mismatch"})
    return {"status": "fail" if findings else "pass", "findings": findings, "checked_players": len(expected["rows"])}


def check_hand(hand: Any, source: str) -> dict[str, Any]:
    """Compare the real in-memory projection with the independent source."""
    game = getattr(hand, "gametype", {}) or {}
    if game.get("type") != "ring" or game.get("category") != "holdem" or game.get("limitType") != "nl":
        return {"status": "not_applicable", "reason": "ordinary_cash_nlhe_only"}
    original_ids = getattr(hand, "playerIds", None)
    try:
        hand.playerIds = {player[1]: player[0] for player in hand.players}
        hand.assembleHand()
        result = compare(source, game, hand.handsplayers)
        from tools.corpus.decision_reference import compare_decisions

        opportunities = compare_decisions(source, hand.handsplayers, hand.actions.get(hand.actionStreets[1], []))
        result["opportunities"] = opportunities
        if opportunities["status"] == "fail":
            result["status"] = "fail"
        return result
    except (AttributeError, KeyError, TypeError, ValueError, ArithmeticError) as exc:
        return {"status": "fail", "reason": "projection_exception", "exception": type(exc).__name__}
    finally:
        hand.playerIds = original_ids
