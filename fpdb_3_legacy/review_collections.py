"""Deterministic post-session review collections (#973, #980).

A collection is a list of *candidates*: hands a stated rule picked out so a
person can look at them. It is not an evaluation. A big pot, a big loss or a
gap between the result and the all-in EV says "this hand is worth a look", never
"this hand was a mistake", and an all-in EV is not a decision EV. Nothing here
reads or infers an opponent's hidden cards, calls a solver, or runs while a
hand is in play: it reads stored hands after the fact.

Each rule in :data:`RULES` has a stable id, a version, a unit, an inclusive
threshold and the facts it needs. A hand that lacks a needed fact (no big
blind, no profit, an all-in EV that was never priced) is **not** a match and is
not a zero: it is counted in the result's coverage as excluded, with the reason,
so "no data" and "no match" can be told apart.

The same data, rule versions, thresholds and scope give the same hand ids in the
same order (ascending id), whatever order rows come back in. A hand that several
rules pick appears once and keeps every reason. Candidates live apart from the
user's bookmarks: building a collection writes nothing, a rebuild never touches a
note, tag or review status, and :func:`promote` is the only step that bookmarks
anything, and only the hands the user names.
"""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Final

from fpdb_3_legacy.hand_bookmarks import BookmarkError, HandBookmarkRepository

#: The shape of a frozen snapshot file; a newer one is refused, not half-read.
SNAPSHOT_SCHEMA_VERSION: Final = 1

#: Rows read from the database at a time, so a cancel is honoured between chunks.
CHUNK_SIZE: Final = 5000

EXCLUDED_NO_BLIND: Final = "no_big_blind"
EXCLUDED_NO_PROFIT: Final = "no_profit"
EXCLUDED_EV_NOT_PRICED: Final = "all_in_ev_not_priced"


@dataclass(frozen=True)
class Rule:  # pylint: disable=too-many-instance-attributes  # a record of facts
    """One explainable selection rule."""

    id: str
    version: int
    title: str
    description: str
    unit: str
    default_threshold: int
    #: What a hand needs for the rule to be evaluated at all.
    requires: tuple[str, ...]
    #: The check, on integer money amounts (minor units) and the big blind.
    evaluate: Callable[[Mapping[str, Any], int], tuple[bool, float] | str]


def _big_pot(row: Mapping[str, Any], threshold: int) -> tuple[bool, float] | str:
    pot, blind = row["final_pot"], row["big_blind"]
    if pot is None:
        return EXCLUDED_NO_PROFIT
    return pot >= threshold * blind, pot / blind


def _big_loss(row: Mapping[str, Any], threshold: int) -> tuple[bool, float] | str:
    profit, blind = row["total_profit"], row["big_blind"]
    if profit is None:
        return EXCLUDED_NO_PROFIT
    return -profit >= threshold * blind, profit / blind


def _ev_gap(row: Mapping[str, Any], threshold: int) -> tuple[bool, float] | str:
    profit, ev, blind = row["total_profit"], row["all_in_ev"], row["big_blind"]
    if profit is None:
        return EXCLUDED_NO_PROFIT
    if not row["ev_calculated"] or ev is None:
        return EXCLUDED_EV_NOT_PRICED
    gap = abs(float(ev) - profit)
    return gap >= threshold * blind, gap / blind


RULES: Final[dict[str, Rule]] = {
    rule.id: rule
    for rule in (
        Rule(
            "big_pot_bb",
            1,
            "Big pot",
            "The final pot was at least this many big blinds.",
            "big blinds",
            100,
            ("final_pot", "big_blind"),
            _big_pot,
        ),
        Rule(
            "big_loss_bb",
            1,
            "Big loss",
            "The hero lost at least this many big blinds in the hand. A big loss is a candidate to look at, not a mistake.",
            "big blinds",
            50,
            ("total_profit", "big_blind"),
            _big_loss,
        ),
        Rule(
            "ev_gap_bb",
            1,
            "Result far from all-in EV",
            "Where the all-in EV was priced, the realized result differs from it by at least this many big blinds, "
            "either way. All-in EV is not decision EV, so this says luck ran far from average, not that a play was wrong.",
            "big blinds",
            20,
            ("total_profit", "all_in_ev", "big_blind"),
            _ev_gap,
        ),
    )
}


@dataclass(frozen=True)
class RuleSelection:
    """A rule as chosen: which, and at what threshold."""

    rule_id: str
    threshold: int | None = None

    def resolved(self) -> tuple[Rule, int]:
        rule = RULES.get(self.rule_id)
        if rule is None:
            raise ValueError(f"Unknown rule {self.rule_id!r}; known rules: {sorted(RULES)}")
        threshold = rule.default_threshold if self.threshold is None else self.threshold
        if isinstance(threshold, bool) or not isinstance(threshold, int) or threshold <= 0:
            raise ValueError(f"The threshold of {rule.id} must be a positive whole number of {rule.unit}")
        return rule, threshold


@dataclass(frozen=True)
class Scope:
    """Whose hands and which: the hero's player ids, and an optional date and game-type window."""

    hero_player_ids: tuple[int, ...]
    date_from: str | None = None
    date_to: str | None = None
    tournament: bool | None = None  # None: cash and tournaments

    def __post_init__(self) -> None:
        if not self.hero_player_ids or any(
            isinstance(i, bool) or not isinstance(i, int) or i <= 0 for i in self.hero_player_ids
        ):
            raise ValueError("A collection needs the hero's player ids")


@dataclass(frozen=True)
class Reason:
    """Why one rule picked one hand: the observed value against the threshold."""

    rule_id: str
    rule_version: int
    observed: float
    threshold: int
    unit: str


@dataclass(frozen=True)
class Coverage:
    """What was looked at and what could not be: absent data is reported, never counted as a match or a zero."""

    hands_in_scope: int
    evaluated: Mapping[str, int]
    excluded: Mapping[str, Mapping[str, int]]  # rule id -> reason -> hands


@dataclass(frozen=True)
class Collection:
    """The candidates of a set of rules over a scope."""

    rules: tuple[tuple[str, int, int], ...]  # (rule id, version, threshold)
    scope: Scope
    hand_ids: tuple[int, ...]
    reasons: Mapping[int, tuple[Reason, ...]]
    coverage: Coverage
    complete: bool = True  # False when a cancel stopped the read early: it is not a full answer


# Fixed statements: the only substitutions are the driver's placeholder, the
# count of placeholders and the constant clauses below, never a caller's value.
_ROWS_SQL = (
    "SELECT h.id, hp.totalProfit, hp.allInEV, hp.allInEVCalculated, h.finalPot, gt.bigBlind "
    "FROM HandsPlayers hp "
    "INNER JOIN Hands h ON h.id = hp.handId "
    "INNER JOIN Gametypes gt ON gt.id = h.gametypeId "
    "WHERE hp.playerId IN (@IDS)@FROM@TO@KIND ORDER BY h.id"
)
_FROM_CLAUSE = " AND h.startTime >= @PH"
_TO_CLAUSE = " AND h.startTime <= @PH"
_KIND_CLAUSES: Final[dict[bool | None, str]] = {
    None: "",
    True: " AND h.tourneyId IS NOT NULL",
    False: " AND h.tourneyId IS NULL",
}


def _rows_query(scope: Scope, placeholder: str) -> tuple[str, tuple[Any, ...]]:
    """The statement reading the scope's rows, with its bound parameters."""
    params: list[Any] = list(scope.hero_player_ids)
    if scope.date_from is not None:
        params.append(scope.date_from)
    if scope.date_to is not None:
        params.append(scope.date_to)
    statement = (
        _ROWS_SQL.replace("@IDS", ", ".join(["@PH"] * len(scope.hero_player_ids)))
        .replace("@FROM", "" if scope.date_from is None else _FROM_CLAUSE)
        .replace("@TO", "" if scope.date_to is None else _TO_CLAUSE)
        .replace("@KIND", _KIND_CLAUSES[scope.tournament])
        .replace("@PH", placeholder)
    )
    return statement, tuple(params)


def _read_rows(db: Any, scope: Scope, should_cancel: Callable[[], bool] | None) -> Iterable[list[dict[str, Any]]]:
    statement, params = _rows_query(scope, db.sql.query["placeholder"])
    cursor = db.get_cursor()
    cursor.execute(statement, params)
    while True:
        if should_cancel is not None and should_cancel():
            return
        chunk = cursor.fetchmany(CHUNK_SIZE)
        if not chunk:
            return
        yield [
            {
                "hand_id": int(r[0]),
                "total_profit": None if r[1] is None else int(r[1]),
                "all_in_ev": r[2],
                "ev_calculated": bool(r[3]),
                "final_pot": None if r[4] is None else int(r[4]),
                "big_blind": None if r[5] is None else int(r[5]),
            }
            for r in chunk
        ]


def build_collection(
    db: Any,
    selections: Sequence[RuleSelection],
    scope: Scope,
    *,
    should_cancel: Callable[[], bool] | None = None,
) -> Collection:
    """Evaluate ``selections`` over ``scope``; read-only, deterministic, cancellable.

    A cancelled build returns what it had with ``complete=False``: callers keep
    their previous valid collection rather than show a partial one as current.
    """
    if not selections:
        raise ValueError("Choose at least one rule")
    resolved = [selection.resolved() for selection in selections]
    if len({rule.id for rule, _t in resolved}) != len(resolved):
        raise ValueError("A rule can be chosen once")
    reasons: dict[int, list[Reason]] = {}
    evaluated: Counter[str] = Counter()
    excluded: dict[str, Counter[str]] = {rule.id: Counter() for rule, _t in resolved}
    seen: set[int] = set()
    complete = True
    try:
        for chunk in _read_rows(db, scope, should_cancel):
            for row in chunk:
                _evaluate_row(row, resolved, reasons, evaluated, excluded, seen)
    finally:
        db.rollback()
    if should_cancel is not None and should_cancel():
        complete = False
    return Collection(
        rules=tuple((rule.id, rule.version, threshold) for rule, threshold in resolved),
        scope=scope,
        hand_ids=tuple(sorted(reasons)),
        reasons={hand: tuple(found) for hand, found in sorted(reasons.items())},
        coverage=Coverage(
            hands_in_scope=len(seen),
            evaluated=dict(evaluated),
            excluded={rule_id: dict(counts) for rule_id, counts in excluded.items()},
        ),
        complete=complete,
    )


def _evaluate_row(
    row: Mapping[str, Any],
    resolved: Sequence[tuple[Rule, int]],
    reasons: dict[int, list[Reason]],
    evaluated: Counter[str],
    excluded: dict[str, Counter[str]],
    seen: set[int],
) -> None:
    hand_id = row["hand_id"]
    seen.add(hand_id)
    blind = row["big_blind"]
    for rule, threshold in resolved:
        if blind is None or blind <= 0:
            excluded[rule.id][EXCLUDED_NO_BLIND] += 1
            continue
        outcome = rule.evaluate(row, threshold)
        if isinstance(outcome, str):
            excluded[rule.id][outcome] += 1
            continue
        evaluated[rule.id] += 1
        matched, observed = outcome
        if matched:
            found = reasons.setdefault(hand_id, [])
            if all(r.rule_id != rule.id for r in found):  # one reason per rule, even if the hand has several rows
                found.append(Reason(rule.id, rule.version, round(observed, 4), threshold, rule.unit))


# -- frozen snapshots and promotion --------------------------------------------


def freeze(collection: Collection, *, dismissed: Iterable[int] = ()) -> str:
    """A frozen snapshot as JSON: the rules, scope, hands and reasons as they were, plus what was dismissed.

    A live collection is rebuilt on demand and changes as hands are imported; a
    snapshot never does. Neither holds a note, tag or review status.
    """
    return json.dumps(
        {
            "schema": SNAPSHOT_SCHEMA_VERSION,
            "rules": [list(rule) for rule in collection.rules],
            "scope": {
                "hero_player_ids": list(collection.scope.hero_player_ids),
                "date_from": collection.scope.date_from,
                "date_to": collection.scope.date_to,
                "tournament": collection.scope.tournament,
            },
            "hands": [
                {
                    "hand_id": hand,
                    "reasons": [
                        [r.rule_id, r.rule_version, r.observed, r.threshold, r.unit] for r in collection.reasons[hand]
                    ],
                }
                for hand in collection.hand_ids
            ],
            "dismissed": sorted({int(d) for d in dismissed}),
        },
        sort_keys=True,
        ensure_ascii=False,
    )


def thaw(text: str) -> dict[str, Any]:
    """Read a snapshot back; a malformed or newer one is refused with a clear error."""
    try:
        data = json.loads(text)
    except ValueError as exc:
        raise ValueError("The snapshot is not valid JSON") from exc
    if not isinstance(data, dict) or data.get("schema") != SNAPSHOT_SCHEMA_VERSION:
        raise ValueError(f"Unsupported snapshot (expected schema {SNAPSHOT_SCHEMA_VERSION})")
    for key in ("rules", "scope", "hands", "dismissed"):
        if key not in data:
            raise ValueError(f"The snapshot has no {key!r}")
    return data


def candidates(collection: Collection, dismissed: Iterable[int] = ()) -> tuple[int, ...]:
    """The hands still to look at: the collection minus what the user dismissed."""
    skip = {int(d) for d in dismissed}
    return tuple(h for h in collection.hand_ids if h not in skip)


@dataclass
class PromotionReport:
    promoted: list[int] = field(default_factory=list)
    already_marked: list[int] = field(default_factory=list)
    failed: dict[int, str] = field(default_factory=dict)


def promote(repo: HandBookmarkRepository, collection: Collection, hand_ids: Iterable[int]) -> PromotionReport:
    """Bookmark the hands the user chose from the collection; never anything else.

    A hand outside the collection is refused. An existing bookmark is left exactly
    as it is, with its note, tags and status.
    """
    report = PromotionReport()
    allowed = set(collection.hand_ids)
    for hand_id in dict.fromkeys(int(h) for h in hand_ids):
        if hand_id not in allowed:
            report.failed[hand_id] = "not a candidate of this collection"
            continue
        try:
            if repo.is_marked(hand_id):
                report.already_marked.append(hand_id)
                continue
            repo.mark(hand_id, source="rule")
            report.promoted.append(hand_id)
        except BookmarkError as exc:
            report.failed[hand_id] = str(exc)
        except Exception:  # noqa: BLE001 - one hand's failure is reported, the others go on
            report.failed[hand_id] = "the change was not saved"
    return report
