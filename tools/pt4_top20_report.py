"""Summarize already reconciled player-hand comparisons without exposing keys."""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from decimal import ROUND_HALF_UP, Decimal
from fractions import Fraction
from html import escape
from math import isfinite
from typing import Any

from tools.pt4_differential_audit import DifferentialRow, compare_aggregate_counters

Identity = tuple[str, str]
DEFAULT_METRICS = ("vpip", "pfr", "three_bet")
POSITIONS = frozenset(
    {"SB", "BB", "UTG", "UTG+1", "UTG+2", "MP", "HJ", "CO", "BTN", *(f"BTN-{n}" for n in range(1, 8))}
)
CLASSES = frozenset(
    {
        "INVALID_SOURCE_DATA",
        "MISSING_SOURCE_DATA",
        "UNAVAILABLE",
        "LEGITIMATE_DEFINITION_DIFFERENCE",
        "EVENT_COUNTER_MISMATCH",
        "OPPORTUNITY_COUNTER_MISMATCH",
        "MISSING_NATIVE_COMPONENT_PROJECTION",
        "SEMANTICS_UNVERIFIED",
        "INCOMPLETE_COMPARISON",
        "PLAYER_HAND_COUNTER_MISMATCH",
        "NO_RAW_COUNTER_DISCREPANCY",
        "EXPERIMENTAL_COUNTER_DIFFERENCE",
        "RAW_EVENT_DIFFERENCE_UNVERIFIED",
        "RAW_OPPORTUNITY_DIFFERENCE_UNVERIFIED",
    }
)
CONTEXT_FIELDS = (
    "action_sequence_index",
    "live_amount",
    "chips_behind",
    "action_faced",
    "eligibility",
    "native_rule_version",
    "fpdb_rule_version",
)


def _action_context(evidence: Mapping[str, Any] | None) -> dict[str, Any]:
    """Expose only allowlisted decision evidence, leaving absent values unknown."""
    result: dict[str, Any] = dict.fromkeys(CONTEXT_FIELDS, "UNAVAILABLE")
    for field in CONTEXT_FIELDS:
        value = (evidence or {}).get(field)
        if value is None or value == "UNAVAILABLE":
            continue
        if field == "action_sequence_index":
            valid = isinstance(value, int) and not isinstance(value, bool) and value >= 0
        elif field in {"live_amount", "chips_behind"}:
            valid = isinstance(value, (int, float)) and not isinstance(value, bool) and isfinite(value) and value >= 0
        elif field == "eligibility":
            valid = isinstance(value, bool)
        elif field == "action_faced":
            valid = isinstance(value, str) and value in {"none", "check", "call", "bet", "raise", "all_in"}
        else:
            valid = isinstance(value, str) and bool(re.fullmatch(r"[A-Za-z0-9_.-]{1,40}", value))
        if not valid:
            raise ValueError("invalid anonymous decision evidence")
        result[field] = value
    return result


def _rounded_percentage(value: Fraction) -> Decimal:
    return (Decimal(value.numerator) * 100 / Decimal(value.denominator)).quantize(
        Decimal("0.01"), rounding=ROUND_HALF_UP
    )


def _sum_known(values: Sequence[int | None]) -> int | None:
    return (
        sum(value for value in values if value is not None) if values and all(v is not None for v in values) else None
    )


def _summary(rows: Sequence[DifferentialRow], expected: int, metric: str) -> dict[str, Any]:
    complete = len(rows) == expected and expected > 0
    semantics = {row.semantic_compatibility for row in rows}
    semantic = next(iter(semantics)) if len(semantics) == 1 and complete else "UNVERIFIED"
    counters = (
        (
            [_sum_known([getattr(row.event, side) for row in rows]) for side in ("pt4", "fpdb")]
            + [_sum_known([getattr(row.opportunity, side) for row in rows]) for side in ("pt4", "fpdb")]
        )
        if complete
        else [None] * 4
    )
    pn, fn, pd, fd = counters
    result = compare_aggregate_counters(metric, pn, pd, fn, fd, semantic)
    if semantic == "UNVERIFIED":
        result["statistical_discrepancy"] = None
        if result["verdict"] not in {"INVALID_SOURCE_DATA", "MISSING_SOURCE_DATA", "UNAVAILABLE"}:
            result["verdict"] = "UNVERIFIED"
        if result["discrepancy_class"] == "EVENT_COUNTER_MISMATCH":
            result["discrepancy_class"] = "RAW_EVENT_DIFFERENCE_UNVERIFIED"
        elif result["discrepancy_class"] == "OPPORTUNITY_COUNTER_MISMATCH":
            result["discrepancy_class"] = "RAW_OPPORTUNITY_DIFFERENCE_UNVERIFIED"
    fractions = None
    if pn is not None and pd is not None and fn is not None and fd is not None:
        if pd > 0 and fd > 0 and 0 <= pn <= pd and 0 <= fn <= fd:
            fractions = (Fraction(pn, pd), Fraction(fn, fd))
    result["exact_fraction_agreement"] = fractions[0] == fractions[1] if fractions else None
    result["rounded_only_agreement"] = (
        fractions[0] != fractions[1] and _rounded_percentage(fractions[0]) == _rounded_percentage(fractions[1])
        if fractions
        else None
    )
    _check_player_hand_agreement(result, rows)
    classes = Counter(_decision_class(row) for row in rows)
    if not complete:
        classes["MISSING_SOURCE_DATA"] += expected - len(rows)
    result["decision_classes"] = dict(sorted(classes.items()))
    result["expected_player_hands"] = expected
    result["compared_player_hands"] = len(rows)
    return result


def _check_player_hand_agreement(result: dict[str, Any], rows: Sequence[DifferentialRow]) -> None:
    # Equal totals can hide different player-hand events or opportunities.
    event_mismatch = any(row.event.pt4 != row.event.fpdb for row in rows)
    opportunity_mismatch = any(row.opportunity.pt4 != row.opportunity.fpdb for row in rows)
    if event_mismatch and result["event_status"] == "VERIFIED_MATCH":
        result["event_status"] = "UNRESOLVED"
    if opportunity_mismatch and result["opportunity_status"] == "VERIFIED_MATCH":
        result["opportunity_status"] = "UNRESOLVED"
    if (event_mismatch or opportunity_mismatch) and result["discrepancy_class"] == "NO_RAW_COUNTER_DISCREPANCY":
        result["discrepancy_class"] = "PLAYER_HAND_COUNTER_MISMATCH"
        if result["verdict"] == "VERIFIED_MATCH":
            result["verdict"] = "COUNTER_MISMATCH"
            result["statistical_discrepancy"] = True


def _decision_class(row: DifferentialRow) -> str:
    if row.semantic_compatibility == "UNVERIFIED":
        if row.discrepancy_class == "EVENT_COUNTER_MISMATCH":
            return "RAW_EVENT_DIFFERENCE_UNVERIFIED"
        if row.discrepancy_class == "OPPORTUNITY_COUNTER_MISMATCH":
            return "RAW_OPPORTUNITY_DIFFERENCE_UNVERIFIED"
    return row.discrepancy_class if row.discrepancy_class in CLASSES else "UNVERIFIED"


def _decision_difference(
    row: DifferentialRow | None,
    player: str,
    hand: str,
    position: str,
    metric: str,
    evidence: Mapping[str, Any] | None = None,
) -> dict[str, Any] | None:
    invalid = False
    if row:
        invalid = any(
            event is not None and opportunity is not None and not 0 <= event <= opportunity
            for event, opportunity in ((row.event.pt4, row.opportunity.pt4), (row.event.fpdb, row.opportunity.fpdb))
        )
    if row and row.event.pt4 == row.event.fpdb and row.opportunity.pt4 == row.opportunity.fpdb:
        if (
            row.event.pt4 is not None
            and row.opportunity.pt4 is not None
            and 0 <= row.event.pt4 <= row.opportunity.pt4
            and not invalid
        ):
            return None
    return {
        "player": player,
        "hand": hand,
        "position": position if position in POSITIONS else "UNMAPPED",
        "metric": metric,
        "pt4_events": row.event.pt4 if row else None,
        "fpdb_events": row.event.fpdb if row else None,
        "pt4_opportunities": row.opportunity.pt4 if row else None,
        "fpdb_opportunities": row.opportunity.fpdb if row else None,
        "classification": "INVALID_SOURCE_DATA" if invalid else _decision_class(row) if row else "MISSING_SOURCE_DATA",
        "semantic_compatibility": row.semantic_compatibility if row else "UNVERIFIED",
        "action_context": _action_context(evidence),
    }


def build_top20_report(  # noqa: C901, PLR0912
    cohort: Sequence[Identity],
    comparisons: Sequence[DifferentialRow],
    positions: Mapping[Identity, str],
    metrics: Sequence[str] = DEFAULT_METRICS,
    *,
    rank_keys: Mapping[str, tuple[str, int]] | None = None,
    hand_rank_keys: Mapping[str, int] | None = None,
    decision_evidence: Mapping[tuple[Identity, str], Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """Rank matched players by hand count and summarize verified position labels.

    The caller must establish the exact matched cohort and position mapping.
    Keys are used for matching and tie breaking and never included in the report.
    Missing metric rows leave counters unknown. Rates use two decimal places.
    """
    if len(set(cohort)) != len(cohort) or any(not hand or not player for hand, player in cohort):
        raise ValueError("cohort identities must be unique and nonempty")
    if not metrics or len(set(metrics)) != len(metrics):
        raise ValueError("metrics must be unique and nonempty")
    cohort_set = set(cohort)
    indexed: dict[tuple[Identity, str], DifferentialRow] = {}
    for row in comparisons:
        identity = (row.hand_anon, row.player_anon)
        key = (identity, row.metric)
        if identity not in cohort_set or key in indexed:
            raise ValueError("comparison identities must be unique and belong to the cohort")
        indexed[key] = row
    by_player: dict[str, list[Identity]] = defaultdict(list)
    for identity in cohort:
        by_player[identity[1]].append(identity)
    if rank_keys is not None:
        if set(rank_keys) != set(by_player) or len(set(rank_keys.values())) != len(by_player):
            raise ValueError("ranking keys must uniquely identify every matched player")
        ranked = sorted(by_player, key=lambda player: (-len(by_player[player]), rank_keys[player]))[:20]
    else:
        ranked = sorted(by_player, key=lambda player: (-len(by_player[player]), player))[:20]
    hands = {hand for hand, _player in cohort}
    if hand_rank_keys is not None:
        if set(hand_rank_keys) != hands or len(set(hand_rank_keys.values())) != len(hands):
            raise ValueError("hand ranking keys must uniquely identify every matched hand")
        ordered_hands = sorted(hands, key=hand_rank_keys.__getitem__)
    else:
        ordered_hands = sorted(hands)
    hand_labels = {hand: f"H{rank:04d}" for rank, hand in enumerate(ordered_hands, 1)}
    players = []
    decision_differences = []
    for rank, player in enumerate(ranked, 1):
        identities = by_player[player]
        by_position: dict[str, list[Identity]] = defaultdict(list)
        for identity in identities:
            position = positions.get(identity, "UNMAPPED")
            by_position[position if position in POSITIONS else "UNMAPPED"].append(identity)
            for metric in metrics:
                difference = _decision_difference(
                    indexed.get((identity, metric)),
                    f"P{rank:02d}",
                    hand_labels[identity[0]],
                    position,
                    metric,
                    (decision_evidence or {}).get((identity, metric)),
                )
                if difference is not None:
                    decision_differences.append(difference)

        def summarize(group: Sequence[Identity]) -> dict[str, Any]:
            return {
                metric: _summary(
                    [indexed[(identity, metric)] for identity in group if (identity, metric) in indexed],
                    len(group),
                    metric,
                )
                for metric in metrics
            }

        players.append(
            {
                "player": f"P{rank:02d}",
                "player_hands": len(identities),
                "overall": summarize(identities),
                "positions": {position: summarize(group) for position, group in sorted(by_position.items())},
            }
        )
    return {
        "selection_method": "bounded matched cash cohort, player-hand count descending, private key ascending for ties",
        "matched_player_count": len(by_player),
        "selected_player_count": len(players),
        "metrics": list(metrics),
        "players": players,
        "decision_differences": sorted(
            decision_differences, key=lambda row: (row["player"], row["hand"], row["metric"])
        ),
    }


def render_top20_dashboard(report: Mapping[str, Any]) -> str:
    """Render a local dashboard from an anonymized report produced above."""

    def label(value: Any) -> str:
        return escape(str(value)) if value is not None else "Unavailable"

    def rate(value: Any) -> str:
        return f"{value * 100:.2f}%" if isinstance(value, (int, float)) else "Unavailable"

    def counter(numerator: Any, denominator: Any) -> str:
        return f"{label(numerator)}/{label(denominator)}"

    metrics = report["metrics"]
    cards = []
    rows = []
    position_names = {"Overall"}
    for metric in metrics:
        values = [player["overall"][metric] for player in report["players"]]
        matches = sum(v["event_status"] == v["opportunity_status"] == "VERIFIED_MATCH" for v in values)
        cards.append(
            f"<article><strong>{label(metric)}</strong><p>{matches}/{len(values)} raw counter matches</p></article>"
        )
    for player in report["players"]:
        scopes = {"Overall": player["overall"], **player["positions"]}
        position_names.update(scopes)
        for position, values in scopes.items():
            for metric, value in values.items():
                delta = value["absolute_delta"]
                delta_pp = f"{delta * 100:.2f} pp" if isinstance(delta, (int, float)) else "Unavailable"
                rows.append(
                    f'<tr data-position="{label(position)}"><td>{label(player["player"])}</td>'
                    f"<td>{label(position)}</td><td>{label(metric)}</td>"
                    f"<td>{counter(value['pt4_numerator'], value['pt4_denominator'])}</td>"
                    f"<td>{counter(value['fpdb_numerator'], value['fpdb_denominator'])}</td>"
                    f"<td>{rate(value['pt4_percentage'])}</td><td>{rate(value['fpdb_percentage'])}</td>"
                    f"<td>{delta_pp}</td><td>{label(value['discrepancy_class'])}</td>"
                    f"<td>{label(value['exact_fraction_agreement'])}</td>"
                    f"<td>{label(value['rounded_only_agreement'])}</td></tr>"
                )
    options = "".join(
        f'<option value="{label(p)}">{label(p)}</option>' for p in ["Overall", *sorted(position_names - {"Overall"})]
    )
    differences = "".join(
        f"<tr><td>{label(d['player'])}</td><td>{label(d['hand'])}</td><td>{label(d['position'])}</td>"
        f"<td>{label(d['metric'])}</td><td>{counter(d['pt4_events'], d['pt4_opportunities'])}</td>"
        f"<td>{counter(d['fpdb_events'], d['fpdb_opportunities'])}</td><td>{label(d['classification'])}</td>"
        f"<td>{label(d['action_context'])}</td></tr>"
        for d in report["decision_differences"]
    )
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>PT4 and FPDB player comparison</title><style>
body{{font:16px system-ui;margin:2rem;color:#172337;background:#f4f6fa}}main{{max-width:1450px;margin:auto}}
.cards{{display:flex;gap:1rem;flex-wrap:wrap}}article,table{{background:white;border:1px solid #ccd3de;border-radius:8px}}
article{{padding:1rem;min-width:170px}}.scroll{{overflow:auto}}table{{border-collapse:collapse;width:100%;margin-top:1rem}}
th,td{{padding:.5rem;text-align:left;border-bottom:1px solid #dce1e9;white-space:nowrap}}th{{background:#e5ebf5}}
select{{padding:.4rem}}[hidden]{{display:none}}
</style></head><body><main><h1>PT4 and FPDB player comparison</h1>
<p>{label(report["selected_player_count"])} selected of {label(report["matched_player_count"])} matched players.</p>
<p>{label(report["selection_method"])}. Raw counter matches require decision review.</p>
<div class="cards">{"".join(cards)}</div><p><label>Position <select id="position">{options}</select></label></p>
<div class="scroll"><table id="summary"><thead><tr><th>Player</th><th>Position</th><th>Metric</th><th>PT4 events/opportunities</th>
<th>FPDB events/opportunities</th><th>PT4 rate</th><th>FPDB rate</th><th>Difference</th><th>Classification</th>
<th>Exact fraction</th><th>Rounded only</th></tr></thead><tbody>{"".join(rows)}</tbody></table></div>
<details><summary>Raw decision differences and missing data</summary><p>Unavailable action evidence is marked explicitly. Differences require review.</p>
<div class="scroll"><table><thead><tr><th>Player</th><th>Hand</th><th>Position</th><th>Metric</th>
<th>PT4 events/opportunities</th><th>FPDB events/opportunities</th><th>Classification</th><th>Action context</th></tr></thead>
<tbody>{differences}</tbody></table></div></details>
<script>const position = document.getElementById('position');
function filter() {{ document.querySelectorAll('#summary tbody tr').forEach(row => {{ row.hidden = row.dataset.position !== position.value; }}); }}
position.addEventListener('change', filter); filter();</script></main></body></html>"""
