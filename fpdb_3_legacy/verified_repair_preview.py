"""Connect independently verified source histories to read-only repair previews."""

from collections.abc import Callable, Mapping
from contextlib import closing
from dataclasses import dataclass
from typing import Any

from fpdb_3_legacy.historical_source_verification import compare_saved_nlhe_source
from fpdb_3_legacy.statistical_repair import RULES, Assessment, Assessor, Rule


@dataclass(frozen=True)
class HistoricalSource:
    """A parsed original and the caller's independent completeness verification."""

    hand: Any
    complete: bool = False


class UnsupportedHistoricalRule(ValueError):
    """The rule cannot be reconstructed from the available source."""


SourceResolver = Callable[[int], HistoricalSource | None]
RuleReconstructor = Callable[[Any, Rule], Mapping[str, Mapping[str, bool | str | None]]]


def _stored_fields(db: Any, hand_id: int, rule: Rule) -> dict[str, tuple]:
    if RULES.get(rule.name) != rule:
        raise ValueError("Unknown statistical rule")
    placeholder = db.sql.query["placeholder"]
    if placeholder == "?":
        query = "SELECT p.name, hp.* FROM HandsPlayers hp JOIN Players p ON p.id = hp.playerId WHERE hp.handId = ?"
    elif placeholder == "%s":
        query = "SELECT p.name, hp.* FROM HandsPlayers hp JOIN Players p ON p.id = hp.playerId WHERE hp.handId = %s"
    else:
        raise ValueError("Unsupported database placeholder")
    with closing(db.get_cursor()) as cursor:
        cursor.execute(query, (hand_id,))
        columns = {column[0].casefold(): index for index, column in enumerate(cursor.description)}
        rows = cursor.fetchall()
    if len({row[0] for row in rows}) != len(rows):
        raise ValueError("Duplicate saved player")
    return {row[0]: tuple(row[columns[field.casefold()]] for field in rule.fields) for row in rows}


def _matches(expected: tuple, actual: tuple) -> bool:
    matches = True
    for wanted, saved in zip(expected, actual, strict=True):
        if isinstance(wanted, bool):
            matches &= saved in (False, True) and saved == wanted
        elif isinstance(wanted, str) and wanted in {"N", "F", "C", "R"}:
            matches &= saved == wanted
        else:
            raise UnsupportedHistoricalRule("Unknown reconstructed value")
    return matches


def _assess_rule(db: Any, hand_id: int, hand: Any, rule: Rule, reconstruct: RuleReconstructor) -> Assessment:
    try:
        expected = reconstruct(hand, rule)
        stored = _stored_fields(db, hand_id, rule)
        if set(expected) != set(stored):
            return "insufficient_evidence"
        matches = []
        for player in stored:
            values = expected[player]
            if set(values) != set(rule.fields):
                return "insufficient_evidence"
            matches.append(_matches(tuple(values[field] for field in rule.fields), stored[player]))
    except UnsupportedHistoricalRule:
        return "unsupported"
    return "unchanged" if all(matches) else "repairable"


def _verified_hand(db: Any, hand_id: int, resolve: SourceResolver) -> tuple[Any, Assessment | None]:
    source = resolve(hand_id)
    if source is None or source.complete is not True:
        return None, "replay_required"
    comparison = compare_saved_nlhe_source(db, hand_id, source.hand)
    if not comparison.matched:
        if comparison.reason == "unsupported_betting_structure":
            return None, "unsupported"
        if comparison.reason in {"unverified_source_seats", "missing_source_actions"}:
            return None, "insufficient_evidence"
        return None, "reimport_required"
    return source.hand, None


def verified_source_assessor(resolve: SourceResolver, reconstruct: RuleReconstructor) -> Assessor:
    """Build an assessor for statistical_repair.preview's read-only connection.

    The resolver must authenticate the original history and explicitly attest
    completeness. The reconstructor must return every player and rule field
    from that source, without consulting the saved statistical flags.
    """
    def assess(db: Any, hand_id: int, rule: Rule) -> Assessment:
        hand, problem = _verified_hand(db, hand_id, resolve)
        return problem or _assess_rule(db, hand_id, hand, rule, reconstruct)

    return assess


def verified_source_batch_assessor(resolve: SourceResolver, reconstruct: RuleReconstructor):
    """Build a bounded preview assessor, verifying each source once per page."""
    def assess(db: Any, hand_ids: tuple[int, ...], rules: tuple[Rule, ...]):
        findings = {}
        for hand_id in hand_ids:
            hand, problem = _verified_hand(db, hand_id, resolve)
            for rule in rules:
                findings[rule.name, hand_id] = problem or _assess_rule(db, hand_id, hand, rule, reconstruct)
        return findings

    return assess
