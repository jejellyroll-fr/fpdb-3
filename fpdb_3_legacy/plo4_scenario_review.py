"""Read a local conditional-EV scenario for a freshly reconstructed closing prefix.

The bundle is an explicit offline input. It never authorizes an annotation or
changes the hand, and contains model assumptions that must remain local.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from fractions import Fraction
from pathlib import Path
from typing import NamedTuple

MAX_BUNDLE_BYTES = 2 * 1024 * 1024
SEATS = {"SB": "s0", "BB": "s1", "BU": "s2"}
KINDS = {"raises": "raise", "calls": "call", "bets": "bet", "folds": "fold", "checks": "check"}


class ScenarioRefusal(ValueError):
    """The local scenario cannot be matched safely to the selected decision."""


def _require(condition, reason):
    if not condition:
        raise ScenarioRefusal(reason)


def _integer(value):
    return isinstance(value, int) and not isinstance(value, bool)


def canonical_digest(value):
    encoded = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(encoded.encode("ascii")).hexdigest()


def project_scenario_prefix(public):
    """Convert the current #1282 public facts into the offline adapter contract."""
    try:
        _require(public["schema"] == "fpdb-3/plo4-closing-flop" and public["version"] == 1, "unsupported_prefix")
        _require(public["street"] == "FLOP" and public["legal_options"] == ["fold", "call"], "unsupported_decision")
        bb = public["big_blind_cents"]
        _require(_integer(bb) and bb > 0, "invalid_units")

        def amount(cents):
            _require(_integer(cents) and cents >= 0, "invalid_amount")
            return str(Fraction(cents, bb))

        def seat(name):
            _require(name in SEATS, "unsupported_seat")
            return SEATS[name]

        preflop: list[dict[str, int | str]] = []
        flop: list[dict[str, int | str]] = []
        prior = dict.fromkeys(SEATS, 0)
        for post in public["posts"]:
            name, added = post["seat"], post["added_cents"]
            _require(post["kind"] in {"small blind", "big blind"}, "unsupported_post")
            prior[name] += added
            preflop.append(
                {
                    "index": len(preflop),
                    "seat": seat(name),
                    "kind": "post",
                    "added": amount(added),
                    "to": amount(prior[name]),
                }
            )
        street = dict.fromkeys(SEATS, 0)
        for event in public["actions"]:
            name, added = event["seat"], event["added_cents"]
            kind = KINDS[event["kind"]]
            if event["street"] == "PREFLOP":
                prior[name] += added
                _require(kind in {"raise", "call"} and event["to_cents"] == prior[name], "preflop_amount_mismatch")
                preflop.append(
                    {
                        "index": len(preflop),
                        "seat": seat(name),
                        "kind": kind,
                        "added": amount(added),
                        "to": amount(prior[name]),
                    }
                )
            else:
                _require(event["street"] == "FLOP", "future_action")
                street[name] += added
                _require(event["to_cents"] in (None, street[name]), "flop_amount_mismatch")
                flop.append(
                    {
                        "index": len(flop),
                        "seat": seat(name),
                        "kind": kind,
                        "added": amount(added),
                        "to": amount(street[name]),
                    }
                )
        seats = []
        by_name = {s["seat"]: s for s in public["seats"]}
        _require(set(by_name) == set(SEATS), "unsupported_seats")
        for name in SEATS:
            s = by_name[name]
            _require(
                s["street_cents"] == street[name] and s["total_cents"] == prior[name] + street[name],
                "contribution_mismatch",
            )
            seats.append(
                {
                    "seat": seat(name),
                    "prior": amount(prior[name]),
                    "street": amount(street[name]),
                    "total": amount(s["total_cents"]),
                    "remaining": amount(s["behind_cents"]),
                    "starting_stack": amount(s["total_cents"] + s["behind_cents"]),
                    "status": "live" if s["eligible"] else "folded",
                }
            )
        actor = seat(public["actor"])
        return {
            "schema": "closing-plo4-prefix/v1",
            "decision_key": "local-" + public["decision_id"],
            "game": "plo4_high_cash",
            "units": "BB",
            "street": "flop",
            "boards": ["".join(public["board"])],
            "hero_cards": "".join(public["hero_cards"]),
            "actor": actor,
            "seats": seats,
            "actions": flop,
            "preflop_actions": preflop,
            "pending": [actor],
            "eligible_pots": 1,
            "pot": amount(public["gross_pot_cents"]),
        }
    except (KeyError, TypeError, ArithmeticError) as exc:
        raise ScenarioRefusal("malformed_local_prefix") from exc


class ScenarioReview(NamedTuple):
    """Observed amounts and modeled outcomes remain separately identified."""

    decision_key: str
    model_revision: str
    model_sha256: str
    gross_pot_bb: Fraction
    call_bb: Fraction
    net_pot_bb: float
    break_even: float
    equity: float
    call_ev_bb: float


def _finite_number(value):
    _require(isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value), "invalid_result_number")
    return float(value)


def _fraction(value):
    _require(
        isinstance(value, str) and len(value) <= 64 and re.fullmatch(r"[0-9]+(?:[./][0-9]+)?", value), "invalid_amount"
    )
    return Fraction(value)


def _unique_fields(pairs):
    obj = {}
    for key, value in pairs:
        _require(key not in obj, "duplicate_field")
        obj[key] = value
    return obj


def _validate_deals(model, prefix):
    deals = model["joint_deals"]
    _require(isinstance(deals, list) and 0 < len(deals) <= 48, "invalid_joint_deals")
    live_count = sum(s["status"] == "live" for s in prefix["seats"])
    folded_count = len(prefix["seats"]) - live_count
    for deal in deals:
        _require(
            set(deal) == {"live", "folded", "weight"}
            and len(deal["live"]) == live_count
            and len(deal["folded"]) == folded_count
            and _fraction(deal["weight"]) > 0,
            "invalid_joint_deals",
        )
        holdings = deal["live"] + deal["folded"]
        _require(
            all(isinstance(h, str) and re.fullmatch(r"(?:[2-9TJQKA][cdhs]){4}", h) for h in holdings), "invalid_cards"
        )
        _require(
            set(holdings[0][i : i + 2] for i in range(0, 8, 2))
            == set(prefix["hero_cards"][i : i + 2] for i in range(0, 8, 2)),
            "hero_model_mismatch",
        )
        cards = prefix["boards"][0] + "".join(holdings)
        _require(len(set(cards[i : i + 2] for i in range(0, len(cards), 2))) == len(cards) // 2, "card_collision")


def _validate_coverage(model, trace, local):
    coverage = trace["coverage"]
    count = local["legal_joint_deals"]
    mass = _finite_number(local["compatible_mass"])
    expected_mass = sum((_fraction(deal["weight"]) for deal in model["joint_deals"]), Fraction(0))
    _require(
        coverage["coverage"] == local["coverage"]
        and _integer(count)
        and _integer(coverage["legal_joint_deals"])
        and count == coverage["legal_joint_deals"] == len(model["joint_deals"])
        and count > 0
        and mass > 0
        and _finite_number(coverage["compatible_mass"]) == mass
        and math.isclose(mass, float(expected_mass), rel_tol=1e-9, abs_tol=0),
        "coverage_mismatch",
    )


def load_scenario(path: Path, public: dict) -> ScenarioReview:
    """Load one explicitly selected bundle and bind it to current local facts."""
    with path.open("rb") as stream:
        raw = stream.read(MAX_BUNDLE_BYTES + 1)
    _require(len(raw) <= MAX_BUNDLE_BYTES, "oversized_bundle")
    try:
        bundle = json.loads(
            raw, object_pairs_hook=_unique_fields, parse_constant=lambda _value: _require(False, "invalid_number")
        )
        if isinstance(bundle, dict) and bundle.get("schema") == "fpdb-plo4-review-bundle/v1":
            trace = bundle.get("trace")
            if isinstance(trace, dict) and trace.get("status") in ("abstained", "refused"):
                raise ScenarioRefusal("unpriced_result")
            _require(bundle.get("result") is not None, "missing_result")
        _require(set(bundle) == {"schema", "model", "trace", "result"}, "unexpected_bundle_fields")
        _require(bundle["schema"] == "fpdb-plo4-review-bundle/v1", "unsupported_bundle")
        prefix = project_scenario_prefix(public)
        model, trace, result = (bundle[key] for key in ("model", "trace", "result"))
        _require(
            model["schema"] == "closing-plo4-model/v1"
            and model["units"] == "BB"
            and model["conditioning"] == "at_node_posterior"
            and model["payoff"] == "high_only"
            and isinstance(model["revision"], str)
            and 0 < len(model["revision"].strip()) <= 128
            and model["revision"].isprintable(),
            "unsupported_model",
        )
        _require(
            model["prefix_sha256"] == canonical_digest(prefix) and trace["prefix_sha256"] == canonical_digest(prefix),
            "stale_prefix",
        )
        _validate_deals(model, prefix)
        _require(
            trace["schema"] == "closing-plo4-trace/v1"
            and trace["decision_key"] == prefix["decision_key"]
            and trace["model_sha256"] == canonical_digest(model)
            and trace["model_revision"] == model["revision"]
            and bool(model["revision"]),
            "invalid_trace",
        )
        _require(
            trace["status"] == "ok"
            and result["schema"] == "pe-plo4-flop-call-ev/v1"
            and result["status"] == "ok"
            and result.get("strategy_certification") is None,
            "unpriced_result",
        )
        _require(
            result.get("model_sha256") == canonical_digest(model)
            and result.get("prefix_sha256") == canonical_digest(prefix),
            "result_binding_mismatch",
        )
        binding = trace["binding"]
        gross = Fraction(public["gross_pot_cents"], public["big_blind_cents"])
        call = Fraction(public["to_call_cents"], public["big_blind_cents"])
        _require(
            binding["units"] == "BB"
            and _fraction(binding["gross_pot"]) == gross
            and _fraction(binding["call_price"]) == call,
            "binding_mismatch",
        )
        local = result["local_result"]
        _require(
            local["units"] == "BB"
            and local["conditioning"] == model["conditioning"]
            and local["payoff"] == model["payoff"]
            and local["ev_kind"] == "conditional_action"
            and local["street"] == "flop"
            and local["actor"] == 0
            and local["input_mode"] == "joint_deals"
            and local["live_seat_count"] == sum(s["status"] == "live" for s in prefix["seats"])
            and sorted(local["board"]) == sorted(public["board"])
            and local["coverage"]["complete"] is True,
            "result_context_mismatch",
        )
        _validate_coverage(model, trace, local)
        _require(
            math.isclose(_finite_number(local["pot"]), float(gross), abs_tol=1e-8)
            and math.isclose(_finite_number(local["call_price"]), float(call), abs_tol=1e-8),
            "result_amount_mismatch",
        )
        net = _finite_number(local["net_pot_after_call"])
        equity = _finite_number(local["actor_equity"])
        ev = _finite_number(local["call_ev_bb"])
        rake = _fraction(model["rake"]["fraction"]) * (gross + call)
        cap = _fraction(model["rake"]["cap"])
        if cap:
            rake = min(rake, cap)
        _require(
            net > 0
            and math.isclose(net, float(gross + call - rake), abs_tol=1e-8)
            and 0 <= equity <= 1
            and math.isclose(ev, net * equity - float(call), abs_tol=1e-8),
            "inconsistent_result",
        )
        return ScenarioReview(
            prefix["decision_key"],
            model["revision"],
            canonical_digest(model),
            gross,
            call,
            net,
            float(call) / net,
            equity,
            ev,
        )
    except (KeyError, TypeError, ValueError, ArithmeticError, RecursionError) as exc:
        if isinstance(exc, ScenarioRefusal):
            raise
        raise ScenarioRefusal("malformed_bundle") from exc
