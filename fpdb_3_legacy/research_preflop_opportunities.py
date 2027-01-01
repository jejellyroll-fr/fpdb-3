"""Exact observed preflop opportunities for offline study, with coverage counts (#1280).

An explicitly selected population of completed hero decisions, exported for a
student measuring opportunity counts across a defined sample. Everything here
reuses contracts that already exist:

- the **pinned v1 review contract** (#1279/#1309): each qualifying decision
  carries the payload :func:`build_hand_review` produces for that hand at that
  ``selected_decision`` -- byte-stable, and testable against the pinned
  fixtures in ``tests/fixtures/hand_review_contract/``;
- the **situation model's words** (:mod:`hand_review_spots`): the spot
  predicates read ``pot_type``/``aggressor`` through the same functions the
  whole-hand document uses -- no second analytics engine;
- the **#1061 export family**: a versioned schema, a canonical manifest with a
  content hash, opt-in disclosures with the safe configuration as the default,
  deterministic bytes, local only, no network.

No solver nodes, no EVs, no range assumptions, no automatic annotation writes.
The multi-decision-per-hand representation lives in this module's own
versioned document -- the pinned v1 contract itself is not changed (option A;
an additive v1.1 extension would be a separate, red-first proposal).
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Any, Final, NoReturn

from fpdb_3_legacy import __version__ as FPDB_VERSION

from .analytics_query import (
    Query,
    _backend_name,
    _identity_pairs,
    _placeholder,
    compile_hand_ids,
    for_database,
    run_hand_ids,
)
from .hand_review_payload import HandReview, HandReviewError, build_hand_review
from .hand_review_spots import _aggressor, _pot_type
from .research_export_manifest import content_hash

#: The export's own schema, in the #1061 family -- not a kind under
#: fpdb-3.research-export, whose aggregate kinds this row-level document is not.
SCHEMA_ID: Final = "fpdb-3.preflop-opportunities"
SCHEMA_VERSION: Final = 1
KIND: Final = "observed_preflop_opportunities"
GENERATOR_NAME: Final = "fpdb-3 research_preflop_opportunities"

DOCUMENT_FILE: Final = "opportunities.json"
MANIFEST_FILE: Final = "manifest.json"

#: The starting spots (#1280): PLO4 cash 6-max, in the situation model's words.
BU_UNOPENED: Final = "bu_unopened"
BU_FACING_LIMPERS: Final = "bu_facing_limpers"
BB_VS_BU_OPEN: Final = "bb_vs_bu_open"
SPOTS: Final = (BU_UNOPENED, BU_FACING_LIMPERS, BB_VS_BU_OPEN)


def _bu_unopened(actions: Sequence[Any], index: int) -> bool:
    """Folded to the button: no call and no raise before the decision."""
    return actions[index].position == "BU" and _pot_type(actions, index) == "unopened"


def _bu_facing_limpers(actions: Sequence[Any], index: int) -> bool:
    """The button faces at least one limper and no raise."""
    return actions[index].position == "BU" and _pot_type(actions, index) == "limped"


def _bb_vs_bu_open(actions: Sequence[Any], index: int) -> bool:
    """The big blind faces the button's open, single-raised pot."""
    return (
        actions[index].position == "BB"
        and _pot_type(actions, index) == "single_raised"
        and _aggressor(actions, index) == "BU"
    )


#: The spot registry: word -> predicate over (actions, index). Extensible by
#: design -- a new spot is a new entry, negotiated against the pinned contract
#: rather than an informal shape change.
SPOT_PREDICATES: Final[dict[str, Callable[[Sequence[Any], int], bool]]] = {
    BU_UNOPENED: _bu_unopened,
    BU_FACING_LIMPERS: _bu_facing_limpers,
    BB_VS_BU_OPEN: _bb_vs_bu_open,
}


def classify_decision(actions: Sequence[Any], index: int, spots: Sequence[str] = SPOTS) -> str | None:
    """The requested spot of the decision at *index*, or None when none matches.

    *actions* is any sequence whose items carry ``.kind``/``.position``/
    ``.is_hero``/``.index``: the builder's ``ReviewAction``, or the same shape
    reconstructed from a pinned v1 payload -- so the #1309 fixtures test these
    predicates directly, with no database.
    """
    action = actions[index]
    if not action.is_hero:
        return None
    for spot in spots:
        predicate = SPOT_PREDICATES.get(spot)
        if predicate is None:
            raise ValueError(f"unknown spot {spot!r}; known: {sorted(SPOT_PREDICATES)}")
        if predicate(actions, index):
            return spot
    return None


@dataclass(frozen=True)
class OpportunityScope:
    """Which reviewed hands the starting spots apply to (#1280 starts with PLO4 cash 6-max).

    ``game`` is the builder's game word -- ``PLO`` means PLO4 high; PLO5 and
    PLO8 are their own words and stay out of the starting scope.
    """

    game: str = "PLO"
    table_size: int = 6
    game_type: str = "ring"  # cash; "tour" is a tournament

    def exclusion_reason(self, payload: Mapping[str, Any]) -> str | None:
        """Why a reviewed hand is out of this scope, or None when it is in."""
        if payload.get("game") != self.game:
            return "out_of_scope_game"
        if payload.get("game_type") != self.game_type:
            return "out_of_scope_format"
        if payload.get("table_size") != self.table_size:
            return "out_of_scope_table_size"
        return None


DEFAULT_SCOPE: Final = OpportunityScope()


@dataclass(frozen=True)
class CoverageCounts:
    """What the selection saw, stated next to what it exported (#1280).

    ``exclusions`` counts hands for hand-level reasons (builder refusal codes,
    out-of-scope, duplicates) and decisions for ``spot_not_matched``; the
    document says which is which in ``limitations``.
    """

    candidate_hands: int
    eligible_hands: int
    eligible_decisions: int
    exported_decisions: int
    exclusions: tuple[tuple[str, int], ...]
    unavailable: int

    def as_dict(self) -> dict[str, Any]:
        return {
            "candidate_hands": self.candidate_hands,
            "eligible_hands": self.eligible_hands,
            "eligible_decisions": self.eligible_decisions,
            "exported_decisions": self.exported_decisions,
            "exclusions": dict(self.exclusions),
            "unavailable": self.unavailable,
        }


@dataclass(frozen=True)
class OpportunityDecision:
    """One qualifying decision: the exact source hand and the exact hero action index."""

    hand_id: int
    action_index: int
    spot: str


@dataclass(frozen=True)
class OpportunitySelection:
    """The qualifying decisions of one filtered population, with their coverage."""

    decisions: tuple[OpportunityDecision, ...]
    reviews: Mapping[int, HandReview]
    coverage: CoverageCounts
    filters: Mapping[str, Any]
    spots: tuple[str, ...]
    scope: OpportunityScope
    hero: str | None
    read_diagnostics: Mapping[str, Any] = field(default_factory=dict, compare=False)


@dataclass(frozen=True)
class OpportunityPage:
    """A bounded candidate page, with a cursor even when no decisions matched."""

    selection: OpportunitySelection
    next_after: int | None


class OpportunitySelectionCancelled(RuntimeError):
    """The read was cancelled before a partial selection could be returned."""


def _check_cancelled(cancelled: Callable[[], bool]) -> None:
    if cancelled():
        raise OpportunitySelectionCancelled()


@dataclass
class _Tally:
    """The mutable counters one selection accumulates, handed to each helper."""

    eligible_hands: int = 0
    eligible_decisions: int = 0
    unavailable: int = 0
    exclusions: dict[str, int] = field(default_factory=dict)

    def exclude(self, reason: str) -> None:
        self.exclusions[reason] = self.exclusions.get(reason, 0) + 1


def _default_loader(db: Any) -> Callable[[int], Any]:
    """The default hand loader: read the hand back from the database."""
    from .Hand import hand_factory  # heavy import, only on the default path

    config = getattr(db, "config", None)

    def load(hand_id: int) -> Any:
        return hand_factory(hand_id, config, db)

    return load


def _opportunity_loader(db: Any, hand_ids: Sequence[int], scope: OpportunityScope,
                        use_batch: bool) -> Callable[[int], Any]:
    from .research_hand_batch import MIN_BATCH_HANDS, BatchHandLoader

    if use_batch and scope == DEFAULT_SCOPE and len(hand_ids) >= MIN_BATCH_HANDS:
        return BatchHandLoader(
            db, hand_ids, allowed_variants=frozenset({"omahahi"}), required_limit_type="pl",
            required_game_type="ring", required_table_size=6,
        )
    return _default_loader(db)


def _load_hand(load_hand: Callable[[int], Any], hand_id: int, tally: _Tally) -> Any | None:
    """Load one candidate hand; a hand that cannot be read is unavailable."""
    try:
        hand = load_hand(hand_id)
    except Exception:  # a hand that cannot be loaded is unavailable, not absent
        tally.unavailable += 1
        return None
    if hand is None:
        tally.unavailable += 1
        return None
    return hand


def _review_hand(hand: Any, hand_id: int, hero: str | None, tally: _Tally) -> HandReview | None:
    """Review one hand with the pinned builder; a refusal is counted by its code."""
    try:
        return build_hand_review(hand, hero=hero, fpdb_hand_id=hand_id)
    except HandReviewError as exc:
        tally.exclude(exc.code)
        return None


def _check_spots(spots: Sequence[str]) -> None:
    """Refuse an unknown spot before any query runs."""
    unknown = sorted(set(spots) - set(SPOT_PREDICATES))
    if unknown:
        raise ValueError(f"unknown spots {unknown}; known: {sorted(SPOT_PREDICATES)}")


def select_opportunities(
    db: Any,
    filters: Mapping[str, Any],
    *,
    spots: Sequence[str] = SPOTS,
    scope: OpportunityScope = DEFAULT_SCOPE,
    load_hand: Callable[[int], Any] | None = None,
    hero: str | None = None,
    use_batch: bool = True,
    cancelled: Callable[[], bool] = lambda: False,
) -> OpportunitySelection:
    """The qualifying decisions of the population the filters name.

    Candidate hands come from the engine's own drill-down query -- the same
    compiled filters the Study Explorer runs, distinct and ordered -- so the
    selection's population is the dashboard's population by construction. Each
    candidate is reviewed with the pinned v1 builder; refusals, out-of-scope
    hands and unmatched decisions are counted, never silently dropped.
    """
    _check_spots(spots)
    _check_cancelled(cancelled)
    hand_ids = tuple(run_hand_ids(db, Query(metric="opportunities", filters=dict(filters))))
    _check_cancelled(cancelled)
    return _select_opportunity_ids(db, filters, hand_ids, spots, scope, load_hand, hero, use_batch, cancelled)


def _candidate_page(db: Any, filters: Mapping[str, Any], after: int, limit: int) -> tuple[tuple[int, ...], bool]:
    placeholder = _placeholder(db)
    query = Query(metric="opportunities", filters=dict(filters))
    compiled = for_database(db, compile_hand_ids(query, placeholder, _backend_name(db)))
    # The inner query is generated by the shared analytics compiler. Values
    # and cursor bounds remain bound parameters on every supported backend.
    sql = (
        f"SELECT handId FROM ({compiled.sql}) AS candidates WHERE handId > {placeholder} "  # nosec B608
        f"ORDER BY handId LIMIT {placeholder}"
    )
    cursor = db.get_cursor()
    try:
        cursor.execute(sql, (*compiled.params, after, limit + 1))  # nosec B608  # nosemgrep
        ids = tuple(int(row[0]) for row in cursor.fetchall())
    finally:
        cursor.close()
    return ids[:limit], len(ids) > limit


def select_opportunity_page(
    db: Any, filters: Mapping[str, Any], *, after: int = 0, limit: int = 100,
    spots: Sequence[str] = SPOTS, scope: OpportunityScope = DEFAULT_SCOPE,
    load_hand: Callable[[int], Any] | None = None, hero: str | None = None,
    use_batch: bool = True, cancelled: Callable[[], bool] = lambda: False,
) -> OpportunityPage:
    """Read at most 500 candidate hands, using an exclusive hand-id cursor.

    Counts describe this page only. A cursor advances past candidates even
    when all are excluded. Separate calls observe the database as it exists
    at each read; callers requiring a stable population must hold a snapshot.
    """
    if not isinstance(after, int) or isinstance(after, bool):
        raise ValueError("invalid opportunity page cursor or limit")
    if not isinstance(limit, int) or isinstance(limit, bool):
        raise ValueError("invalid opportunity page cursor or limit")
    if after < 0 or not 1 <= limit <= 500:
        raise ValueError("invalid opportunity page cursor or limit")
    _check_spots(spots)
    _check_cancelled(cancelled)
    ids, more = _candidate_page(db, filters, after, limit)
    selection = _select_opportunity_ids(db, filters, ids, spots, scope, load_hand, hero, use_batch, cancelled)
    _check_cancelled(cancelled)
    return OpportunityPage(selection, ids[-1] if more else None)


def _select_opportunity_ids(
    db: Any, filters: Mapping[str, Any], hand_ids: Sequence[int], spots: Sequence[str], scope: OpportunityScope,
    load_hand: Callable[[int], Any] | None, hero: str | None, use_batch: bool,
    cancelled: Callable[[], bool] = lambda: False,
) -> OpportunitySelection:
    from .research_hand_batch import BatchHandLoader

    if load_hand is None:
        load_hand = _opportunity_loader(db, hand_ids, scope, use_batch)
    tally = _Tally()
    decisions: list[OpportunityDecision] = []
    reviews: dict[int, HandReview] = {}
    seen: set[int] = set()
    for hand_id in hand_ids:
        _check_cancelled(cancelled)
        if hand_id in seen:
            tally.exclude("duplicate_hand")
            continue
        seen.add(hand_id)
        hand = _load_hand(load_hand, hand_id, tally)
        if hand is None:
            continue
        review = _review_hand(hand, hand_id, hero, tally)
        if review is None:
            continue
        reason = scope.exclusion_reason(review.to_payload())
        if reason is not None:
            tally.exclude(reason)
            continue
        tally.eligible_hands += 1
        reviews[hand_id] = review
        for action in review.actions:
            if not action.is_hero:
                continue
            tally.eligible_decisions += 1
            spot = classify_decision(review.actions, action.index, spots)
            if spot is None:
                tally.exclude("spot_not_matched")
                continue
            decisions.append(OpportunityDecision(hand_id=hand_id, action_index=action.index, spot=spot))
    coverage = CoverageCounts(
        candidate_hands=len(hand_ids),
        eligible_hands=tally.eligible_hands,
        eligible_decisions=tally.eligible_decisions,
        exported_decisions=len(decisions),
        exclusions=tuple(sorted(tally.exclusions.items())),
        unavailable=tally.unavailable,
    )
    return OpportunitySelection(
        decisions=tuple(decisions),
        reviews=reviews,
        coverage=coverage,
        filters=dict(filters),
        spots=tuple(spots),
        scope=scope,
        hero=hero,
        read_diagnostics=(
            {
                "batch_queries": dict(load_hand.read_counts),
                "fallbacks": [
                    {"operation": operation, "reason": reason, "count": count}
                    for (operation, reason), count in sorted(load_hand.fallback_counts.items())
                ],
            } if isinstance(load_hand, BatchHandLoader) else {}
        ),
    )


@dataclass(frozen=True)
class OpportunityExportConfig:
    """What the export may disclose; the safe configuration is the default (#1061 family)."""

    #: Player names stay out unless explicitly permitted.
    include_hero_name: bool = False
    #: Room, table and event identifiers stay out unless explicitly permitted.
    include_room: bool = False
    #: Site hand numbers stay out unless explicitly permitted.
    include_site_hand_no: bool = False
    #: Timestamps are coarsened to the date unless explicitly permitted.
    include_exact_times: bool = False
    #: The hero's own hole cards ride along in a local opt-in export (approved
    #: for #1280); the disclosure is stated in the document and the manifest.
    include_hero_cards: bool = True

    def as_dict(self) -> dict[str, Any]:
        """The config as data, echoed in the document and the manifest."""
        return {
            "include_hero_name": self.include_hero_name,
            "include_room": self.include_room,
            "include_site_hand_no": self.include_site_hand_no,
            "include_exact_times": self.include_exact_times,
            "include_hero_cards": self.include_hero_cards,
        }


def _redact_payload(
    payload: Mapping[str, Any], config: OpportunityExportConfig
) -> tuple[dict[str, Any], list[dict[str, str]]]:
    """The v1 payload with the config's disclosures applied, and the redactions made."""
    redacted = dict(payload)
    redactions: list[dict[str, str]] = []

    def drop(key: str, reason: str) -> None:
        if key in redacted:
            del redacted[key]
            redactions.append({"field": key, "reason": reason})

    if not config.include_hero_name:
        drop("hero_name", "player names stay out of the export by default")
    if not config.include_room:
        drop("site", "room names stay out of the export by default")
        drop("table", "table names stay out of the export by default")
        drop("tournament", "event identifiers stay out of the export by default")
    if not config.include_site_hand_no:
        drop("site_hand_no", "site hand numbers stay out of the export by default")
    if not config.include_hero_cards:
        drop("hero_cards", "hole cards are opt-in")
    played_at = redacted.get("played_at")
    if not config.include_exact_times and isinstance(played_at, str) and len(played_at) > 10:
        redacted["played_at"] = played_at[:10]
        redactions.append({"field": "played_at", "reason": "timestamps are coarsened to the date by default"})
    return redacted, redactions


_REDACTED: Final = "<redacted>"

_IDENTIFYING_FILTER_KEYS: Final = {
    "player": "include_hero_name",
    "players": "include_hero_name",
    "hero": "include_hero_name",
    "name": "include_hero_name",
    "site": "include_room",
    "table": "include_room",
    # H.tourneyId is the room's own event identifier, not an internal id.
    "tournament_id": "include_room",
}

#: Filters whose values are start-time bounds: the echo coarsens them to the
#: date unless include_exact_times, exactly like the payload's played_at.
_TIME_BOUND_FILTER_KEYS: Final = frozenset({"date_from", "date_to", "hand_before"})

_IDENTITY_REDACTION: Final = {
    "field": "filters.identity",
    "reason": "linked site/player identities stay out of the export by default",
}


def _redact_identity_filter(value: Any, config: OpportunityExportConfig) -> tuple[Any, list[dict[str, str]]]:
    """A linked (site, alias) identity, redacted per component in every supported shape.

    The site component answers to include_room and the alias to
    include_hero_name; with both denied the whole value is withheld. Every
    representation the engine accepts -- a {site: alias} mapping, ``"Site:alias"``
    strings (listed or bare) and (site, alias) pairs -- is handled, and an
    unparseable value fails closed: it never echoes.
    """
    site_ok = config.include_room
    alias_ok = config.include_hero_name
    if site_ok and alias_ok:
        return value, []
    try:
        pairs = _identity_pairs(value)
    except ValueError:
        pairs = None
    if pairs is None or (pairs and not site_ok and not alias_ok):
        # Unparseable, or fully denied: the whole value is withheld.
        return _REDACTED, [dict(_IDENTITY_REDACTION)]
    if not pairs:
        return value, []
    redactions: list[dict[str, str]] = []
    if not site_ok:
        redactions.append(
            {"field": "filters.identity[].site", "reason": "room names stay out of the export by default"}
        )
    if not alias_ok:
        redactions.append(
            {"field": "filters.identity[].alias", "reason": "player names stay out of the export by default"}
        )
    hidden = [(site if site_ok else _REDACTED, alias if alias_ok else _REDACTED) for site, alias in pairs]
    if isinstance(value, Mapping):
        echoed: Any = dict(hidden)
    elif isinstance(value, str):
        site, alias = hidden[0]
        echoed = f"{site}:{alias}"
    else:
        entries = value if isinstance(value, (list, tuple)) else [value]
        echoed = [
            f"{site}:{alias}" if isinstance(entry, str) else [site, alias]
            for entry, (site, alias) in zip(entries, hidden)
        ]
    return echoed, redactions


def _echo_time_bound(value: Any, include_exact_times: bool) -> tuple[Any, bool]:
    """A start-time bound as echoed data: JSON-safe ISO strings, coarsened by default.

    Returns the echoed value and whether time information was withheld.
    """
    if isinstance(value, datetime):
        if include_exact_times:
            return value.isoformat(), False
        withheld = (value.hour, value.minute, value.second, value.microsecond) != (0, 0, 0, 0)
        return value.date().isoformat(), withheld
    if isinstance(value, date):
        return value.isoformat(), False
    if isinstance(value, str) and not include_exact_times and len(value) > 10 and value[10] in ("T", " "):
        return value[:10], True
    return value, False


def _redact_filters(
    filters: Mapping[str, Any], config: OpportunityExportConfig
) -> tuple[dict[str, Any], list[dict[str, str]]]:
    """The selection's filters as echoed data, with identifying values redacted.

    Every supported filter was audited against ``analytics_query.FILTERS``:
    linked identities (player, players, identity, site, tournament_id) answer
    to their disclosure permission, start-time bounds are coarsened to the
    date unless include_exact_times, and internal ids (hand_id, session) stay
    echoable -- the document's limitations declare them preserved for local
    traceability back to the database.
    """
    echoed: dict[str, Any] = {}
    redactions: list[dict[str, str]] = []
    for key, value in filters.items():
        made: list[dict[str, str]] = []
        if key == "identity":
            echoed_value, made = _redact_identity_filter(value, config)
        elif key in _TIME_BOUND_FILTER_KEYS:
            echoed_value, withheld = _echo_time_bound(value, config.include_exact_times)
            if withheld:
                made = [{"field": f"filters.{key}", "reason": "timestamps are coarsened to the date by default"}]
        else:
            permission = _IDENTIFYING_FILTER_KEYS.get(key)
            if permission is not None and not getattr(config, permission):
                echoed_value = _REDACTED
                made = [
                    {"field": f"filters.{key}", "reason": "identifying filter values stay out of the export by default"}
                ]
            else:
                echoed_value = value
        echoed[key] = echoed_value
        redactions.extend(made)
    return echoed, redactions


#: Stated in every document, next to the numbers they qualify.
LIMITATIONS: Final = (
    "Descriptive only: these are observed decisions, not solver advice; no solver nodes, EVs or range assumptions are exported.",
    "Exact source hand ids and hero action indices are preserved for local traceability back to the database.",
    "Player names, room and table names, site hand numbers and exact timestamps are redacted by default; every redaction is listed in the document.",
    "The hero's hole cards are included by default (config include_hero_cards): the user's own cards in a local, opt-in export.",
    "Only the requested spots are exported; hero decisions matching no requested spot are counted under coverage.exclusions, never silently included.",
    "coverage.exclusions counts hands for hand-level reasons (builder refusal codes, out-of-scope, duplicates) and decisions for spot_not_matched.",
    "selection_method is all_eligible: favorites and manually selected subsets are not distinguished until #981 lands.",
    "Local only: the export is written where the caller chooses, after the preview; nothing is uploaded and nothing calls a network.",
)


def build_opportunities_export(
    db: Any,
    filters: Mapping[str, Any],
    *,
    config: OpportunityExportConfig | None = None,
    spots: Sequence[str] = SPOTS,
    scope: OpportunityScope = DEFAULT_SCOPE,
    load_hand: Callable[[int], Any] | None = None,
    hero: str | None = None,
    use_batch: bool = True,
    cancelled: Callable[[], bool] = lambda: False,
) -> OpportunitiesExport:
    """The versioned export of one filtered population's qualifying decisions.

    The preview is available before anything is written; writing is the explicit
    opt-in step, and not calling it is the cancellation.
    """
    config = config or OpportunityExportConfig()
    selection = select_opportunities(
        db, filters, spots=spots, scope=scope, load_hand=load_hand, hero=hero, use_batch=use_batch,
        cancelled=cancelled,
    )
    echoed_filters, filter_redactions = _redact_filters(selection.filters, config)
    decisions_doc: list[dict[str, Any]] = []
    redactions: list[dict[str, str]] = list(filter_redactions)
    if hero is not None and not config.include_hero_name:
        redactions.append({"field": "selection.hero", "reason": "player names stay out of the export by default"})
    for decision in selection.decisions:
        _check_cancelled(cancelled)
        review = selection.reviews[decision.hand_id]
        payload = review.with_selected_decision(decision.action_index).to_payload()
        redacted, made = _redact_payload(payload, config)
        redactions.extend(made)
        decisions_doc.append(
            {
                "hand_id": decision.hand_id,
                "action_index": decision.action_index,
                "spot": decision.spot,
                "review": redacted,
            }
        )
    _check_cancelled(cancelled)
    unique_redactions = sorted({(r["field"], r["reason"]) for r in redactions})
    document: dict[str, Any] = {
        "schema": SCHEMA_ID,
        "schema_version": SCHEMA_VERSION,
        "kind": KIND,
        "generator": {"name": GENERATOR_NAME, "version": FPDB_VERSION},
        "selection": {
            "method": "all_eligible",
            "spots": list(selection.spots),
            "scope": {"game": scope.game, "table_size": scope.table_size, "game_type": scope.game_type},
            "filters": echoed_filters,
            "hero": hero if config.include_hero_name else ("<redacted>" if hero else None),
        },
        "coverage": selection.coverage.as_dict(),
        "decisions": decisions_doc,
        "redactions": [{"field": field, "reason": reason} for field, reason in unique_redactions],
        "limitations": list(LIMITATIONS),
        "disclosure": config.as_dict(),
    }
    manifest: dict[str, Any] = {
        "schema": SCHEMA_ID,
        "schema_version": SCHEMA_VERSION,
        "kind": KIND,
        "generator": {"name": GENERATOR_NAME, "version": FPDB_VERSION},
        "content_hash": content_hash(document),
        "selection": document["selection"],
        "coverage": document["coverage"],
        "config": config.as_dict(),
        "redactions": document["redactions"],
        "counts": {"decisions": len(decisions_doc), "hands": len(selection.reviews)},
    }
    return OpportunitiesExport(document=document, manifest=manifest)


@dataclass(frozen=True)
class OpportunitiesExport:
    """One export: the opportunities document and its manifest."""

    document: dict[str, Any]
    manifest: dict[str, Any]

    @property
    def hash(self) -> str:
        """The content hash the manifest stamps."""
        return str(self.manifest["content_hash"])

    def preview(self) -> dict[str, Any]:
        """What the user is shown before anything is written.

        The selection, the coverage counts, the redactions that will be applied,
        the disclosures in force and the limitations -- the preview is the
        consent surface; writing is the explicit step after it.
        """
        return {
            "selection": self.document["selection"],
            "coverage": self.document["coverage"],
            "redactions": self.document["redactions"],
            "disclosure": self.document["disclosure"],
            "limitations": self.document["limitations"],
            "decisions": len(self.document["decisions"]),
        }

    def write(self, directory: str | Path) -> dict[str, Path]:
        """Write the two files to a local directory, and nothing else.

        Explicit bytes -- no text-mode newline translation on any platform --
        no network, no upload, no telemetry: the directory the caller chose is
        the only place these bytes go. Cancellation is simply not calling this
        after the preview.
        """
        target = Path(directory)
        target.mkdir(parents=True, exist_ok=True)
        paths = {"document": target / DOCUMENT_FILE, "manifest": target / MANIFEST_FILE}
        for key, payload in (("document", self.document), ("manifest", self.manifest)):
            text = json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=True, default=str) + "\n"
            paths[key].write_bytes(text.encode("utf-8"))
        return paths

    def write_new(self, directory: str | Path) -> dict[str, Path]:
        """Publish to a new private directory without overwriting existing files."""
        target = Path(directory)
        target.mkdir(mode=0o700, parents=False, exist_ok=False)
        paths = {"document": target / DOCUMENT_FILE, "manifest": target / MANIFEST_FILE}
        created = []
        try:
            for key, payload in (("document", self.document), ("manifest", self.manifest)):
                data = (json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=True, default=str) + "\n").encode()
                with paths[key].open("xb") as stream:
                    created.append(paths[key])
                    stream.write(data)
        except OSError:
            for path in created:
                path.unlink(missing_ok=True)
            try:
                target.rmdir()
            except OSError:
                pass  # Do not remove anything another process added.
            raise
        return paths


_REQUIRED_SECTIONS: Final = (
    "schema",
    "schema_version",
    "kind",
    "generator",
    "selection",
    "coverage",
    "decisions",
    "redactions",
    "limitations",
    "disclosure",
)


def _check_version(document: Mapping[str, Any], fail: Callable[[str], NoReturn]) -> None:
    """The schema id, version and kind gate, refusals included."""
    if document.get("schema") != SCHEMA_ID:
        fail(f"unknown export schema {document.get('schema')!r}; expected {SCHEMA_ID!r}")
    version = document.get("schema_version")
    if not isinstance(version, int) or isinstance(version, bool):
        fail("schema_version must be an integer")
    if version > SCHEMA_VERSION:
        fail(f"export schema {version} is newer than {SCHEMA_VERSION}; upgrade fpdb-3 rather than reading it half-way")
    if version < 1:
        fail(f"schema_version must be positive, not {version}")
    if document.get("kind") != KIND:
        fail(f"unknown export kind {document.get('kind')!r}")


def _check_decisions(document: Mapping[str, Any], fail: Callable[[str], NoReturn]) -> None:
    """Every decision carries its exact source hand, action index, spot and review."""
    decisions = document["decisions"]
    if not isinstance(decisions, list):
        fail("decisions must be a list")
    for decision in decisions:
        if not isinstance(decision, Mapping):
            fail("every decision must be an object")
        for key in ("hand_id", "action_index", "spot", "review"):
            if key not in decision:
                fail(f"every decision needs {key!r}")
        for key in ("hand_id", "action_index"):
            value = decision[key]
            if not isinstance(value, int) or isinstance(value, bool):
                fail(f"decision.{key} must be an integer")
        if not isinstance(decision["spot"], str):
            fail("decision.spot must be a string")
        if not isinstance(decision["review"], Mapping):
            fail("decision.review must be an object")


def _check_coverage(document: Mapping[str, Any], fail: Callable[[str], NoReturn]) -> None:
    """The coverage counts are non-negative integers."""
    coverage = document["coverage"]
    if not isinstance(coverage, Mapping):
        fail("coverage must be an object")
    for key in ("candidate_hands", "eligible_hands", "eligible_decisions", "exported_decisions", "unavailable"):
        value = coverage.get(key)
        if not isinstance(value, int) or isinstance(value, bool) or value < 0:
            fail(f"coverage.{key} must be a non-negative integer")


def validate_opportunities_document(document: Any, *, source: str = "") -> None:
    """The structural self-check of an opportunities document.

    Refuses a document this module did not write or cannot read: the wrong
    schema id, a version newer than this module understands, a missing section.
    The independent validator in the tests checks the same document against
    :data:`OPPORTUNITIES_JSON_SCHEMA` with separate code.
    """

    def fail(message: str) -> NoReturn:
        raise ValueError(f"{message} [{source}]" if source else message)

    if not isinstance(document, Mapping):
        fail(f"an export must be an object, got {type(document).__name__}")
    _check_version(document, fail)
    for key in _REQUIRED_SECTIONS:
        if key not in document:
            fail(f"the export is missing {key!r}")
    _check_decisions(document, fail)
    _check_coverage(document, fail)


def load_opportunities(path: str | Path) -> dict[str, Any]:
    """Read an opportunities document back, refusing anything newer or unknown."""
    source = Path(path)
    document: dict[str, Any] = json.loads(source.read_text(encoding="utf-8"))
    validate_opportunities_document(document, source=str(source))
    return document


def verify_opportunities_manifest(manifest: Mapping[str, Any], document: Mapping[str, Any]) -> bool:
    """Whether a manifest's content hash matches the document it was handed with.

    The check a consumer runs before trusting an export: recompute the hash over
    the canonical document and compare. No secret, no network -- just the two
    files and this function.
    """
    claimed = manifest.get("content_hash")
    if not isinstance(claimed, str):
        return False
    return claimed == content_hash(document)


#: The shipped schema the independent test validator walks (separate code from
#: :func:`validate_opportunities_document`, so writer and checker cannot drift).
#: The version ceiling lives in ``_check_version``, as in the #1061 family.
OPPORTUNITIES_JSON_SCHEMA: Final[dict[str, Any]] = {
    "type": "object",
    "required": list(_REQUIRED_SECTIONS),
    "properties": {
        "schema": {"type": "string", "enum": [SCHEMA_ID]},
        "schema_version": {"type": "integer", "minimum": 1},
        "kind": {"type": "string", "enum": [KIND]},
        "generator": {"type": "object"},
        "selection": {
            "type": "object",
            "required": ["method", "spots", "scope", "filters", "hero"],
            "properties": {
                "method": {"type": "string", "enum": ["all_eligible"]},
                "spots": {"type": "array", "items": {"type": "string"}},
                "scope": {"type": "object"},
                "filters": {"type": "object"},
            },
        },
        "coverage": {
            "type": "object",
            "required": [
                "candidate_hands",
                "eligible_hands",
                "eligible_decisions",
                "exported_decisions",
                "exclusions",
                "unavailable",
            ],
            "properties": {
                "candidate_hands": {"type": "integer", "minimum": 0},
                "eligible_hands": {"type": "integer", "minimum": 0},
                "eligible_decisions": {"type": "integer", "minimum": 0},
                "exported_decisions": {"type": "integer", "minimum": 0},
                "exclusions": {"type": "object"},
                "unavailable": {"type": "integer", "minimum": 0},
            },
        },
        "decisions": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["hand_id", "action_index", "spot", "review"],
                "properties": {
                    "hand_id": {"type": "integer"},
                    "action_index": {"type": "integer"},
                    "spot": {"type": "string"},
                    "review": {"type": "object"},
                },
            },
        },
        "redactions": {"type": "array"},
        "limitations": {"type": "array", "items": {"type": "string"}},
        "disclosure": {"type": "object"},
    },
}


__all__ = [
    "BB_VS_BU_OPEN",
    "BU_FACING_LIMPERS",
    "BU_UNOPENED",
    "DEFAULT_SCOPE",
    "DOCUMENT_FILE",
    "KIND",
    "LIMITATIONS",
    "MANIFEST_FILE",
    "OPPORTUNITIES_JSON_SCHEMA",
    "SCHEMA_ID",
    "SCHEMA_VERSION",
    "SPOTS",
    "SPOT_PREDICATES",
    "CoverageCounts",
    "OpportunitiesExport",
    "OpportunityDecision",
    "OpportunityExportConfig",
    "OpportunityScope",
    "OpportunitySelection",
    "build_opportunities_export",
    "classify_decision",
    "load_opportunities",
    "select_opportunities",
    "validate_opportunities_document",
    "verify_opportunities_manifest",
]
