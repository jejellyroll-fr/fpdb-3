"""Compare sanitized PT4 and FPDB player-hand rows by opaque identity.

This module intentionally compares integer event/opportunity flags before
calculating rates. It accepts already-reconciled anonymous CSV rows; it does
not connect to PT4 or print player names/identifiers.
"""

from __future__ import annotations

import argparse
import csv
import json
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, fields
from pathlib import Path
from typing import Any

SEMANTIC_CLASSES = {
    "EXACT_EQUIVALENCE",
    "EQUIVALENT_WITH_FILTERS",
    "DIFFERENT_DEFINITION",
    "PARTIALLY_COMPARABLE",
    "UNAVAILABLE",
    "UNVERIFIED",
}


@dataclass(frozen=True)
class MetricSpec:
    pt4_event: str
    fpdb_event: str
    pt4_opportunity: str | None = None
    fpdb_opportunity: str | None = None
    semantic_compatibility: str = "UNVERIFIED"
    pt4_event_mode: str = "value"
    pt4_opportunity_mode: str = "value"
    experimental: bool = False


@dataclass(frozen=True)
class CounterComparison:
    pt4: int | None
    fpdb: int | None
    status: str


@dataclass(frozen=True)
class DifferentialRow:
    hand_anon: str
    player_anon: str
    metric: str
    event: CounterComparison
    opportunity: CounterComparison
    semantic_compatibility: str
    verdict: str
    discrepancy_class: str
    statistical_discrepancy: bool | None
    experimental: bool = False

    @property
    def pt4_event(self) -> int | None:
        return self.event.pt4

    @property
    def fpdb_event(self) -> int | None:
        return self.event.fpdb

    @property
    def pt4_opportunity(self) -> int | None:
        return self.opportunity.pt4

    @property
    def fpdb_opportunity(self) -> int | None:
        return self.opportunity.fpdb

    @property
    def event_status(self) -> str:
        return self.event.status

    @property
    def opportunity_status(self) -> str:
        return self.opportunity.status


@dataclass(frozen=True)
class JoinFinding:
    hand_anon: str
    player_anon: str
    verdict: str
    source_side: str


DIFFERENTIAL_FIELDS = (
    "hand_anon",
    "player_anon",
    "metric",
    "pt4_event",
    "fpdb_event",
    "pt4_opportunity",
    "fpdb_opportunity",
    "event_status",
    "opportunity_status",
    "semantic_compatibility",
    "verdict",
    "discrepancy_class",
    "statistical_discrepancy",
    "experimental",
)


def _differential_dict(row: DifferentialRow, redact_keys: bool = False) -> dict[str, Any]:
    values = {field: getattr(row, field) for field in DIFFERENTIAL_FIELDS}
    if redact_keys:
        # A mixed report must not link ordinary rows to experimental rows.
        values["hand_anon"] = ""
        values["player_anon"] = ""
    return values


def _join_finding_dict(row: JoinFinding, redact_keys: bool) -> dict[str, str]:
    values = asdict(row)
    if redact_keys:
        values["hand_anon"] = ""
        values["player_anon"] = ""
    return values


DEFAULT_METRICS: dict[str, MetricSpec] = {
    # Event flags are comparable, but exact global parity depends on matching
    # room/variant/position and opportunity definitions supplied by the audit.
    # Event flags can still be counted, but the live PT4 schema probe did not
    # establish VPIP's stock opportunity denominator, so do not imply rate
    # comparability here.
    "vpip": MetricSpec(
        "flg_vpip", "street0VPI", fpdb_opportunity="street0VPIChance", semantic_compatibility="UNVERIFIED"
    ),
    "pfr": MetricSpec(
        "cnt_p_raise",
        "street0Aggr",
        fpdb_opportunity="street0AggrChance",
        semantic_compatibility="DIFFERENT_DEFINITION",
        pt4_event_mode="positive",
    ),
    "three_bet": MetricSpec(
        "flg_p_3bet", "street0_3BDone", "flg_p_3bet_opp", "street0_3BChance", "EQUIVALENT_WITH_FILTERS"
    ),
    # These are explicit generic component names for future independent FPDB
    # projections. Never substitute street0_4BDone/street0_C4BDone: those are
    # narrower FPDB counters and do not establish PT4 4Bet+ semantics.
    "4bet_plus": MetricSpec(
        "flg_p_4bet",
        "fpdb_fourbet_plus_done",
        "flg_p_4bet_opp",
        "fpdb_fourbet_plus_opp",
        "UNVERIFIED",
        experimental=True,
    ),
}


def summarize_fourbet_legal_evidence(evidence_rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Summarize independent legal-state evidence without joining it to metric flags.

    This helper accepts already anonymized evidence categories. An unresolved
    native/action alignment cannot carry an inferred legal state. Its output
    explicitly keeps PT4 statistical opportunity separate from legal rights.
    """
    legal_states = {"full_raise_available", "short_all_in_only", "no_responsive_opponent", "not_reopened"}
    counts = {state: 0 for state in sorted(legal_states)}
    aligned = unresolved = 0
    for row in evidence_rows:
        alignment = row.get("alignment_status")
        legal_state = row.get("legal_state")
        if alignment == "unresolved":
            if legal_state is not None:
                raise ValueError("unresolved alignment cannot carry a legal state")
            unresolved += 1
            continue
        if alignment != "aligned":
            raise ValueError("alignment_status must be aligned or unresolved")
        if legal_state not in legal_states:
            raise ValueError("aligned evidence must carry a supported legal state")
        aligned += 1
        counts[legal_state] += 1
    return {
        "decision_count": aligned + unresolved,
        "numerically_aligned_count": aligned,
        "unresolved_alignment_count": unresolved,
        "legal_state_counts": {state: count for state, count in counts.items() if count},
        "pt4_opportunity_is_legal_verdict": False,
    }


def _counter(value: Any) -> int | None:
    """Normalize a nullable boolean/count without treating NULL as zero."""
    if value is None:
        return None
    if isinstance(value, bool):
        value = int(value)
    elif isinstance(value, str):
        normalized = value.strip()
        if not normalized:
            return None
        boolean_values = {"true": 1, "True": 1, "t": 1, "yes": 1, "false": 0, "False": 0, "f": 0, "no": 0}
        if normalized in boolean_values:
            return boolean_values[normalized]
        return int(normalized)
    normalized = int(value)
    if normalized != value:
        raise ValueError("counter values must be integral")
    return normalized


def _pair_status(left: int | None, right: int | None) -> str:
    if left is None or right is None:
        return "MISSING_SOURCE_DATA"
    return "VERIFIED_MATCH" if left == right else "UNRESOLVED"


def _verdict(event_status: str, opportunity_status: str, semantic_compatibility: str) -> str:
    statuses = {event_status, opportunity_status}
    if "INVALID_SOURCE_DATA" in statuses:
        return "INVALID_SOURCE_DATA"
    if semantic_compatibility == "UNAVAILABLE" or opportunity_status == "UNAVAILABLE":
        return "UNAVAILABLE"
    if "UNRESOLVED" in statuses:
        return "UNRESOLVED"
    if "MISSING_SOURCE_DATA" in statuses:
        return "MISSING_SOURCE_DATA"
    return {
        "UNVERIFIED": "UNVERIFIED",
        "EXACT_EQUIVALENCE": "VERIFIED_MATCH",
        "DIFFERENT_DEFINITION": "LEGITIMATE_DEFINITION_DIFFERENCE",
    }.get(semantic_compatibility, "PARTIALLY_COMPARABLE")


def _discrepancy(
    event: CounterComparison,
    opportunity: CounterComparison,
    semantic_compatibility: str,
    *,
    opportunity_configured: bool = True,
) -> tuple[str, bool | None]:
    """Separate unequal counters from unavailable or unverified evidence."""
    statuses = {event.status, opportunity.status}
    outcomes = (
        ("INVALID_SOURCE_DATA" in statuses, ("INVALID_SOURCE_DATA", None)),
        ("MISSING_SOURCE_DATA" in statuses, ("MISSING_SOURCE_DATA", None)),
        (
            event.pt4 is None
            or event.fpdb is None
            or (opportunity_configured and (opportunity.pt4 is None or opportunity.fpdb is None)),
            ("MISSING_SOURCE_DATA", None),
        ),
        (semantic_compatibility == "UNAVAILABLE", ("UNAVAILABLE", None)),
        (semantic_compatibility == "DIFFERENT_DEFINITION", ("LEGITIMATE_DEFINITION_DIFFERENCE", None)),
        (
            event.pt4 is not None and event.fpdb is not None and event.pt4 != event.fpdb,
            ("EVENT_COUNTER_MISMATCH", True),
        ),
        (
            opportunity.pt4 is not None and opportunity.fpdb is not None and opportunity.pt4 != opportunity.fpdb,
            ("OPPORTUNITY_COUNTER_MISMATCH", True),
        ),
        (not opportunity_configured, ("MISSING_NATIVE_COMPONENT_PROJECTION", None)),
        (
            semantic_compatibility not in {"EXACT_EQUIVALENCE", "EQUIVALENT_WITH_FILTERS"},
            ("SEMANTICS_UNVERIFIED", None),
        ),
        ("UNRESOLVED" in statuses, ("INCOMPLETE_COMPARISON", None)),
    )
    return next((outcome for matches, outcome in outcomes if matches), ("NO_RAW_COUNTER_DISCREPANCY", False))


def _rate_validity(event: int | None, opportunity: int | None) -> str:
    if (event is not None and event < 0) or (opportunity is not None and opportunity < 0):
        return "INVALID_SOURCE_DATA"
    if event is None or opportunity is None:
        return "MISSING_SOURCE_DATA"
    if event > opportunity:
        return "INVALID_SOURCE_DATA"
    return "VERIFIED_MATCH"


def _event_status(left: int | None, right: int | None) -> str:
    if any(value is not None and value < 0 for value in (left, right)):
        return "INVALID_SOURCE_DATA"
    return _pair_status(left, right)


def _metric_value(row: Mapping[str, Any], field: str, mode: str = "value") -> int | None:
    value = _counter(row.get(field))
    if value is None or mode == "value":
        return value
    if mode == "positive":
        if value < 0:
            return value
        return int(value > 0)
    raise ValueError(f"unknown metric normalization mode: {mode}")


def _opportunity_comparison(
    pt4_row: Mapping[str, Any],
    fpdb_row: Mapping[str, Any],
    spec: MetricSpec,
    pt4_event: int | None,
    fpdb_event: int | None,
) -> CounterComparison:
    if spec.pt4_opportunity is None and spec.fpdb_opportunity is None:
        return CounterComparison(None, None, "NOT_CONFIGURED")
    pt4_opportunity = (
        _metric_value(pt4_row, spec.pt4_opportunity, spec.pt4_opportunity_mode)
        if spec.pt4_opportunity is not None
        else None
    )
    fpdb_opportunity = _counter(fpdb_row.get(spec.fpdb_opportunity)) if spec.fpdb_opportunity is not None else None
    if spec.pt4_opportunity is None or spec.fpdb_opportunity is None:
        validity = []
        if spec.pt4_opportunity is not None:
            validity.append(_rate_validity(pt4_event, pt4_opportunity))
        if spec.fpdb_opportunity is not None:
            validity.append(_rate_validity(fpdb_event, fpdb_opportunity))
        status = "INVALID_SOURCE_DATA" if "INVALID_SOURCE_DATA" in validity else "UNRESOLVED"
    else:
        validity = (_rate_validity(pt4_event, pt4_opportunity), _rate_validity(fpdb_event, fpdb_opportunity))
        status = (
            "INVALID_SOURCE_DATA"
            if "INVALID_SOURCE_DATA" in validity
            else _pair_status(pt4_opportunity, fpdb_opportunity)
        )
    return CounterComparison(pt4_opportunity, fpdb_opportunity, status)


def _index_rows(
    rows: Sequence[Mapping[str, Any]], side: str
) -> tuple[dict[tuple[str, str], Mapping[str, Any]], list[JoinFinding]]:
    indexed: dict[tuple[str, str], Mapping[str, Any]] = {}
    findings: list[JoinFinding] = []
    duplicate_keys: set[tuple[str, str]] = set()
    for row in rows:
        raw_hand = row.get("hand_anon")
        raw_player = row.get("player_anon")
        if raw_hand is None or raw_player is None:
            hand = "" if raw_hand is None else str(raw_hand)
            player = "" if raw_player is None else str(raw_player)
            findings.append(JoinFinding(hand, player, "MISSING_SOURCE_DATA", side))
            continue
        hand = str(raw_hand)
        player = str(raw_player)
        key = (hand, player)
        if not hand or not player:
            findings.append(JoinFinding(hand, player, "MISSING_SOURCE_DATA", side))
            continue
        if key in indexed:
            duplicate_keys.add(key)
            findings.append(JoinFinding(hand, player, "CORPUS_MISMATCH", side))
        else:
            indexed[key] = row
    for key in duplicate_keys:
        indexed.pop(key, None)
    return indexed, findings


def compare_player_hand_rows(
    pt4_rows: Sequence[Mapping[str, Any]],
    fpdb_rows: Sequence[Mapping[str, Any]],
    metrics: Mapping[str, MetricSpec] | None = None,
) -> tuple[list[DifferentialRow], list[JoinFinding]]:
    """Compare rows joined by `(hand_anon, player_anon)`, never display name."""
    if metrics is None:
        metrics = DEFAULT_METRICS
    pt4, pt4_findings = _index_rows(pt4_rows, "pt4")
    fpdb, fpdb_findings = _index_rows(fpdb_rows, "fpdb")
    findings = [*pt4_findings, *fpdb_findings]
    invalid_keys = {
        (finding.hand_anon, finding.player_anon) for finding in findings if finding.verdict == "CORPUS_MISMATCH"
    }
    keys = pt4.keys() | fpdb.keys()
    results: list[DifferentialRow] = []

    for hand, player in sorted(keys):
        if (hand, player) in invalid_keys:
            continue
        p = pt4.get((hand, player))
        f = fpdb.get((hand, player))
        if p is None or f is None:
            findings.append(JoinFinding(hand, player, "CORPUS_MISMATCH", "pt4" if p is None else "fpdb"))
            continue
        for metric, spec in metrics.items():
            event_p = _metric_value(p, spec.pt4_event, spec.pt4_event_mode)
            event_f = _counter(f.get(spec.fpdb_event))
            event_status = _event_status(event_p, event_f)
            event = CounterComparison(event_p, event_f, event_status)
            opportunity = _opportunity_comparison(p, f, spec, event_p, event_f)
            discrepancy_class, statistical_discrepancy = _discrepancy(
                event,
                opportunity,
                spec.semantic_compatibility,
                opportunity_configured=spec.pt4_opportunity is not None and spec.fpdb_opportunity is not None,
            )
            verdict = _verdict(event_status, opportunity.status, spec.semantic_compatibility)
            if spec.experimental and discrepancy_class in {"EVENT_COUNTER_MISMATCH", "OPPORTUNITY_COUNTER_MISMATCH"}:
                # Surface the observed difference without calling it a
                # statistical defect while generic semantics remain unverified.
                discrepancy_class = "EXPERIMENTAL_COUNTER_DIFFERENCE"
                statistical_discrepancy = None
                verdict = "EXPERIMENTAL_UNCERTIFIED"
            elif discrepancy_class == "MISSING_NATIVE_COMPONENT_PROJECTION":
                verdict = discrepancy_class
            elif discrepancy_class == "LEGITIMATE_DEFINITION_DIFFERENCE":
                verdict = discrepancy_class
            elif discrepancy_class in {"EVENT_COUNTER_MISMATCH", "OPPORTUNITY_COUNTER_MISMATCH"}:
                verdict = "COUNTER_MISMATCH"

            results.append(
                DifferentialRow(
                    hand,
                    player,
                    metric,
                    event,
                    opportunity,
                    spec.semantic_compatibility,
                    verdict,
                    discrepancy_class,
                    statistical_discrepancy,
                    spec.experimental,
                )
            )
    return results, findings


def compare_aggregate_counters(
    metric: str,
    pt4_num: Any,
    pt4_den: Any,
    fpdb_num: Any,
    fpdb_den: Any,
    semantic_compatibility: str,
) -> dict[str, Any]:
    """Compare exact integer counters first; rates remain NULL when unknown/zero."""
    if semantic_compatibility not in SEMANTIC_CLASSES:
        raise ValueError(f"unknown semantic compatibility: {semantic_compatibility}")
    pn, pd = _counter(pt4_num), _counter(pt4_den)
    fn, fd = _counter(fpdb_num), _counter(fpdb_den)
    event_status = _event_status(pn, fn)
    pt4_validity = _rate_validity(pn, pd)
    fpdb_validity = _rate_validity(fn, fd)
    opportunity_status = (
        "INVALID_SOURCE_DATA" if "INVALID_SOURCE_DATA" in (pt4_validity, fpdb_validity) else _pair_status(pd, fd)
    )
    pt4_rate = pn / pd if pt4_validity == "VERIFIED_MATCH" and pd > 0 else None
    fpdb_rate = fn / fd if fpdb_validity == "VERIFIED_MATCH" and fd > 0 else None
    delta = abs(pt4_rate - fpdb_rate) if pt4_rate is not None and fpdb_rate is not None else None
    verdict = _verdict(event_status, opportunity_status, semantic_compatibility)
    discrepancy_class, statistical_discrepancy = _discrepancy(
        CounterComparison(pn, fn, event_status),
        CounterComparison(pd, fd, opportunity_status),
        semantic_compatibility,
    )
    if discrepancy_class in {"EVENT_COUNTER_MISMATCH", "OPPORTUNITY_COUNTER_MISMATCH"}:
        verdict = "COUNTER_MISMATCH"
    return {
        "metric": metric,
        "pt4_numerator": pn,
        "pt4_denominator": pd,
        "fpdb_numerator": fn,
        "fpdb_denominator": fd,
        "pt4_percentage": pt4_rate,
        "fpdb_percentage": fpdb_rate,
        "absolute_delta": delta,
        "event_status": event_status,
        "opportunity_status": opportunity_status,
        "semantic_compatibility": semantic_compatibility,
        "verdict": verdict,
        "discrepancy_class": discrepancy_class,
        "statistical_discrepancy": statistical_discrepancy,
    }


def _read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8-sig") as stream:
        return list(csv.DictReader(stream))


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pt4-csv", type=Path, required=True, help="sanitized, anonymous PT4 reference CSV")
    parser.add_argument("--fpdb-csv", type=Path, required=True, help="sanitized FPDB rows with matching anonymous keys")
    parser.add_argument("--output", type=Path, required=True, help="write sanitized comparison output")
    parser.add_argument("--format", choices=("json", "csv", "markdown"), default="json")
    parser.add_argument("--metrics", default=",".join(DEFAULT_METRICS), help="comma-separated metric names")
    args = parser.parse_args(argv)
    requested = [name.strip() for name in args.metrics.split(",")]
    unknown = [name or "<empty>" for name in requested if not name or name not in DEFAULT_METRICS]
    if unknown:
        parser.error(f"unsupported or empty metric name(s): {', '.join(unknown)}")
    selected = {name: DEFAULT_METRICS[name] for name in dict.fromkeys(requested)}
    output_paths = [args.output]
    if args.format == "csv":
        output_paths.append(args.output.with_suffix(args.output.suffix + ".joins.csv"))
    if any(
        path.expanduser().resolve()
        in {
            args.pt4_csv.expanduser().resolve(),
            args.fpdb_csv.expanduser().resolve(),
        }
        for path in output_paths
    ):
        parser.error("comparison output and sidecars must be separate from both input snapshots")
    results, findings = compare_player_hand_rows(_read_csv(args.pt4_csv), _read_csv(args.fpdb_csv), selected)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    redact_join_keys = any(spec.experimental for spec in selected.values())
    if args.format == "json":
        args.output.write_text(
            json.dumps(
                {
                    "comparisons": [_differential_dict(row, redact_join_keys) for row in results],
                    "join_findings": [_join_finding_dict(row, redact_join_keys) for row in findings],
                    "experimental_metrics": [name for name, spec in selected.items() if spec.experimental],
                },
                indent=2,
            ),
            encoding="utf-8",
        )
    elif args.format == "csv":
        with args.output.open("w", newline="", encoding="utf-8") as stream:
            writer = csv.DictWriter(stream, fieldnames=DIFFERENTIAL_FIELDS)
            writer.writeheader()
            writer.writerows(_differential_dict(row, redact_join_keys) for row in results)
        joins_path = args.output.with_suffix(args.output.suffix + ".joins.csv")
        with joins_path.open("w", newline="", encoding="utf-8") as stream:
            writer = csv.DictWriter(stream, fieldnames=[field.name for field in fields(JoinFinding)])
            writer.writeheader()
            writer.writerows(_join_finding_dict(row, redact_join_keys) for row in findings)
    else:
        counts: dict[str, dict[str, int]] = {}
        discrepancy_counts: dict[str, dict[str, int]] = {}
        for row in results:
            bucket = counts.setdefault(row.metric, {})
            bucket[row.discrepancy_class] = bucket.get(row.discrepancy_class, 0) + 1
            flag = (
                "true"
                if row.statistical_discrepancy is True
                else "false"
                if row.statistical_discrepancy is False
                else "unknown"
            )
            flags = discrepancy_counts.setdefault(row.metric, {})
            flags[flag] = flags.get(flag, 0) + 1
        lines = [
            "# PT4–FPDB differential summary",
            "",
            "No display player names are emitted.",
            "",
            "| Metric | Experimental | Discrepancy classes | Statistical discrepancy (true / false / unknown) |",
            "|---|---|---|---|",
        ]
        lines.extend(
            f"| {metric} | {'yes' if any(row.metric == metric and row.experimental for row in results) else 'no'} | "
            f"{', '.join(f'{key}: {value}' for key, value in sorted(values.items()))} | "
            f"{discrepancy_counts[metric].get('true', 0)} / {discrepancy_counts[metric].get('false', 0)} / "
            f"{discrepancy_counts[metric].get('unknown', 0)} |"
            for metric, values in sorted(counts.items())
        )
        lines.extend(["", f"Join findings: {len(findings)}", ""])
        args.output.write_text("\n".join(lines), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
