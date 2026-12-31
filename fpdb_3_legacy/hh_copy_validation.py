"""Compare parsed hand copies using only declared transformations (#1629).

This checks parser-visible evidence. Native room evidence is still required
for fields a converter discards, including individual side-pot awards.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import timedelta
from decimal import Decimal
from typing import Any

from fpdb_3_legacy.hh_stars_showdown import split_summary_amount


@dataclass(frozen=True)
class CopyTransforms:
    """Private, explicitly approved source-to-copy transformations."""

    names: Mapping[str, str] = field(default_factory=dict, repr=False)
    hand_ids: Mapping[str, str] = field(default_factory=dict, repr=False)
    tournament_ids: Mapping[str, str] = field(default_factory=dict, repr=False)
    table_names: Mapping[str, str] = field(default_factory=dict, repr=False)
    time_shift: timedelta = timedelta()


@dataclass(frozen=True)
class CopyDifference:
    """A redacted reason. The index is zero-based within the file."""

    hand_index: int
    field: str


@dataclass(frozen=True)
class CopyComparison:
    differences: tuple[CopyDifference, ...]

    @property
    def matches(self) -> bool:
        return not self.differences


def _snapshot(hand: Any, transforms: CopyTransforms) -> dict[str, Any]:
    def name(value):
        return transforms.names.get(value, value)

    def keyed(values):
        return {name(key): value for key, value in values.items()}

    def streets(values):
        return {street: keyed(players) for street, players in values.items()}

    def actions(values):
        return {street: [(name(action[0]), *action[1:]) for action in sequence] for street, sequence in values.items()}

    pot = hand.pot
    start = hand.startTime
    return {
        "room": hand.sitename,
        "hand_id": transforms.hand_ids.get(str(hand.handid), str(hand.handid)),
        "tournament_id": transforms.tournament_ids.get(str(hand.tourNo), hand.tourNo),
        "table": transforms.table_names.get(hand.tablename, hand.tablename),
        "time": start + transforms.time_shift if start is not None else None,
        "game": hand.gametype,
        "button": hand.buttonpos,
        "players": [(player[0], name(player[1]), *player[2:]) for player in hand.players],
        "hero": name(hand.hero),
        "sitout": {name(player) for player in hand.sitout},
        "dealt": {name(player) for player in hand.dealt},
        "shown": {name(player) for player in hand.shown},
        "mucked": {name(player) for player in hand.mucked},
        "actions": actions(hand.actions),
        "bets": streets(hand.bets),
        "board": hand.board,
        "holecards": streets(hand.holecards),
        "discards": streets(hand.discards),
        "winning_hand": keyed(hand.winningHand),
        "returns": keyed(pot.returned),
        "commitments": keyed(pot.committed),
        "common": keyed(pot.common),
        "antes": keyed(pot.antes),
        "pots": [(amount, {name(player) for player in seats}) for amount, seats in pot.pots],
        "awards": keyed(hand.collectees),
        "award_order": [(name(player), Decimal(str(amount))) for player, amount in hand.collected],
        "total_collected": hand.totalcollected,
        "total_pot": hand.totalpot,
        "rake": hand.rake,
    }


def compare_parsed_copies(
    source: Sequence[Any], copy: Sequence[Any], transforms: CopyTransforms | None = None
) -> CopyComparison:
    """Compare every hand in order without exposing names, paths or raw values."""
    transforms = transforms or CopyTransforms()
    differences = []
    for field_name in ("names", "hand_ids", "tournament_ids", "table_names"):
        values = getattr(transforms, field_name).values()
        if len(set(values)) != len(values):
            differences.append(CopyDifference(-1, "conflicting_transform"))
    if len(source) != len(copy):
        differences.append(CopyDifference(-1, "hand_count"))
    for index, (original, copied) in enumerate(zip(source, copy, strict=False)):
        try:
            expected = _snapshot(original, transforms)
            actual = _snapshot(copied, CopyTransforms())
        except (AttributeError, IndexError, KeyError, TypeError, ValueError, ArithmeticError):
            differences.append(CopyDifference(index, "missing_or_invalid_evidence"))
            continue
        if len({player[1] for player in expected["players"]}) != len(expected["players"]):
            differences.append(CopyDifference(index, "conflicting_player_identity"))
        for field_name, value in expected.items():
            if value != actual[field_name]:
                differences.append(CopyDifference(index, field_name))
    return CopyComparison(tuple(differences))


# Only the explicit English PokerStars forms below are certified. Other
# settlement forms remain unverified until a room-specific adapter supports them.
_AMOUNT = r"[$€£]?[0-9][0-9,]*(?:\.[0-9]+)?"
_AWARD = re.compile(
    rf"^(?P<name>.+?) collected (?P<amount>{_AMOUNT}) from (?P<pot>pot|main pot|side pot(?:[- #]\d+)?)\s*$"
)
_RETURN = re.compile(rf"^Uncalled bet \((?P<amount>{_AMOUNT})\) returned to (?P<name>.+?)\s*$")
_TOTAL = re.compile(
    rf"Total pot (?P<total>{_AMOUNT})(?: Main pot {_AMOUNT})?"
    rf"(?:\.? Side pot(?:-\d+)? {_AMOUNT})*\.? \| Rake (?P<rake>{_AMOUNT})"
)


def _amount(text: str) -> Decimal:
    return Decimal(text.lstrip("$€£").replace(",", ""))


def _stars_summary(text: str, transforms: CopyTransforms) -> tuple[str, ...]:
    # Only replace an observed name in the seat field. All other summary
    # content, including pot totals and board cards, must remain identical.
    names = sorted(transforms.names, key=len, reverse=True)
    lines = []
    for line in text.splitlines():
        seat = re.match(r"^(Seat [0-9]+: )(.*)$", line)
        if seat:
            for name in names:
                rest = seat[2]
                if rest == name or rest.startswith(name + " "):
                    line = seat[1] + transforms.names[name] + rest[len(name) :]
                    break
        lines.append(line)
    # File boundaries may add blank separators after the final summary.
    # Preserve every substantive line and all interior whitespace.
    while lines and not lines[-1].strip():
        lines.pop()
    return tuple(lines)


def _native_lines(body: str, transforms: CopyTransforms) -> tuple[list, list] | None:
    awards = []
    returns = []
    for line in body.splitlines():
        award = _AWARD.fullmatch(line)
        returned = _RETURN.fullmatch(line)
        if award:
            name = award["name"]
            awards.append((transforms.names.get(name, name), _amount(award["amount"]), award["pot"]))
        elif returned:
            name = returned["name"]
            returns.append((transforms.names.get(name, name), _amount(returned["amount"])))
        elif " collected " in line or line.startswith("Uncalled bet "):
            return None
    return (awards, returns) if awards else None


def _totals(entries: list) -> dict[str, Decimal]:
    result: dict[str, Decimal] = {}
    for name, amount, *_ in entries:
        result[name] = result.get(name, Decimal(0)) + amount
    return result


def _split_summary_matches(hand: Any, summary: str, transforms: CopyTransforms, native_awards: list) -> bool:
    """Check explicit split showdown summaries against native seat awards."""
    names = {seat: name for seat, name, *_ in hand.players}
    awards: dict[str, Decimal] = {}
    seen: set[int] = set()
    shown = False
    for line in summary.splitlines():
        match = re.fullmatch(r"Seat (\d+): (.*)", line)
        if not match:
            continue
        seat = int(match[1])
        name = names.get(seat)
        if not name or seat in seen or not match[2].startswith(name + " "):
            return False
        seen.add(seat)
        tail = match[2][len(name):]
        valid, amount = split_summary_amount(tail)
        if " showed " in tail and not valid:
            return False
        if valid:
            shown = True
        else:
            simple = re.fullmatch(rf"(?: \((?:button|small blind|big blind)\))? (?:collected|won) \(({_AMOUNT})\)", tail)
            amount = simple[1] if simple else None
        if amount is not None:
            awards[transforms.names.get(name, name)] = _amount(amount)
    return shown and seen == set(names) and awards == _totals(native_awards)


def _native_currencies(body: str, total_line: str) -> set[str]:
    amounts = [total_line]
    for line in body.splitlines():
        match = _AWARD.fullmatch(line) or _RETURN.fullmatch(line)
        if match:
            amounts.append(match["amount"])
    return {symbol for value in amounts for symbol in re.findall(r"[$€£]", value)}


def _stars_settlement(hand: Any, transforms: CopyTransforms) -> tuple[object, object, object] | None:
    text = hand.handText
    if not hand.sitename.startswith("PokerStars") or "*** SUMMARY ***" not in text or hand.gametype.get("split"):
        return None
    if re.search(r"\*\*\* (?:(?:FIRST|SECOND|THIRD) (?:FLOP|TURN|RIVER|BOARD)|BOARD [0-9]|RUN [0-9])", text):
        return None
    body, summary = text.split("*** SUMMARY ***", 1)
    records = _native_lines(body, transforms)
    if records is None:
        return None
    totals = [_TOTAL.fullmatch(line.strip()) for line in summary.splitlines() if line.strip().startswith("Total pot ")]
    if len(totals) != 1 or totals[0] is None:
        return None
    if len(_native_currencies(body, totals[0].string)) > 1:
        return None
    total, rake = _amount(totals[0]["total"]), _amount(totals[0]["rake"])
    if (total < rake or hand.totalpot != total or hand.rake != rake
            or hand.totalcollected != total - rake or sum(_totals(records[0]).values(), Decimal(0)) != total - rake):
        return None
    if hand.gametype.get("category") in {"omahahilo", "studhilo"} and re.search(
        r"\*\*\* SHOW ?DOWN \*\*\*|: shows \[", body, re.IGNORECASE
    ) and not _split_summary_matches(hand, summary, transforms, records[0]):
        return None
    awards, returns = records
    # Native totals must agree with the converter, which may silently
    # drop or misattribute a payout. Pot labels remain in the native ledger.
    parsed_paid = {transforms.names.get(name, name): amount for name, amount in hand.collectees.items()}
    if _totals(awards) != parsed_paid:
        return None
    parsed_returned = {transforms.names.get(name, name): amount for name, amount in hand.pot.returned.items()}
    if _totals(returns) != parsed_returned:
        return None
    return awards, returns, _stars_summary(summary, transforms)


_DRAW_ACTION = re.compile(r"^(?P<name>.+?): (?P<action>stands pat\b.*|discards\b.*)$")
_DISCARD = re.compile(r"discards ([1-5]) cards?(?: \[([^\]]+)\])?")
_CARD = re.compile(r"[2-9TJQKA][cdhs]")


def _draw_row(line: str, names: list[str], transforms: CopyTransforms, street: int) -> tuple | None:
    for name in names:
        alias = transforms.names.get(name, name)
        if line.startswith(name + ": "):
            action = line[len(name) + 2:]
            return ("action", street, alias, action) if action.startswith(("stands pat", "discards ")) else None
        if line.startswith("Dealt to " + name + " "):
            return ("deal", street, alias, line[len("Dealt to " + name + " "):])
    return None


def _valid_draw_action(value: str) -> bool:
    if value == "stands pat":
        return True
    discard = _DISCARD.fullmatch(value)
    if discard is None:
        return False
    if discard[2] is None:
        return True
    cards = discard[2].split()
    return len(cards) == len(set(cards)) == int(discard[1]) and all(_CARD.fullmatch(card) for card in cards)


def _stars_draw_ledger(hand: Any, transforms: CopyTransforms) -> tuple | None:
    """Retain native draw order and reject ambiguous or incomplete exchanges."""
    rows = []
    street = 0
    actors: set[str] = set()
    names = sorted((player[1] for player in hand.players), key=len, reverse=True)
    for line in hand.handText.splitlines():
        marker = re.fullmatch(r"\*\*\* (FIRST|SECOND|THIRD) DRAW \*\*\*", line.strip())
        if marker:
            number = {"FIRST": 1, "SECOND": 2, "THIRD": 3}[marker[1]]
            if number != street + 1 or (street and not actors):
                return None
            street = number
            actors.clear()
            rows.append(("street", street))
            continue
        if line.strip().startswith("***") and "DRAW" in line:
            return None  # An unrecognized marker cannot establish a draw street.
        action = _DRAW_ACTION.fullmatch(line)
        if action:
            name, value = action["name"], action["action"]
            if not street or name not in names or name in actors or not _valid_draw_action(value):
                return None
            actors.add(name)
        elif line.startswith("Dealt to ") and street and not any(
            line.startswith("Dealt to " + name + " ") for name in names
        ):
            return None
        if street:
            row = _draw_row(line, names, transforms, street)
            if row is not None:
                rows.append(row)
    return tuple(rows) if not street or actors else None


_BETTING_ACTION = re.compile(
    r"^(?P<name>.+?): (?P<action>folds|checks|calls|bets|raises|completes|brings in for|posts)\b.*$"
)
_BETTING_STREET = re.compile(
    r"^\*\*\* (?:HOLE CARDS|DEALING HANDS|[3-7](?:rd|th) STREET|FLOP|TURN|RIVER|"
    r"FIRST DRAW|SECOND DRAW|THIRD DRAW|DRAW) \*\*\*"
)


def _stars_action_ledger(hand: Any, transforms: CopyTransforms) -> tuple | None:
    """Preserve ordered native betting actions, including explicit all-in markers."""
    names = {player[1] for player in hand.players}
    street = ""
    rows = []
    for line in hand.handText.splitlines():
        line = line.strip()
        if line == "*** SUMMARY ***":
            break
        if re.match(r"^Seat \d+:", line):
            continue  # Seat declarations are not betting actions.
        marker = _BETTING_STREET.match(line)
        if marker:
            street = marker[0]
            continue
        action = _BETTING_ACTION.fullmatch(line.strip())
        if action:
            name = action["name"]
            if name not in names:
                return None
            rows.append((street, transforms.names.get(name, name), line.strip()[len(name) + 2:]))
    return tuple(rows)


def _native_actions_match(original: Any, copied: Any, transforms: CopyTransforms) -> bool:
    try:
        before = _stars_action_ledger(original, transforms)
        after = _stars_action_ledger(copied, CopyTransforms())
        return before is not None and after is not None and before == after
    except (AttributeError, IndexError, TypeError, ValueError):
        return False


def compare_pokerstars_copies(
    source: Sequence[Any], copy: Sequence[Any], transforms: CopyTransforms | None = None
) -> CopyComparison:
    """Require both parser-visible and explicit native settlement evidence.

    An unsupported or ambiguous native settlement is unverified. Split games
    require explicit structured showdown summaries matching the seat awards.
    Multiple boards remain unsupported. Unlabelled payments retain their order
    and pot labels without inferring which payment represents the high or low.
    """
    transforms = transforms or CopyTransforms()
    differences = list(compare_parsed_copies(source, copy, transforms).differences)
    if not source or not copy:
        differences.append(CopyDifference(-1, "native_settlement_unverified"))
    for index, (original, copied) in enumerate(zip(source, copy, strict=False)):
        try:
            expected = _stars_settlement(original, transforms)
            actual = _stars_settlement(copied, CopyTransforms())
        except (AttributeError, TypeError, ValueError, ArithmeticError):
            expected = actual = None
        if not _native_actions_match(original, copied, transforms):
            differences.append(CopyDifference(index, "native_actions"))
        if original.gametype.get("category") == "27_3draw":
            before_draws = _stars_draw_ledger(original, transforms)
            after_draws = _stars_draw_ledger(copied, CopyTransforms())
            if before_draws is None or after_draws is None or before_draws != after_draws:
                differences.append(CopyDifference(index, "native_draws"))
        if expected is None or actual is None:
            differences.append(CopyDifference(index, "native_settlement_unverified"))
        else:
            for field_name, before, after in zip(
                ("native_awards", "native_returns", "native_summary"), expected, actual, strict=True
            ):
                if before != after:
                    differences.append(CopyDifference(index, field_name))
    return CopyComparison(tuple(differences))


@dataclass(frozen=True)
class BatchDifference:
    """A redacted batch failure with zero-based file and hand ordinals."""

    file_index: int
    hand_index: int
    field: str


@dataclass(frozen=True)
class BatchComparison:
    differences: tuple[BatchDifference, ...]

    @property
    def matches(self) -> bool:
        return not self.differences


def compare_pokerstars_batch(
    source: Sequence[Any], copy: Sequence[Any], transforms: CopyTransforms | None = None
) -> BatchComparison:
    """Validate ordered parsed files before a contributor batch can be released.

    Summary-only files need a separate native summary adapter. Until one is
    available they fail closed, as do partial parses and empty batches.
    """
    transforms = transforms or CopyTransforms()
    differences = []
    if not source or not copy:
        differences.append(BatchDifference(-1, -1, "empty_batch"))
    if len(source) != len(copy):
        differences.append(BatchDifference(-1, -1, "file_count"))
    for index, (original, copied) in enumerate(zip(source, copy, strict=False)):
        if original.failed or copied.failed:
            differences.append(BatchDifference(index, -1, "incomplete_parse"))
            continue
        if not original.hands or not copied.hands:
            differences.append(BatchDifference(index, -1, "native_summary_unverified"))
            continue
        comparison = compare_pokerstars_copies(original.hands, copied.hands, transforms)
        differences.extend(BatchDifference(index, item.hand_index, item.field) for item in comparison.differences)
        expected_seats = [
            [(seat, transforms.names.get(name, name)) for seat, name in hand] for hand in original.seat_evidence
        ]
        if expected_seats != copied.seat_evidence:
            differences.append(BatchDifference(index, -1, "seat_evidence"))
    return BatchComparison(tuple(differences))
