"""Per-hand, read-only indexes over the canonical normalized action rows."""

from collections import Counter, defaultdict
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass
from itertools import islice, pairwise
from typing import Any, Generic, TypeVar, cast, overload

T = TypeVar("T")


class PrefixView(Sequence[T], Generic[T]):
    """A slice of shared action storage without copying each decision's prefix."""

    def __init__(self, rows: tuple[T, ...], positions: range):
        self._rows = rows
        self._positions = positions

    def __len__(self) -> int:
        return len(self._positions)

    def __iter__(self) -> Iterator[T]:
        positions = self._positions
        if positions.step > 0 and positions.start == 0 and positions.stop >= 0:
            return islice(self._rows, positions.start, positions.stop, positions.step)
        # A sliced prefix can start deep in a long hand. Index the tuple
        # directly so iteration does not walk and discard the earlier rows.
        return (self._rows[index] for index in positions)

    @overload
    def __getitem__(self, index: int) -> T: ...

    @overload
    def __getitem__(self, index: slice) -> "PrefixView[T]": ...

    def __getitem__(self, index: int | slice) -> T | "PrefixView[T]":
        position = self._positions[index]
        if isinstance(position, range):
            return PrefixView(self._rows, position)
        return self._rows[position]


@dataclass(frozen=True)
class IndexedAction:
    hand_id: int
    player: str
    street: int
    street_index: int
    action_no: int | None
    source: Any

    @property
    def is_draw(self) -> bool:
        return str(self.source.get("actionType") or "").casefold() in {"discards", "stands pat"}


@dataclass(frozen=True)
class ActionCutoff:
    hand_end: int
    street: int
    street_end: int


class ResearchActionIndex:
    """Index rows already normalized by the canonical situation producer.

    A missing or ambiguous source number makes all later cutoffs unavailable.
    The source row is retained for consumers that need wager or exposure facts.
    """

    def __init__(self, hand_id: int, rows: Sequence[dict[str, Any]]):
        numbers = [row.get("_sourceActionNo", row.get("actionNo")) for row in rows]
        counts = Counter(n for n in numbers if isinstance(n, int) and not isinstance(n, bool) and n > 0)
        # Reliable global numbers establish order even when storage is shuffled.
        ordered: Iterable[tuple[Any, dict[str, Any]]]
        if len(counts) == len(rows) and all(count == 1 for count in counts.values()):
            # Every source number is a unique positive integer in this branch.
            valid_numbers = cast(list[int], numbers)
            pairs = zip(valid_numbers, rows, strict=True)
            ordered = pairs if all(a < b for a, b in pairwise(valid_numbers)) else sorted(pairs, key=lambda item: item[0])
            ordered_identity = True
        else:
            ordered = zip(numbers, rows, strict=True)
            known = [number for number in numbers if isinstance(number, int) and not isinstance(number, bool)
                     and number > 0 and counts[number] == 1]
            ordered_identity = all(a < b for a, b in pairwise(known))
        street_rows: dict[int, list[IndexedAction]] = defaultdict(list)
        events: list[IndexedAction] = []
        self._cutoffs = {}
        proven = ordered_identity and isinstance(hand_id, int) and not isinstance(hand_id, bool) and hand_id > 0
        for number, row in ordered:
            valid = isinstance(number, int) and not isinstance(number, bool) and number > 0 and counts[number] == 1
            raw_street = row.get("street")
            street_valid = isinstance(raw_street, int) and not isinstance(raw_street, bool) and raw_street >= -1
            street = raw_street if street_valid else -1
            raw_player = row.get("player")
            player = raw_player if isinstance(raw_player, str) else ""
            proven = proven and valid and street_valid and bool(player.strip())
            event = IndexedAction(hand_id, player, street, len(street_rows[street]), number if valid else None, row)
            if proven and player:
                key = (hand_id, player, street, event.street_index, number)
                self._cutoffs[key] = ActionCutoff(len(events), street, event.street_index)
            events.append(event)
            street_rows[street].append(event)
        self.events = tuple(events)
        self.streets = {street: tuple(items) for street, items in street_rows.items()}

    def cutoff(self, key: tuple[int, str, int, int, int]) -> ActionCutoff | None:
        if not isinstance(key, tuple) or len(key) != 5:
            return None
        if not isinstance(key[1], str) or not key[1].strip():
            return None
        if any(not isinstance(key[i], int) or isinstance(key[i], bool) for i in (0, 2, 3, 4)):
            return None
        if key[0] <= 0 or key[2] < -1 or key[3] < 0 or key[4] <= 0:
            return None
        return self._cutoffs.get(key)

    def before_hand(self, key: tuple[int, str, int, int, int]) -> PrefixView[IndexedAction] | None:
        cutoff = self.cutoff(key)
        return PrefixView(self.events, range(cutoff.hand_end)) if cutoff else None

    def before_street(self, key: tuple[int, str, int, int, int]) -> PrefixView[IndexedAction] | None:
        cutoff = self.cutoff(key)
        return PrefixView(self.streets[cutoff.street], range(cutoff.street_end)) if cutoff else None
