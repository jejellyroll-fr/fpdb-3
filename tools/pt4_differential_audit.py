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
from dataclasses import asdict, dataclass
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


@dataclass(frozen=True)
class DifferentialRow:
    hand_anon: str
    player_anon: str
    metric: str
    pt4_event: int | None
    fpdb_event: int | None
    pt4_opportunity: int | None
    fpdb_opportunity: int | None
    event_status: str
    opportunity_status: str
    semantic_compatibility: str
    verdict: str


@dataclass(frozen=True)
class JoinFinding:
    hand_anon: str
    player_anon: str
    verdict: str


DEFAULT_METRICS: dict[str, MetricSpec] = {
    # Event flags are comparable, but exact global parity depends on matching
    # room/variant/position and opportunity definitions supplied by the audit.
    # Event flags can still be counted, but the live PT4 schema probe did not
    # establish VPIP's stock opportunity denominator, so do not imply rate
    # comparability here.
    "vpip": MetricSpec("flg_vpip", "street0VPI", semantic_compatibility="UNVERIFIED"),
    "pfr": MetricSpec(
        "cnt_p_raise", "street0Aggr", semantic_compatibility="DIFFERENT_DEFINITION", pt4_event_mode="positive"
    ),
    "three_bet": MetricSpec(
        "flg_p_3bet", "street0_3BDone", "flg_p_3bet_opp", "street0_3BChance", "EQUIVALENT_WITH_FILTERS"
    ),
}


def _counter(value: Any) -> int | None:
    """Normalize a nullable boolean/count without treating NULL as zero."""
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        value = value.strip()
        if value in {"true", "True", "t", "yes"}:
            return 1
        if value in {"false", "False", "f", "no"}:
            return 0
        return int(value)
    return int(value)


def _pair_status(left: int | None, right: int | None) -> str:
    if left is None or right is None:
        return "MISSING_SOURCE_DATA"
    return "VERIFIED_MATCH" if left == right else "UNRESOLVED"


def _verdict(event_status: str, opportunity_status: str, semantic_compatibility: str) -> str:
    if semantic_compatibility == "UNAVAILABLE":
        return "UNAVAILABLE"
    if opportunity_status == "UNAVAILABLE":
        return "UNAVAILABLE"
    if event_status == "UNRESOLVED" or opportunity_status == "UNRESOLVED":
        return "UNRESOLVED"
    if event_status == "MISSING_SOURCE_DATA" or opportunity_status == "MISSING_SOURCE_DATA":
        return "MISSING_SOURCE_DATA"
    if semantic_compatibility == "UNVERIFIED":
        return "UNVERIFIED"
    if semantic_compatibility == "EXACT_EQUIVALENCE":
        return "VERIFIED_MATCH"
    if semantic_compatibility == "DIFFERENT_DEFINITION":
        return "LEGITIMATE_DEFINITION_DIFFERENCE"
    return "PARTIALLY_COMPARABLE"


def _metric_value(row: Mapping[str, Any], field: str, mode: str = "value") -> int | None:
    value = _counter(row.get(field))
    if value is None or mode == "value":
        return value
    if mode == "positive":
        return int(value > 0)
    raise ValueError(f"unknown metric normalization mode: {mode}")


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
            findings.append(JoinFinding(hand, player, "MISSING_SOURCE_DATA"))
            continue
        hand = str(raw_hand)
        player = str(raw_player)
        key = (hand, player)
        if not hand or not player:
            findings.append(JoinFinding(hand, player, "MISSING_SOURCE_DATA"))
            continue
        elif key in indexed:
            duplicate_keys.add(key)
            findings.append(JoinFinding(hand, player, "CORPUS_MISMATCH"))
        else:
            indexed[key] = row
    for key in duplicate_keys:
        indexed.pop(key, None)
    return indexed, findings


def compare_player_hand_rows(
    pt4_rows: Sequence[Mapping[str, Any]],
    fpdb_rows: Sequence[Mapping[str, Any]],
    metrics: Mapping[str, MetricSpec] = DEFAULT_METRICS,
) -> tuple[list[DifferentialRow], list[JoinFinding]]:
    """Compare rows joined by `(hand_anon, player_anon)`, never display name."""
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
            findings.append(JoinFinding(hand, player, "CORPUS_MISMATCH"))
            continue
        for metric, spec in metrics.items():
            event_p = _metric_value(p, spec.pt4_event, spec.pt4_event_mode)
            event_f = _counter(f.get(spec.fpdb_event))
            if spec.pt4_opportunity is None and spec.fpdb_opportunity is None:
                opp_p = opp_f = None
                opp_status = "NOT_CONFIGURED"
            elif spec.pt4_opportunity is None or spec.fpdb_opportunity is None:
                opp_p = (
                    _metric_value(p, spec.pt4_opportunity, spec.pt4_opportunity_mode)
                    if spec.pt4_opportunity is not None
                    else None
                )
                opp_f = _counter(f.get(spec.fpdb_opportunity)) if spec.fpdb_opportunity is not None else None
                opp_status = "UNAVAILABLE"
            else:
                opp_p = _metric_value(p, spec.pt4_opportunity, spec.pt4_opportunity_mode)
                opp_f = _counter(f.get(spec.fpdb_opportunity))
                opp_status = _pair_status(opp_p, opp_f)

            event_status = _pair_status(event_p, event_f)
            verdict = _verdict(event_status, opp_status, spec.semantic_compatibility)

            results.append(
                DifferentialRow(
                    hand,
                    player,
                    metric,
                    event_p,
                    event_f,
                    opp_p,
                    opp_f,
                    event_status,
                    opp_status,
                    spec.semantic_compatibility,
                    verdict,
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
    event_status = _pair_status(pn, fn)
    opportunity_status = _pair_status(pd, fd)
    pt4_rate = pn / pd if pn is not None and pd is not None and pd > 0 else None
    fpdb_rate = fn / fd if fn is not None and fd is not None and fd > 0 else None
    delta = abs(pt4_rate - fpdb_rate) if pt4_rate is not None and fpdb_rate is not None else None
    verdict = _verdict(event_status, opportunity_status, semantic_compatibility)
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
    selected = {name: DEFAULT_METRICS[name] for name in args.metrics.split(",") if name in DEFAULT_METRICS}
    if not selected:
        parser.error("--metrics must name at least one supported metric")
    results, findings = compare_player_hand_rows(_read_csv(args.pt4_csv), _read_csv(args.fpdb_csv), selected)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    if args.format == "json":
        args.output.write_text(
            json.dumps(
                {"comparisons": [asdict(row) for row in results], "join_findings": [asdict(row) for row in findings]},
                indent=2,
            ),
            encoding="utf-8",
        )
    elif args.format == "csv":
        with args.output.open("w", newline="", encoding="utf-8") as stream:
            writer = csv.DictWriter(stream, fieldnames=list(DifferentialRow.__dataclass_fields__))
            writer.writeheader()
            writer.writerows(asdict(row) for row in results)
        joins_path = args.output.with_suffix(args.output.suffix + ".joins.csv")
        with joins_path.open("w", newline="", encoding="utf-8") as stream:
            writer = csv.DictWriter(stream, fieldnames=list(JoinFinding.__dataclass_fields__))
            writer.writeheader()
            writer.writerows(asdict(row) for row in findings)
    else:
        counts: dict[str, dict[str, int]] = {}
        for row in results:
            bucket = counts.setdefault(row.metric, {})
            bucket[row.verdict] = bucket.get(row.verdict, 0) + 1
        lines = [
            "# PT4–FPDB differential summary",
            "",
            "No display player names are emitted.",
            "",
            "| Metric | Verdict counts |",
            "|---|---|",
        ]
        lines.extend(
            f"| {metric} | {', '.join(f'{key}: {value}' for key, value in sorted(values.items()))} |"
            for metric, values in sorted(counts.items())
        )
        lines.extend(["", f"Join findings: {len(findings)}", ""])
        args.output.write_text("\n".join(lines), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
