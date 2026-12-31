"""Stable selections and hand-level balances for the Chip Flows views."""

from collections import defaultdict
from dataclasses import dataclass, replace

from .chip_flows import AggregateEdge, FlowEdge, FlowGroup, FlowSource, FlowUnit


@dataclass(frozen=True)
class FlowSelection:
    unit: FlowUnit
    mode: str
    kind: str
    source: int | None
    target: int | None
    granularity: str


def selection_key(unit: FlowUnit, mode: str, item: AggregateEdge) -> FlowSelection:
    edge = item.edge
    return FlowSelection(unit, mode, edge.kind, edge.source, edge.target,
                         "hand" if mode == "change" else "source")


def balance_edges(group: FlowGroup) -> tuple[AggregateEdge, ...]:
    """Classify each player once per hand, retaining signed slice evidence."""
    hands: dict[tuple[int, int], list[FlowSource]] = defaultdict(list)
    for item in group.edges:
        edge = item.edge
        if edge.kind != "change":
            continue
        player = edge.source if edge.source is not None else edge.target
        if player is None:
            continue
        sign = -1 if edge.source is not None else 1
        for source in item.sources:
            hands[player, source.hand_id].append(replace(source, amount=sign * source.amount))
    buckets: dict[FlowEdge, list[FlowSource]] = defaultdict(list)
    for (player, _hand), sources in sorted(hands.items()):
        net = sum(source.amount for source in sources)
        edge = FlowEdge(player if net <= 0 else None, player if net > 0 else None,
                        0, "balance_zero" if net == 0 else "balance")
        buckets[edge].extend(sources)
    return tuple(
        AggregateEdge(replace(edge, amount=abs(sum(s.amount for s in sources))),
                      tuple(sorted({s.hand_id for s in sources})), tuple(sources))
        for edge, sources in sorted(buckets.items(), key=lambda pair: str(pair[0]))
    )


def hand_sources(item: AggregateEdge, *, signed: bool) -> tuple[tuple[int, int, tuple[FlowSource, ...]], ...]:
    """Return one row per hand while retaining every supplied slice."""
    hands: dict[int, list[FlowSource]] = defaultdict(list)
    for source in item.sources:
        hands[source.hand_id].append(source)
    return tuple((hand, sum(s.amount if signed else abs(s.amount) for s in sources), tuple(sources))
                 for hand, sources in sorted(hands.items()))
