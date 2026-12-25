"""Batch-wide player identities for the hand-history anonymizer (#1627).

Four notions are kept apart:

* **identity** -- a source name, exactly as written;
* **seat** -- where that identity sits in one hand; it may change at any hand;
* **actor** -- a name met in an event line, seated or not;
* **alias** -- the replacement label, one per identity for the whole batch.

The hero comes from the room converter, hand by hand, never from the deal
lines: on a Stud third street every player is "Dealt to". Names are never
rebuilt from cards, bets or payouts. Whatever cannot be decided is a blocker,
and two identities never share an alias, blocked plan or not.

The hero's alias is always :data:`HERO_ALIAS`. A batch in which a player is
literally called that way cannot honour it, so it is blocked rather than given
an alias equal to a source name.

A file may come without any room policy having read it (``SourceFacts`` with no
``seats`` and no ``ids``, as for developer fixtures). The converter's hands are then all there is:
their seating is checked for duplicates, the hero for being seated and unique,
but nothing is compared with the file, and ``ConvertedHand.dealt`` is ignored
because not every converter limits it to private deals. In a batch made only of
such files, a hero the room itself already calls :data:`HERO_ALIAS` keeps that
name: it is the room's own anonymisation, not somebody's screen name.
"""

from __future__ import annotations

import re
import unicodedata
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from .contracts import ConvertedHand, Finding, IdentityPlan, Severity, SourceFacts

HERO_ALIAS = "Hero"  # same label as anonymize_hh.HERO
VILLAIN_ALIAS = "Villain"

# Characters that would change the structure of a rewritten line.
_UNSAFE_ALIAS = re.compile(r"[\x00-\x1f\x7f-\x9f\u2028\u2029\[\]():]")
# The labels this module and anonymize_hh hand out.
_OWN_LABEL = re.compile(rf"{HERO_ALIAS}|{VILLAIN_ALIAS}[0-9]+")
_FIXTURE_LABEL = re.compile(
    r"alice|bob|carol|dave|erin|frank|grace|heidi|ivan|judy|mallory|niaj|olivia|peggy|rupert|sybil|trent|victor"
    r"|walter|player[0-9]+"
)


def name_key(name: str) -> str:
    """The form two names are compared in: Unicode- and case-insensitive."""
    return unicodedata.normalize("NFKC", name).casefold().strip()


def _blocker(code: str, file_ordinal: int | None = None, hand_ordinal: int | None = None, **params) -> Finding:
    return Finding(code, Severity.BLOCKER, file_ordinal, hand_ordinal, params)


def _warning(code: str, **params) -> Finding:
    return Finding(code, Severity.WARNING, params=params)


def _info(code: str, file_ordinal: int | None = None, hand_ordinal: int | None = None, **params) -> Finding:
    return Finding(code, Severity.INFO, file_ordinal, hand_ordinal, params)


@dataclass(frozen=True)
class _HeroSighting:
    name: str
    file_ordinal: int
    hand_ordinal: int


def _check_seats(
    seats: Sequence[tuple[int, str]], file_ordinal: int, hand_ordinal: int, *, scanned: bool
) -> list[Finding]:
    """One hand's seating: a seat holds one name, a name holds one seat."""
    findings = []
    if any(not name.strip() for _, name in seats):
        # Some converters seat a blank name; without a policy that is only worth a look.
        severity = Severity.BLOCKER if scanned else Severity.WARNING
        findings.append(Finding("identity.empty_name", severity, file_ordinal, hand_ordinal))
    repeated_seats = sum(count for count in Counter(seat for seat, _ in seats).values() if count > 1)
    if repeated_seats:
        findings.append(_blocker("identity.duplicate_seat", file_ordinal, hand_ordinal, players=repeated_seats))
    keys = Counter(name_key(name) for _, name in seats if name.strip())
    repeated_names = sum(count for count in keys.values() if count > 1)
    if repeated_names:
        # Which of the two acted cannot be told any more: ask for the original.
        findings.append(_blocker("identity.duplicate_identity", file_ordinal, hand_ordinal, seats=repeated_names))
    return findings


def _compare_seats(
    source: Sequence[tuple[int, str]], converted: Sequence[tuple[int, str]], file_ordinal: int, hand_ordinal: int
) -> list[Finding]:
    """What the converter read against what the file says.

    The converter may drop a seat (a cash player who sits the hand out); it may
    never add or change one.
    """
    added = sum((Counter(converted) - Counter(source)).values())
    missing = sum((Counter(source) - Counter(converted)).values())
    if added or (source and not converted):
        return [
            _blocker("identity.seat_mismatch", file_ordinal, hand_ordinal, converted_only=added, source_only=missing)
        ]
    if missing:
        return [_info("identity.seat_not_converted", file_ordinal, hand_ordinal, seats=missing)]
    return []


def _check_hero(
    hand: ConvertedHand,
    seats: Sequence[tuple[int, str]],
    file_ordinal: int,
    hand_ordinal: int,
    *,
    scanned: bool,
) -> list[Finding]:
    findings = []
    # PokerStars, the only room with a policy, lists private deals only.
    dealt = set(hand.dealt) if scanned else set()
    if dealt and dealt != {hand.hero}:
        findings.append(_blocker("identity.ambiguous_hero", file_ordinal, hand_ordinal, players=len(dealt)))
    if hand.hero and hand.hero not in {name for _, name in seats}:
        # Without raw seats this is ordinary: a converter may name the hero from
        # a header and then drop them from a cash hand they sat out.
        severity = Severity.BLOCKER if scanned else Severity.INFO
        findings.append(Finding("identity.hero_not_seated", severity, file_ordinal, hand_ordinal))
    return findings


def _seating(source: SourceFacts, hands: Sequence[ConvertedHand]) -> Sequence[Sequence[tuple[int, str]]]:
    """The seating of each hand: as written, or else as the converter read it."""
    return source.seats or [hand.seats for hand in hands]


def _was_scanned(source: SourceFacts) -> bool:
    """Whether a room policy read the file, even one that found no seat in it."""
    return bool(source.seats or source.ids)


def _check_file(source: SourceFacts, hands: Sequence[ConvertedHand], file_ordinal: int) -> list[Finding]:
    findings: list[Finding] = []
    scanned = _was_scanned(source)
    if not scanned and hands:
        findings.append(_info("identity.source_seats_unavailable", file_ordinal, hands=len(hands)))
    for hand_ordinal, seats in enumerate(_seating(source, hands)):
        findings += _check_seats(seats, file_ordinal, hand_ordinal, scanned=scanned)
    aligned = scanned and len(source.seats) == len(hands)
    counted = source.hands or len(source.seats)
    if (scanned and not aligned) or (source.hands and counted != len(hands)):
        # A dropped hand's players were never checked, and the others can no
        # longer be told apart by position.
        aligned = False
        findings.append(_blocker("identity.hand_count_mismatch", file_ordinal, source=counted, converted=len(hands)))
    for hand_ordinal, hand in enumerate(hands):
        seats = source.seats[hand_ordinal] if aligned else hand.seats
        if aligned:
            findings += _compare_seats(seats, hand.seats, file_ordinal, hand_ordinal)
        findings += _check_hero(hand, seats, file_ordinal, hand_ordinal, scanned=scanned)
    return findings


def _source_names(facts: Sequence[SourceFacts], converted: Sequence[Sequence[ConvertedHand]]) -> list[str]:
    """Every identity of the batch, in order of first appearance."""
    names: dict[str, None] = {}
    for source in facts:
        for seats in source.seats:
            names.update(dict.fromkeys(name for _, name in seats))
        # Actors: players met in an event line only.
        names.update(dict.fromkeys(source.names))
    for hands in converted:
        for hand in hands:
            names.update(dict.fromkeys(name for _, name in hand.seats))
            names.update(dict.fromkeys(hand.dealt))
            if hand.hero:
                names[hand.hero] = None
    return [name for name in names if name.strip()]


def _resolve_hero(
    sightings: Sequence[_HeroSighting], names: Sequence[str], override: str | None
) -> tuple[str | None, list[Finding]]:
    heroes = list(dict.fromkeys(sighting.name for sighting in sightings))
    findings = []
    if len(heroes) > 1:
        other = next(sighting for sighting in sightings if sighting.name != heroes[0])
        findings.append(
            _blocker("identity.multiple_heroes", other.file_ordinal, other.hand_ordinal, heroes=len(heroes))
        )
    hero = heroes[0] if len(heroes) == 1 else None
    if not override:
        return hero, findings

    matches = [name for name in names if name == override]
    matches = matches or [name for name in names if name_key(name) == name_key(override)]
    if len(matches) != 1:
        findings.append(_blocker("identity.hero_override_unknown", matches=len(matches)))
        return None, findings
    chosen = matches[0]
    contradiction = next((sighting for sighting in sightings if sighting.name != chosen), None)
    if contradiction is not None:
        findings.append(
            _blocker("identity.hero_override_conflict", contradiction.file_ordinal, contradiction.hand_ordinal)
        )
        return None, findings
    if not sightings:
        findings.append(_warning("identity.hero_override_unconfirmed"))
    return chosen, findings


def _usable_entry(real: object, alias: object) -> bool:
    return (
        isinstance(real, str)
        and isinstance(alias, str)
        and bool(real.strip())
        and bool(alias)
        and alias == alias.strip()
        and not _UNSAFE_ALIAS.search(alias)
    )


def _check_mapping(
    existing: Mapping[str, str], names: Sequence[str], hero: str | None, *, room_hero: bool
) -> tuple[dict[str, str], list[Finding]]:
    """The entries of a previous run that can be kept, and what is wrong with the rest."""
    usable = {real: alias for real, alias in existing.items() if _usable_entry(real, alias)}
    findings = []
    if len(usable) != len(existing):
        findings.append(_blocker("identity.mapping_invalid", entries=len(existing) - len(usable)))

    shared = Counter(name_key(alias) for alias in usable.values())
    collisions = sum(count for count in shared.values() if count > 1)
    if collisions:
        findings.append(_blocker("identity.mapping_alias_collision", entries=collisions))

    real_keys = {name_key(name) for name in (*names, *usable)}
    if room_hero and usable.get(HERO_ALIAS) == HERO_ALIAS:
        # The room's own label, kept from an earlier run: nobody's screen name.
        real_keys.discard(name_key(HERO_ALIAS))
    exposing = sum(name_key(alias) in real_keys for alias in usable.values())
    if exposing:
        findings.append(_blocker("identity.mapping_alias_is_source_name", entries=exposing))

    if hero is not None:
        taken_by_other = any(name_key(a) == name_key(HERO_ALIAS) and real != hero for real, a in usable.items())
        hero_was_other = usable.get(hero, HERO_ALIAS) != HERO_ALIAS
        if taken_by_other or hero_was_other:
            # Another account, or a stale mapping: two heroes are never merged.
            findings.append(_blocker("identity.mapping_hero_conflict"))

    kept: dict[str, str] = {}
    used: set[str] = set()
    for real, alias in usable.items():
        key = name_key(alias)
        if key not in used and key not in real_keys:
            kept[real] = alias
            used.add(key)
    return kept, findings


def _first_seat(
    facts: Sequence[SourceFacts],
    converted: Sequence[Sequence[ConvertedHand]],
    key: str,
    ordinals: Sequence[int],
) -> tuple[int | None, int | None]:
    for source, hands, file_ordinal in zip(facts, converted, ordinals, strict=False):
        for hand_ordinal, seats in enumerate(_seating(source, hands)):
            if any(name_key(name) == key for _, name in seats):
                return file_ordinal, hand_ordinal
    return None, None


def _check_hero_label(
    hero: str | None,
    kept: Mapping[str, str],
    reserved: set[str],
    facts: Sequence[SourceFacts],
    converted: Sequence[Sequence[ConvertedHand]],
    ordinals: Sequence[int],
) -> list[Finding]:
    """Block when the hero needs :data:`HERO_ALIAS` and somebody's name is that."""
    key = name_key(HERO_ALIAS)
    if hero is None or key not in reserved or kept.get(hero) == HERO_ALIAS:
        return []
    holder = "hero" if name_key(hero) == key else "opponent"
    location = _first_seat(facts, converted, key, ordinals)
    return [_blocker("identity.hero_alias_unavailable", *location, holder=holder)]


def _is_room_hero(facts: Sequence[SourceFacts], names: Sequence[str]) -> bool:
    """Whether :data:`HERO_ALIAS` may be the room's own label: developer fixtures only.

    A policy must have read none of the files, and nobody else may go by a
    variant of the label.
    """
    key = name_key(HERO_ALIAS)
    return not any(map(_was_scanned, facts)) and all(name == HERO_ALIAS for name in names if name_key(name) == key)


def _assign(names: Sequence[str], hero: str | None, kept: Mapping[str, str], reserved: set[str]) -> dict[str, str]:
    """One alias per name; a kept one is reused, a new one is never a source name."""
    taken = reserved | {name_key(alias) for alias in kept.values()}
    aliases: dict[str, str] = {}
    villain = 0
    # The hero first, so that no one else can receive the label.
    for name in sorted(names, key=lambda name: name != hero):
        if name in kept:
            aliases[name] = kept[name]
            continue
        if name == hero and name_key(HERO_ALIAS) not in taken:
            alias = HERO_ALIAS
        elif name == hero:
            # Only reachable in a blocked plan.
            number = 2
            while name_key(f"{HERO_ALIAS}{number}") in taken:
                number += 1
            alias = f"{HERO_ALIAS}{number}"
        else:
            villain += 1
            while name_key(f"{VILLAIN_ALIAS}{villain}") in taken:
                villain += 1
            alias = f"{VILLAIN_ALIAS}{villain}"
        aliases[name] = alias
        taken.add(name_key(alias))
    return aliases


def _looks_anonymised(names: Sequence[str]) -> bool:
    if len(names) < 2:
        return False
    if all(_OWN_LABEL.fullmatch(name) for name in names):
        return True
    others = [name for name in names if name != HERO_ALIAS]
    return len(others) < len(names) and all(_FIXTURE_LABEL.fullmatch(name) for name in others)


def resolve_identities(
    facts: Sequence[SourceFacts],
    converted: Sequence[Sequence[ConvertedHand]],
    *,
    hero_override: str | None = None,
    existing_aliases: Mapping[str, str] | None = None,
    file_ordinals: Sequence[int] | None = None,
) -> IdentityPlan:
    """Give every player of the batch one alias, or say why it cannot be done.

    ``facts[i]`` and ``converted[i]`` describe the same file, hand by hand.
    ``file_ordinals[i]`` is how findings designate it (default: ``i``); hand
    ordinals count from 0. ``IdentityPlan.aliases`` holds the names of this
    batch only: whoever saves the private mapping adds it to the previous one.
    The plan must not be used when one of its findings is a blocker.
    """
    findings: list[Finding] = []
    ordinals = list(range(len(facts)) if file_ordinals is None else file_ordinals)
    if len(facts) != len(converted) or len(ordinals) != len(facts):
        findings.append(_blocker("identity.input_mismatch", facts=len(facts), converted=len(converted)))
        ordinals = list(range(len(facts)))

    sightings: list[_HeroSighting] = []
    without_hero = 0
    for source, hands, file_ordinal in zip(facts, converted, ordinals, strict=False):
        findings += _check_file(source, hands, file_ordinal)
        for hand_ordinal, hand in enumerate(hands):
            if hand.hero:
                sightings.append(_HeroSighting(hand.hero, file_ordinal, hand_ordinal))
            else:
                without_hero += 1

    names = _source_names(facts, converted)
    hero, hero_findings = _resolve_hero(sightings, names, hero_override)
    findings += hero_findings
    if without_hero:
        findings.append(_info("identity.hero_absent", hands=without_hero))
        if not sightings and not hero_override:
            findings.append(_warning("identity.hero_unknown"))

    room_hero = _is_room_hero(facts, names)
    existing = dict(existing_aliases or {})
    kept, mapping_findings = _check_mapping(existing, names, hero, room_hero=room_hero)
    findings += mapping_findings

    # Every name ever seen is out of bounds for a new alias.
    reserved = {name_key(name) for name in (*names, *(real for real in existing if isinstance(real, str)))}
    if room_hero and hero == HERO_ALIAS:
        kept[hero] = HERO_ALIAS
        findings.append(_info("identity.hero_already_named"))
    else:
        findings += _check_hero_label(hero, kept, reserved, facts, converted, ordinals)

    keys = Counter(name_key(name) for name in {*names, *kept})
    variants = sum(count for count in keys.values() if count > 1)
    if variants:
        findings.append(_warning("identity.case_variant_names", names=variants))
    if _looks_anonymised(names):
        findings.append(_warning("identity.already_anonymized", names=len(names)))

    return IdentityPlan(aliases=_assign(names, hero, kept, reserved), hero=hero, findings=tuple(findings))
