"""Read PokerNow CSV hand boundaries without inventing timestamps or actions.

This layer only identifies complete No Limit Hold'em blocks. The caller must
validate the action ledger before importing a block into the database.
"""

from __future__ import annotations

import csv
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import TextIO

from fpdb_3_legacy.pokernow_identity import PlayerIdentities

_START = re.compile(
    r"-- starting hand #(\d+)\s+\(id:\s*([^()]+?)\)\s*"
    r"\(([^()]+)\)\s*\((?:dealer:\s*\"([^\"]+)\"|dead button)\)\s*--"
)
_END = re.compile(r"-- ending hand #(\d+) --")
_STACK = re.compile(r'#\d+\s+"[^"]+"\s*\(\d+(?:\.\d+)?\)')
_START_MARKER = re.compile(r"^-- starting hand\b")
_END_MARKER = re.compile(r"^-- ending hand\b")


@dataclass(frozen=True)
class PokerNowEvent:
    """An entry in source order. Entry text can contain private player names."""

    entry: str = field(repr=False)
    timestamp: datetime | None = None


@dataclass(frozen=True)
class PokerNowBlock:
    number: int
    source_id: str = field(repr=False)
    started_at: datetime | None
    events: tuple[PokerNowEvent, ...] = field(repr=False)
    unrecognized: int = 0
    dealer: str | None = field(default=None, repr=False)
    uncertain_actions: int = 0


@dataclass
class PokerNowRead:
    hands: list[PokerNowBlock] = field(default_factory=list)
    incomplete: int = 0
    duplicates: int = 0
    conflicts: int = 0
    unsupported: int = 0
    identities: PlayerIdentities = field(default_factory=PlayerIdentities, repr=False)


def _timestamp(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        stamp = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    # A clock without a zone cannot establish a UTC date.
    return stamp.astimezone(UTC) if stamp.tzinfo is not None else None


def _ordered_rows(stream: TextIO) -> list[dict[str, str]]:
    reader = csv.DictReader(stream)
    if not reader.fieldnames or "entry" not in reader.fieldnames:
        raise ValueError("PokerNow CSV requires an entry column")
    if len(set(reader.fieldnames)) != len(reader.fieldnames):
        raise ValueError("Duplicate CSV columns")
    rows = list(reader)
    if any(None in row or row.get("entry") is None for row in rows):
        raise ValueError("Malformed CSV row")
    if "order" in reader.fieldnames:
        try:
            order = [int(row["order"]) for row in rows]
        except (ValueError, TypeError) as exc:
            raise ValueError("Invalid PokerNow event order") from exc
        if len(set(order)) != len(order):
            raise ValueError("Duplicate PokerNow event order")
        return [row for _, row in sorted(zip(order, rows, strict=True), key=lambda pair: pair[0])]
    if _newest_first(rows):
        rows.reverse()
    return rows


def _newest_first(rows: list[dict[str, str]]) -> bool:
    # A partial hand at either edge can begin with either marker. Infer
    # direction from adjacent matching boundaries, leaving malformed markers
    # in the sequence so they cannot connect unrelated hands.
    markers = []
    for row in rows:
        entry = row["entry"].strip()
        if _START_MARKER.match(entry):
            match = _START.fullmatch(entry)
            markers.append(("start", int(match[1]) if match else None))
        elif _END_MARKER.match(entry):
            match = _END.fullmatch(entry)
            markers.append(("end", int(match[1]) if match else None))
    forward = reverse = 0
    for (left, number), (right, other) in zip(markers, markers[1:], strict=False):
        if number is None or number != other:
            continue
        if (left, right) == ("start", "end"):
            forward += 1
        elif (left, right) == ("end", "start"):
            reverse += 1
    if forward and forward == reverse:
        raise ValueError("Ambiguous PokerNow event order")
    return reverse > forward


class _Blocks:
    def __init__(self):
        self.result = PokerNowRead()
        self.accepted: dict[str, PokerNowBlock | None] = {}
        self.start = None
        self.started_at = None
        self.events: list[PokerNowEvent] = []
        self.stacks = False
        self.unrecognized = 0
        self.uncertain_actions = 0

    def begin(self, entry, timestamp):
        if self.start is not None:
            self.result.incomplete += 1
        self.start = _START.fullmatch(entry)
        self.started_at = _timestamp(timestamp)
        self.events = []
        self.stacks = False
        self.unrecognized = 0
        self.uncertain_actions = 0
        if self.start is None:
            self.result.unsupported += 1

    def end(self, entry):
        end = _END.fullmatch(entry)
        if self.start is None:
            return
        if not end or int(end[1]) != int(self.start[1]) or not self.stacks:
            self.result.incomplete += 1
        elif self.start[3] != "No Limit Texas Hold'em":
            self.result.unsupported += 1
        else:
            block = PokerNowBlock(
                int(self.start[1]), self.start[2], self.started_at, tuple(self.events), self.unrecognized, self.start[4], self.uncertain_actions
            )
            self.accept(block)
        self.start = None

    def accept(self, block):
        key = block.source_id
        if key not in self.accepted:
            self.accepted[key] = block
        elif self.accepted[key] == block:
            self.result.duplicates += 1
        else:
            self.accepted[key] = None
            self.result.conflicts += 1

    def consume(self, entry, timestamp):
        if self.start is None:
            return
        if entry.startswith("Player stacks:"):
            seats = _STACK.findall(entry)
            self.stacks = len(seats) >= 2 and len({seat.split()[0] for seat in seats}) == len(seats)
        # Session messages, including chat, are never retained.
        if _is_hand_entry(entry):
            self.events.append(PokerNowEvent(entry, _timestamp(timestamp)))
        else:
            self.unrecognized += 1
            if entry.startswith(('"', "Uncalled", "Flop", "Turn", "River", "The player ")):
                self.uncertain_actions += 1

    def finish(self):
        if self.start is not None:
            self.result.incomplete += 1
        self.result.hands = [block for block in self.accepted.values() if block is not None]
        return self.result


def read_pokernow_csv(stream: TextIO) -> PokerNowRead:
    """Return complete blocks and counts. Never join across a new start marker."""
    blocks = _Blocks()
    for row in _ordered_rows(stream):
        entry = row["entry"].strip()
        if blocks.result.identities.observe(entry):
            continue
        if _START_MARKER.match(entry):
            blocks.begin(entry, row.get("at"))
        elif _END_MARKER.match(entry):
            blocks.end(entry)
        elif entry:
            blocks.consume(entry, row.get("at"))
    return blocks.finish()


def _is_hand_entry(entry: str) -> bool:
    return entry.startswith(("Player stacks:", "Flop:", "Turn:", "River:", "Your hand is ", "Uncalled bet of ")) or bool(
        re.match(
            r'^"[^"]+" (?:posts (?:a |an )|folds\b|checks\b|calls \d|bets \d|raises to \d|'
            r'shows a |collected \d)',
            entry,
        )
    )
