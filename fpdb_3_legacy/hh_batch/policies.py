"""Contributor privacy choices and local preview annotations (#1628).

This describes and validates policy. A batch must still apply the transformations
and pass the independent validator before it can be exported.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum

from . import encoding


class PolicyError(ValueError):
    """A redacted policy error safe for a status response."""


class Category(StrEnum):
    NAMES = "names"
    HERO = "hero"
    HAND_IDS = "hand_ids"
    TOURNAMENT_IDS = "tournament_ids"
    TABLE_IDS = "table_ids"
    METADATA = "metadata"
    CHAT = "chat"
    TIME = "time"
    CARDS = "cards"
    ACTIONS = "actions"
    STAKES = "stakes"
    PRIZES = "prizes"


class Treatment(StrEnum):
    REQUIRED = "required"
    CONFIGURABLE = "configurable"
    RETAINED = "retained"
    UNSUPPORTED = "unsupported"


@dataclass(frozen=True)
class Rule:
    category: Category
    treatment: Treatment
    explanation: str


@dataclass(frozen=True)
class ContributorPolicy:
    """The first supported contributor profile and its field-level choices."""

    profile: str
    time_shift_seconds: int | None = None

    def rules(self) -> tuple[Rule, ...]:
        """Return the controls and explanations for local review."""
        if self.profile != "pokerstars_tournament_en":
            raise PolicyError("unsupported contributor profile")
        return _RULES


_RULES = (
    Rule(Category.NAMES, Treatment.REQUIRED, "Player names identify participants."),
    Rule(Category.HERO, Treatment.REQUIRED, "The account identity must be masked."),
    Rule(Category.HAND_IDS, Treatment.REQUIRED, "Hand identifiers can link to original hands."),
    Rule(Category.TOURNAMENT_IDS, Treatment.REQUIRED, "Tournament identifiers can link to the original event."),
    Rule(Category.TABLE_IDS, Treatment.REQUIRED, "Table identifiers can link to the original table."),
    Rule(Category.METADATA, Treatment.REQUIRED, "Requester, account and path information can identify a player."),
    Rule(Category.CHAT, Treatment.REQUIRED, "Chat and free text can contain personal information."),
    Rule(
        Category.TIME,
        Treatment.CONFIGURABLE,
        "A consistent shift preserves intervals. Unshifted times remain identifying.",
    ),
    Rule(Category.CARDS, Treatment.RETAINED, "Cards are needed for analysis and can identify distinctive hands."),
    Rule(Category.ACTIONS, Treatment.RETAINED, "Action order is preserved and may identify distinctive play."),
    Rule(Category.STAKES, Treatment.RETAINED, "Stakes are preserved and may help identify an event."),
    Rule(Category.PRIZES, Treatment.RETAINED, "Prizes are preserved and may help identify an event."),
)


def contributor_policy(
    profile: str, choices: Mapping[str, object] | None = None, *, time_shift_seconds: int | None = None
) -> ContributorPolicy:
    """Validate UI, restored preference or worker choices using the same rules.

    Only the time shift is configurable. Required masks cannot be disabled.
    """
    policy = ContributorPolicy(profile, time_shift_seconds)
    rules = {rule.category.value: rule.treatment for rule in policy.rules()}
    if time_shift_seconds is not None and type(time_shift_seconds) is not int:
        raise PolicyError("invalid time shift")
    if choices is not None and not isinstance(choices, Mapping):
        raise PolicyError("unsupported privacy choice")
    for category, enabled in (choices or {}).items():
        if category not in rules or type(enabled) is not bool:
            raise PolicyError("unsupported privacy choice")
        treatment = rules[category]
        if treatment == Treatment.REQUIRED and not enabled:
            raise PolicyError("required protection cannot be disabled")
        if treatment == Treatment.RETAINED and enabled:
            raise PolicyError("retained field cannot be masked")
        if treatment == Treatment.CONFIGURABLE and enabled != (time_shift_seconds is not None):
            raise PolicyError("time choice requires a matching shift")
    return policy


def eligible_choices(profile: str) -> tuple[Category, ...]:
    """Categories that a Select all control may change."""
    return tuple(
        rule.category for rule in ContributorPolicy(profile).rules() if rule.treatment == Treatment.CONFIGURABLE
    )


@dataclass(frozen=True)
class PreviewSpan:
    """Output-relative UTF-16 offsets suitable for QTextCursor."""

    category: Category
    start: int
    end: int


@dataclass(frozen=True)
class LocalPreview:
    """Sensitive output text stays out of representations and status metadata."""

    text: str = field(repr=False)
    spans: tuple[PreviewSpan, ...]
    counts: tuple[tuple[Category, int], ...]
    removed_lines: tuple[tuple[Category, int], ...]
    removed_positions: tuple[int, ...] = ()


class PreviewWriter:
    """Build annotations as masked output is written, without source values."""

    def __init__(self) -> None:
        self._parts: list[str] = []
        self._offset = 0
        self._spans: list[tuple[Category, int, int]] = []
        self._counts: Counter[Category] = Counter()
        self._removed: Counter[Category] = Counter()
        self._removed_positions: list[int] = []

    def _append(self, text: str) -> int:
        self._parts.append(text)
        self._offset += len(text)
        return self._offset

    def unchanged(self, text: str) -> None:
        """Append already approved output text."""
        self._append(text)

    @staticmethod
    def _check_category(category: Category) -> None:
        if not isinstance(category, Category):
            raise PolicyError("unsupported preview category")
        rule = next(rule for rule in _RULES if rule.category == category)
        if rule.treatment not in (Treatment.REQUIRED, Treatment.CONFIGURABLE):
            raise PolicyError("retained field cannot be masked")

    def masked(self, category: Category, replacement: str) -> None:
        """Append a replacement and record its output span."""
        self._check_category(category)
        start = self._offset
        end = self._append(replacement)
        self._counts[category] += 1
        if start != end:
            self._spans.append((category, start, end))

    def removed_line(self, category: Category, *, source_line: int | None = None) -> None:
        """Record a removed source line without retaining its contents."""
        self._check_category(category)
        self._removed[category] += 1
        self._counts[category] += 1
        if source_line is not None:
            self._removed_positions.append(source_line)

    def finish(self) -> LocalPreview:
        """Return a local preview. Only counts belong in progress messages."""
        raw = "".join(self._parts)
        # QTextDocument normalizes CRLF and CR. Map source character boundaries
        # to UTF-16 positions in that normalized local preview.
        boundaries = sorted({point for _, start, end in self._spans for point in (start, end)})
        positions = {}
        previous = position = 0
        for boundary in boundaries:
            segment = raw[previous:boundary]
            if previous and raw[previous - 1] == "\r" and segment.startswith("\n"):
                segment = segment[1:]
            normalized = segment.replace("\r\n", "\n").replace("\r", "\n")
            position += len(normalized.encode("utf-16-le")) // 2
            positions[boundary] = position
            previous = boundary
        text = raw.replace("\r\n", "\n").replace("\r", "\n")
        spans = tuple(PreviewSpan(category, positions[start], positions[end]) for category, start, end in self._spans)
        return LocalPreview(text, spans, tuple(sorted(self._counts.items())), tuple(sorted(self._removed.items())),
                            tuple(self._removed_positions))


def decode_source(raw: bytes) -> str:
    """Decode contributor histories using the shared strict policy."""
    return encoding.decode_source(raw)


def encode_output(text: str) -> bytes:
    return text.encode("utf-8")


def policy_for(room: str):
    """Create one stateful policy per batch."""
    from .contracts import BatchError
    from .policy_pokerstars import PokerStarsPolicy

    if room != "PokerStars":
        raise BatchError("privacy.room_not_supported")
    return PokerStarsPolicy()
