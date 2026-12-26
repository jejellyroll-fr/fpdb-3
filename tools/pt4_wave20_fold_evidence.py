"""Offline diagnostic for private Fold-to-PF-3Bet decision vectors.

Input is JSONL of normalized, chronological voluntary preflop actions. This
module describes recorded actions. It does not infer legal raise rights or
native decision attribution from a player-hand flag. Forced posts and refunds
must be handled by the producer. No database or network access is performed.
"""

from __future__ import annotations

import argparse
import collections
import json
import os
from pathlib import Path

FIELDS = ("native_event", "fpdb_event", "native_opportunity", "fpdb_opportunity")
ACTIONS = {"RAISE", "CALL", "FOLD", "CHECK"}


def direction(native, fpdb):
    if native is None or fpdb is None:
        return "UNKNOWN"
    if native == fpdb:
        return "BOTH" if native else "NEITHER"
    return "PT4_ONLY" if native else "FPDB_ONLY"


def validate_row(row):
    if not isinstance(row.get("complete"), bool):
        raise ValueError("complete must be boolean")
    for field in FIELDS:
        value = row.get(field)
        if value is not None and (not isinstance(value, int) or isinstance(value, bool) or value not in (0, 1)):
            raise ValueError("counter must be 0, 1 or null")
    target = row.get("target")
    actions = row.get("actions")
    if not isinstance(target, str) or not target or not isinstance(actions, list):
        raise ValueError("invalid target or actions")
    for action in actions:
        if (
            not isinstance(action, dict)
            or not isinstance(action.get("actor"), str)
            or not action["actor"]
            or action.get("action") not in ACTIONS
        ):
            raise ValueError("invalid action")
    return target, actions


def target_role(target, actions, first, prior):
    if actions[first]["actor"] == target:
        return "OPENER"
    if any(a["actor"] == target for a in actions[:first]):
        return "PRIOR_VOLUNTARY"
    if "CALL" in prior:
        return "PRIOR_CALLER"
    return "PRIOR_VOLUNTARY" if prior else "UNINVESTED"


def replay(row):
    """Describe the target relative to the second recorded preflop raise.

    A raise includes an all-in raise, as classified by the source parser.
    COMPLETE means the producer verified the relevant action sequence.
    Positions and source counter flags are observations, not legal rights.
    """
    target, actions = validate_row(row)
    result = {
        "event_direction": direction(row.get("native_event"), row.get("fpdb_event")),
        "opportunity_direction": direction(row.get("native_opportunity"), row.get("fpdb_opportunity")),
        "role": "UNKNOWN",
        "response": "UNKNOWN",
        "intervening_raise": None,
        "native_attribution": "UNVERIFIED",
        "legal_raise_right": "UNKNOWN",
        "prior_voluntary_actions": None,
        "response_action_index": None,
        "last_raise_index": None,
    }
    if not row["complete"]:
        return result
    raises = [i for i, action in enumerate(actions) if action["action"] == "RAISE"]
    if len(raises) < 2:
        result["role"] = "NO_RECORDED_3BET"
        return result
    first, second = raises[:2]
    prior = [a["action"] for a in actions[:second] if a["actor"] == target]
    result["prior_voluntary_actions"] = prior
    role = target_role(target, actions, first, prior)
    result["role"] = role
    result["intervening_raise"] = False
    result["second_raise_actor_is_target"] = actions[second]["actor"] == target
    if actions[second]["actor"] == target:
        result["response"] = "TARGET_IS_3BETTOR"
        return result
    result["last_raise_index"] = second
    for index, action in enumerate(actions[second + 1 :], start=second + 1):
        if action["actor"] == target:
            result["response"] = action["action"]
            result["response_action_index"] = index
            return result
        if action["action"] == "RAISE":
            result["intervening_raise"] = True
            result["last_raise_index"] = index
    result["response"] = "NO_RECORDED_RESPONSE"
    return result


def summarize(rows):
    counts = collections.Counter()
    details = []
    seen = set()
    for row in rows:
        token = row.get("token")
        if not isinstance(token, str) or not token or token in seen:
            raise ValueError("missing or duplicate token")
        seen.add(token)
        result = replay(row)
        counts["rows"] += 1
        for metric in ("event", "opportunity"):
            value = result[metric + "_direction"]
            counts[metric + ":" + value] += 1
            position = row.get("position")
            known_positions = {"SB", "BB", "BTN", *(f"BTN-{i}" for i in range(1, 8))}
            position = position if isinstance(position, str) and position in known_positions else "UNKNOWN"
            counts["position:" + position + ":" + metric + ":" + value] += 1
            if value not in ("BOTH", "NEITHER"):
                for dimension in ("role", "response"):
                    counts[metric + ":" + dimension + ":" + result[dimension]] += 1
                intervening = result["intervening_raise"]
                label = "UNKNOWN" if intervening is None else str(intervening).upper()
                counts[metric + ":intervening:" + label] += 1
        if any(result[m + "_direction"] not in ("BOTH", "NEITHER") for m in ("event", "opportunity")):
            details.append({"token": token, "position": row.get("position"), **result})
    return dict(sorted(counts.items())), details


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path, help="private normalized JSONL")
    parser.add_argument("--private-details", type=Path, help="new file in an existing private directory")
    args = parser.parse_args(argv)
    with args.input.open(encoding="utf-8") as stream:
        counts, details = summarize(json.loads(line) for line in stream if line.strip())
    if args.private_details:
        if args.private_details.parent.stat().st_mode & 0o077:
            parser.error("details directory must be private")
        fd = os.open(args.private_details, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(details, stream, sort_keys=True)
    print(json.dumps(counts, sort_keys=True))


if __name__ == "__main__":
    main()
