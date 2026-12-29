"""Resolve batch identities from source seats and private-deal evidence (#1627).

The current contributor profile uses one room and one account per mapping.
Conflicting account evidence blocks the batch rather than merging identities.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from fpdb_3_legacy.hh_batch.contracts import ConvertedHand, Finding, IdentityPlan, Severity, SourceFacts


def _block(code: str, file: int | None = None, hand: int | None = None) -> Finding:
    return Finding("identity." + code, Severity.BLOCKER, file, hand)


def _evidence(
    facts: Sequence[SourceFacts], converted: Sequence[Sequence[ConvertedHand]], ordinals: Sequence[int]
) -> tuple[set[str], set[str], list[Finding]]:
    names: set[str] = set()
    heroes: set[str] = set()
    findings: list[Finding] = []
    if len(facts) != len(converted) or len(facts) != len(ordinals):
        return names, heroes, [_block("evidence_mismatch")]
    for source, hands, ordinal in zip(facts, converted, ordinals, strict=True):
        names.update(source.names)
        if len(source.seats) != len(hands):
            findings.append(_block("source_seats_unavailable", ordinal))
            continue
        for index, (seats, hand) in enumerate(zip(source.seats, hands, strict=True)):
            occupied = dict(seats)
            if len(occupied) != len(seats) or len(set(occupied.values())) != len(occupied):
                findings.append(_block("duplicate_identity", ordinal, index))
                continue
            names.update(occupied.values())
            if len(hand.seats) != len(seats) or set(hand.seats) != set(seats):
                findings.append(_block("seat_mismatch", ordinal, index))
            dealt = set(hand.dealt)
            if len(dealt) > 1 or (
                dealt and (not hand.hero or dealt != {hand.hero} or hand.hero not in occupied.values())
            ):
                findings.append(_block("ambiguous_hero", ordinal, index))
            elif dealt:
                heroes.update(dealt)
    return names, heroes, findings


def _mapping_valid(names: set[str], hero: str | None, existing: Mapping[str, str]) -> bool:
    if any(not isinstance(k, str) or not isinstance(v, str) or not k or not v for k, v in existing.items()):
        return False
    folded = [alias.casefold() for alias in existing.values()]
    sources = {name.casefold() for name in names | set(existing)}
    return (
        len(set(folded)) == len(folded)
        and not any(alias in sources for alias in folded)
        and not any(alias.casefold() == "hero" and name != hero for name, alias in existing.items())
        and (not hero or hero not in existing or existing[hero].casefold() == "hero")
        and (not hero or "hero" not in sources)
    )


def _aliases(names: set[str], hero: str | None, existing: Mapping[str, str]) -> tuple[dict[str, str], list[Finding]]:
    if not _mapping_valid(names, hero, existing):
        return {}, [_block("mapping_conflict")]
    aliases = dict(existing)
    sources = {name.casefold() for name in names | set(existing)}
    if hero:
        aliases[hero] = "Hero"
    used = sources | {alias.casefold() for alias in aliases.values()}
    counter = 0
    for name in sorted(names, key=lambda value: (value.casefold(), value)):
        if name in aliases:
            continue
        while True:
            counter += 1
            candidate = f"Player{counter:04d}"
            if candidate.casefold() not in used:
                break
        aliases[name] = candidate
        used.add(candidate.casefold())
    return {name: aliases[name] for name in names}, []


def resolve_identities(
    facts: Sequence[SourceFacts],
    converted: Sequence[Sequence[ConvertedHand]],
    *,
    hero_override: str | None = None,
    existing_aliases: Mapping[str, str] | None = None,
    existing_site: str | None = None,
    file_ordinals: Sequence[int] | None = None,
) -> IdentityPlan:
    """Resolve only private deals or an explicit selection. Never infer from seats."""
    ordinals = list(range(1, len(facts) + 1)) if file_ordinals is None else file_ordinals
    names, heroes, findings = _evidence(facts, converted, ordinals)
    sites = {hand.site for hands in converted for hand in hands if hand.site}
    if sites and any(not hand.site for hands in converted for hand in hands):
        findings.append(_block("mapping_site_unknown"))
    if len(sites) > 1:
        findings.append(_block("conflicting_site"))
    site = next(iter(sites), None)
    if existing_site and site and existing_site != site:
        findings.append(_block("conflicting_site"))
    if existing_site and not site:
        findings.append(_block("mapping_site_unknown"))
    if site and existing_aliases and not existing_site:
        findings.append(_block("mapping_site_unknown"))
    if hero_override is not None:
        seated_names = {name for source in facts for seats in source.seats for _, name in seats}
        if hero_override not in seated_names:
            findings.append(_block("unknown_hero"))
        else:
            heroes.add(hero_override)
    if len(heroes) > 1:
        findings.append(_block("multiple_heroes"))
    if findings:
        return IdentityPlan(findings=tuple(findings))
    hero = next(iter(heroes), None)
    aliases, findings = _aliases(names, hero, existing_aliases or {})
    return IdentityPlan(aliases, hero, tuple(findings), site)
