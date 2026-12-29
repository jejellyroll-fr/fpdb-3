"""Compare synthetic Fixed Limit decisions with the pre-#1570 implementation."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import types
from decimal import Decimal as D

from fpdb_3_legacy import fixed_limit_eligibility as current

BASELINE = "8fa247f5ae083d26b6872579bd1f693fa5c450ef"
SOURCE = "fpdb_3_legacy/fixed_limit_eligibility.py"


def baseline_module(ref):
    source = subprocess.check_output(["git", "show", f"{ref}:{SOURCE}"], text=True)
    module = types.ModuleType("fixed_limit_1634_baseline")
    sys.modules[module.__name__] = module
    exec(compile(source, SOURCE, "exec"), module.__dict__)  # noqa: S102 - trusted local Git revision
    return module


def cases():
    # Each observation is made before the named actor's next action.
    return {
        "open": ([], "A"),
        "full-bet": ([("A", "bets", "1", "1", False)], "B"),
        "short-single": ([("A", "bets", "1", "1", False), ("B", "raises", "1.4", "1.4", True)], "A"),
        "short-cumulative": ([("A", "bets", "1", "1", False), ("B", "raises", "1.4", "1.4", True),
                              ("D", "calls", "1.4", None, False), ("C", "raises", "2", "2", True)], "A"),
        "intermediate-caller": ([("A", "bets", "1", "1", False), ("B", "raises", "1.4", "1.4", True),
                                ("D", "calls", "1.4", None, False), ("C", "raises", "2", "2", True)], "D"),
    }


def evaluate(module, events, actor, policy):
    rules = module.FixedLimitRules(D(1), 4, D(".75") if policy != "default" else None,
                                   heads_up_uncapped=False)
    if module is current and policy != "default":
        from dataclasses import replace

        rules = replace(rules, cumulative_short_all_ins={"on": True, "off": False, "legacy": None}[policy],
                        partial_all_in_counts_toward_cap=False if policy != "legacy" else "legacy")
    state = module.FixedLimitRound({p: D(20) for p in "ABCDE"}, {})
    for player, kind, amount, target, all_in in events:
        state.apply(player, kind, D(amount), total_to=D(target) if target else None, all_in=all_in, rules=rules)
    decision = state.decision(actor, rules)
    return {key: getattr(decision, key) for key in ("can_bet", "can_raise", "can_call", "full_bets_used")}


def compare(ref):
    old = baseline_module(ref)
    rows = []
    for name, (events, actor) in cases().items():
        for policy in ("default", "legacy", "on", "off"):
            before = evaluate(old, events, actor, policy)
            after = evaluate(current, events, actor, policy)
            rows.append({"decision": f"{name}:{actor}", "policy": policy, "baseline": before, "current": after})
    return {"baseline": ref, "cases": rows}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline-ref", default=BASELINE)
    print(json.dumps(compare(parser.parse_args().baseline_ref), indent=2))
