"""The dynamic replay HUD as data: what a seat shows, in which state, and where (#986).

The Replayer draws a frame of a hand from the past; the dynamic HUD shows, next
to every seat, the tendencies that player had **before the hand was dealt**
(#983). The facts come from two modules that already exist and are consumed
here, never re-derived:

* :mod:`fpdb_3_legacy.replay_context` (#984) says which action the frame waits
  for and what was known at that instant -- the actor, its canonical situation,
  the table, the immutable per-frame context;
* :mod:`fpdb_3_legacy.hud_point_in_time` (#985) answers the statistics over the
  hands strictly before the replayed hand, with an explicit state per value.

This module is the third layer: it turns one frame's context plus the readouts
of the seats into the small presentation model the Replayer paints -- blocks,
cells, and the header that says what the numbers are -- and it places those
blocks around the seats. It has no Qt and no database, so a test can state what
a frame shows without a window, and ``paintEvent`` never has to decide anything.

What it refuses to do
---------------------

* **No fallback to current statistics.** A seat with no readout is ``loading``,
  ``no sample`` or ``error``; it is never quietly answered from the live HUD's
  rollup, and a hand with no start time has no cutoff at all (``no_cutoff``)
  rather than a population anchored on "now".
* **No borrowed context.** Only the acting seat is given the contextual block,
  through :meth:`ReplayContext.hud_for`, which answers for the actor alone. A
  folded or waiting seat gets its core block; a seat whose situation the
  contract could not derive says so.
* **No invented number.** A stat the inventory cannot state for this population
  is rendered with the HUD's own unavailable mark and the reason behind it
  (:data:`~fpdb_3_legacy.hud_presentation.UNAVAILABLE_TEXT`), which is what
  distinguishes "never had the chance" from "0".

Placement
---------

:func:`place_blocks` decides where each block goes, from the seat geometry the
Replayer already computed (:class:`GuiReplayer.ReplayLayout`, #872), the canvas,
and the rects the frame must keep clear -- the felt, the board, the pot, the
cards, the other seats. It tries four anchors per seat, then the block's compact
form, and reports the seats it could not place so the Replayer can show them in
the inspector: a crowded nine-max table degrades to the panel rather than
covering the cards or the chips it is about.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from functools import cache
from typing import Any, Final

from .analytics_definitions import DisplaySpec
from .hud_point_in_time import RECONSTRUCTED_LABEL, PointInTimeStats
from .hud_presentation import (
    PANEL_TITLE_BG,
    ROLE_CONTEXTUAL,
    ROLE_CORE,
    ROLE_SAMPLE,
    SAMPLE_HIGH,
    SAMPLE_LOW,
    UNAVAILABLE_TEXT,
    panel_title,
)
from .hud_situation import HudSituationContext
from .i18n import N_
from .i18n import gettext as _
from .localized_formats import format_currency, format_datetime, format_number
from .replay_context import (
    PHASE_PRE_ACTION,
    SEAT_ACTOR,
    SEAT_FOLDED,
    SEAT_IN_HAND,
    ReplayContext,
)
from .replay_population import WINDOW_ALL, ReplayPopulationSpec
from .replay_stat_inventory import (
    AVAILABLE,
    FACTS_CONTEXT,
    FACTS_MANUAL,
    MANUAL_STATS,
    MISSING,
    STALE,
    UNIT_BP,
    UNIT_CENTS,
    UNIT_COUNT,
    UNSUPPORTED,
    StatEntry,
    StatReading,
    inventory,
)

# -- the states a block, a seat or the whole panel can be in -----------------

#: The control is off: nothing is read and nothing is shown.
HUD_OFF: Final = "off"
#: The read for this seat is in flight.
HUD_LOADING: Final = "loading"
#: A value was read and at least one cell has one.
HUD_READY: Final = "ready"
#: The population holds no hand or no opportunity before the cutoff.
HUD_NO_SAMPLE: Final = "no_sample"
#: Nothing computes this for this population (or this hand's variant).
HUD_UNSUPPORTED: Final = "unsupported"
#: The read failed; the reason is kept.
HUD_ERROR: Final = "error"
#: The replayed hand has no start time, so there is no cutoff to anchor on.
HUD_NO_CUTOFF: Final = "no_cutoff"
#: A live session is known to be in progress: the post-session panel stays shut.
HUD_REFUSED: Final = "refused"

#: The states in which a block is painted rather than replaced by a note. A block
#: with no number is still drawn: its cells read "–" and its reason says why, which
#: is the explicit unavailable state the panel promises -- silence would leave the
#: seat looking like one the panel had nothing to say about.
_DRAWN_STATES: Final = frozenset({HUD_READY, HUD_LOADING, HUD_NO_SAMPLE, HUD_UNSUPPORTED})

#: How each state reads in the panel's own line, when it is not ``ready``.
STATE_LABELS: Final[dict[str, str]] = {
    HUD_OFF: N_("dynamic HUD off"),
    HUD_LOADING: N_("reading..."),
    HUD_NO_SAMPLE: N_("no hand of this population before the cutoff"),
    HUD_UNSUPPORTED: N_("not computable before the cutoff"),
    HUD_ERROR: N_("the read failed"),
    HUD_NO_CUTOFF: N_("this hand has no start time, so there is no cutoff"),
    HUD_REFUSED: N_("kept shut while a session is in progress"),
}

#: The stats a seat shows whatever its profile, in inventory order: the handful
#: that describe a player at all (``hands``, ``vpip``, ``pfr``, a 3-bet).
CORE_STATS: Final[tuple[str, ...]] = ("hands", "vpip", "pfr", "three_bet")

#: The live HUD's stat names that a point-in-time population can answer, mapped
#: to the inventory's names (``replay_stat_inventory``). The HUD calls a 3-bet
#: ``three_B`` and a flop continuation bet ``cb1``; the inventory keeps the
#: vocabulary ``HandsPlayers`` and the analytics definitions use. Only names
#: whose formula was checked against ``Stats`` are listed: a profile stat with no
#: entry here is shown as unavailable, never as a statistic that merely shares
#: its name.
HUD_STAT_ALIASES: Final[dict[str, str]] = {
    "hands seen": "hands",
    "n": "hands",
    "starthands": "hands",
    "vpip": "vpip",
    "pfr": "pfr",
    "three_B": "three_bet",
    "f_3bet": "fold_to_three_bet",
    "cb1": "cbet_flop",
    "cbet_flop": "cbet_flop",
    "f_cb1": "fold_to_cbet_flop",
    "saw_f": "saw_flop",
    "wtsd": "wtsd",
    "wmsd": "won_at_showdown",
    "totalprofit": "profit",
}

#: How a rate and a count print: through the analytics display contract, with the
#: one decimal a HUD cell uses for a percentage (``Stats``' own ``:.1f``), so a
#: point-in-time cell and a live cell read the same number the same way.
_RATE_FORMAT: Final = DisplaySpec(fmt="percentage", precision=1)
_COUNT_FORMAT: Final = DisplaySpec(fmt="count")

#: The street names the situation model uses, and their translated labels.
_STREETS: Final[dict[str, str]] = {
    "preflop": N_("Preflop"),
    "flop": N_("Flop"),
    "turn": N_("Turn"),
    "river": N_("River"),
}

# -- geometry ----------------------------------------------------------------

#: The space left between a block and the seat or block it sits against.
HUD_BLOCK_GAP: Final = 6.0
#: The space a block keeps from the canvas edges.
HUD_CANVAS_MARGIN: Final = 6.0
#: Above this share of seats that fit nowhere, the panel moves to the inspector
#: whole rather than showing a handful of blocks and a list of the others.
HUD_INSPECTOR_FRACTION: Final = 0.5
#: How many statistics a block shows beside its seat. A profile can name a dozen;
#: the block is an anchor, not a table, and the inspector lists them all.
HUD_BLOCK_MAX_ROWS: Final = 4


@dataclass(frozen=True)
class HudRect:
    """A rectangle in the canvas's own logical pixels."""

    x: float
    y: float
    width: float
    height: float

    @property
    def right(self) -> float:
        """The right edge, exclusive."""
        return self.x + self.width

    @property
    def bottom(self) -> float:
        """The bottom edge, exclusive."""
        return self.y + self.height

    @property
    def center_x(self) -> float:
        """The horizontal middle."""
        return self.x + self.width / 2

    @property
    def center_y(self) -> float:
        """The vertical middle."""
        return self.y + self.height / 2

    def intersects(self, other: HudRect) -> bool:
        """Whether two rectangles share a pixel."""
        return self.x < other.right and other.x < self.right and self.y < other.bottom and other.y < self.bottom

    def inflated(self, pad: float) -> HudRect:
        """The same rectangle grown by ``pad`` on every side."""
        return HudRect(self.x - pad, self.y - pad, self.width + pad * 2, self.height + pad * 2)

    def as_dict(self) -> dict[str, float]:
        """The rectangle as data, for a test or a log line."""
        return {
            "x": round(self.x, 1),
            "y": round(self.y, 1),
            "width": round(self.width, 1),
            "height": round(self.height, 1),
        }


@dataclass(frozen=True)
class BlockSize:
    """How much room one block needs, measured from its text by the painter."""

    width: float
    height: float
    #: The height of the one-line form: its title and its sample, nothing else.
    compact_height: float


@dataclass(frozen=True)
class SeatSlot:
    """Where a seat already draws: the geometry a block must not cover."""

    player: str
    panel: HudRect
    cards: HudRect
    #: True when the seat sits in the lower half of the table, so its block
    #: prefers the room below it; the reverse above.
    below_table_centre: bool = False
    #: True when the seat sits on the right of the table.
    right_of_table_centre: bool = False

    @property
    def obstacles(self) -> tuple[HudRect, HudRect]:
        """The two rectangles this seat already occupies."""
        return (self.panel, self.cards)

    @property
    def top(self) -> float:
        """The highest edge of the seat, cards included."""
        return min(self.panel.y, self.cards.y)

    @property
    def bottom(self) -> float:
        """The lowest edge of the seat, cards included."""
        return max(self.panel.bottom, self.cards.bottom)


@dataclass(frozen=True)
class PlacedBlock:
    """One block, where it goes and in which form."""

    player: str
    rect: HudRect
    compact: bool

    def as_dict(self) -> dict[str, Any]:
        """The placement as data."""
        return {"player": self.player, "compact": self.compact, **self.rect.as_dict()}


@dataclass(frozen=True)
class Placement:
    """Where every block of one frame goes, and what could not be placed.

    ``in_inspector`` names the seats whose block had no room; ``inspector_only``
    says the panel is in the inspector and nowhere else, which is what a crowded
    nine-max table gets instead of a mosaic of half-covered blocks.
    """

    blocks: tuple[PlacedBlock, ...] = ()
    in_inspector: tuple[str, ...] = ()
    inspector_only: bool = False

    @property
    def compact_count(self) -> int:
        """How many blocks had to fall back to their one-line form."""
        return sum(1 for block in self.blocks if block.compact)

    def block_for(self, player: str) -> PlacedBlock | None:
        """The block of one seat, if it is on the table."""
        return next((block for block in self.blocks if block.player == player), None)


def place_blocks(
    slots: Sequence[SeatSlot],
    sizes: Mapping[str, BlockSize],
    *,
    canvas: HudRect,
    obstacles: Iterable[HudRect] = (),
    gap: float = HUD_BLOCK_GAP,
    margin: float = HUD_CANVAS_MARGIN,
    reserved_top: float = 0.0,
    inspector_fraction: float = HUD_INSPECTOR_FRACTION,
) -> Placement:
    """Lay the blocks around their seats, or say where they could not go.

    Four anchors per seat are tried in order -- beyond the seat (away from the
    table), then above it and below it -- first at full height and then in the
    one-line form. A candidate must stay inside the canvas, below
    ``reserved_top`` (the hand's own header) and clear of everything already
    drawn or placed: the felt, the board, the pot, the cards and the other
    seats, so a block never covers what it describes.

    A seat that fits nowhere is reported in :attr:`Placement.in_inspector`; when
    that happens to more than ``inspector_fraction`` of the seats, the whole
    panel goes to the inspector and ``inspector_only`` says so.
    """
    bounds = HudRect(canvas.x, canvas.y, canvas.width, canvas.height)
    # The canvas edges are a membership test (``_inside``), not an obstacle: a box
    # that must not intersect the canvas would reject every placement.
    taken: list[HudRect] = [rect.inflated(gap / 2) for rect in obstacles]
    for slot in slots:
        taken.extend(rect.inflated(gap / 2) for rect in slot.obstacles)
    placed: list[PlacedBlock] = []
    missing: list[str] = []
    for slot in slots:
        size = sizes.get(slot.player)
        if size is None:
            continue
        block = _first_fit(slot, size, taken, bounds=bounds, gap=gap, margin=margin, reserved_top=reserved_top)
        if block is None:
            missing.append(slot.player)
            continue
        placed.append(block)
        taken.append(block.rect.inflated(gap / 2))
    if missing and len(missing) / len(slots) > inspector_fraction:
        return Placement(blocks=(), in_inspector=tuple(slot.player for slot in slots), inspector_only=True)
    return Placement(blocks=tuple(placed), in_inspector=tuple(missing))


def _candidates(slot: SeatSlot, width: float, height: float, gap: float) -> list[HudRect]:
    """The places a block of that size would go for this seat, best first.

    The first anchor is beside the seat's own name plate, on the side facing the
    table: that is the room a table always leaves empty, and it keeps the block
    next to the player it describes. The next two carry on around the seat --
    below a bottom seat and above a top one, then back toward the felt -- and the
    last one is the far side, outside the table, where a narrow window has no room.
    """
    panel = slot.panel
    left = panel.center_x - width / 2
    if slot.right_of_table_centre:
        toward_centre_x, away_x = panel.x - width - gap, panel.right + gap
    else:
        toward_centre_x, away_x = panel.right + gap, panel.x - width - gap
    below = HudRect(left, slot.bottom + gap, width, height)
    above = HudRect(left, slot.top - gap - height, width, height)
    # A seat in the table's lower half carries on below itself, an upper one above:
    # the space that leaves the felt alone comes first.
    return [
        HudRect(toward_centre_x, panel.center_y - height / 2, width, height),
        *((below, above) if slot.below_table_centre else (above, below)),
        HudRect(away_x, panel.center_y - height / 2, width, height),
    ]


def _first_fit(
    slot: SeatSlot,
    size: BlockSize,
    taken: Sequence[HudRect],
    *,
    bounds: HudRect,
    gap: float,
    margin: float,
    reserved_top: float,
) -> PlacedBlock | None:
    """The first candidate of ``slot`` that is on screen and clear of everything."""
    for compact, height in ((False, size.height), (True, size.compact_height)):
        for candidate in _candidates(slot, size.width, height, gap):
            if not _inside(candidate, bounds, margin=margin, reserved_top=reserved_top):
                continue
            if any(candidate.intersects(rect) for rect in taken):
                continue
            return PlacedBlock(slot.player, candidate, compact)
    return None


def _inside(rect: HudRect, bounds: HudRect, *, margin: float, reserved_top: float) -> bool:
    """Whether a rectangle stays inside the canvas, clear of its header and edges."""
    return (
        rect.x >= bounds.x + margin
        and rect.right <= bounds.right - margin
        and rect.y >= bounds.y + max(margin, reserved_top)
        and rect.bottom <= bounds.bottom - margin
    )


# -- the profile -------------------------------------------------------------


@dataclass(frozen=True)
class HudStat:
    """One stat a profile shows: its inventory name, its label, its family."""

    name: str
    label: str
    family: str

    @property
    def contextual(self) -> bool:
        """Whether the value is read from the analytics tables."""
        return self.family == FACTS_CONTEXT


@dataclass(frozen=True)
class HudProfile:
    """A HUD profile as the replayer reads it: the stats of one stat set.

    ``name`` is the stat set's own name, so the selector offers exactly the
    profiles the live HUD offers. ``core`` is what every seat shows; a stat set
    with no manual stat of its own falls back to :data:`CORE_STATS`, because a
    seat with no number at all says nothing.
    """

    name: str
    core: tuple[HudStat, ...] = ()
    contextual: tuple[HudStat, ...] = ()
    #: The profile's stats that this population cannot state, with the reason --
    #: shown once, in the inspector, rather than repeated on every seat.
    unsupported: tuple[tuple[str, str], ...] = ()

    def names(self) -> tuple[str, ...]:
        """Every inventory name this profile reads."""
        return tuple(dict.fromkeys(stat.name for stat in (*self.core, *self.contextual)))


def resolve_profile(
    name: str,
    hud_names: Sequence[str],
    *,
    inventory_names: Sequence[str] | None = None,
) -> HudProfile:
    """The profile ``name`` as the replayer shows it, from a stat set's stats.

    ``hud_names`` are the ``_stat_name`` values of the stat set, in its own
    order. They are mapped through :data:`HUD_STAT_ALIASES`; a name that is
    itself an inventory entry (an analytics definition, or a manual stat) is
    taken as it is. Everything else is kept with its reason, so a profile that
    shows ``ffreq1`` says why that cell cannot be answered rather than printing
    an unrelated number under the label.
    """
    answered = _inventory_entries() if inventory_names is None else frozenset(inventory_names)
    core: list[HudStat] = []
    contextual: list[HudStat] = []
    unsupported: list[tuple[str, str]] = []
    for hud_name in hud_names:
        stat = _inventory_stat(HUD_STAT_ALIASES.get(hud_name, hud_name), answered)
        if stat is None:
            unsupported.append((hud_name, _("no point-in-time statistic answers {name}").format(name=hud_name)))
        elif stat.contextual:
            contextual.append(stat)
        else:
            core.append(stat)
    if not core:
        core = [stat for stat in (_inventory_stat(core_name, answered) for core_name in CORE_STATS) if stat is not None]
    return HudProfile(
        name=name,
        core=tuple(dict.fromkeys(core)),
        contextual=tuple(dict.fromkeys(contextual)),
        unsupported=tuple(unsupported),
    )


@cache
def _inventory_entries() -> frozenset[str]:
    """Every name the point-in-time inventory can answer, read once per process."""
    return frozenset(entry.name for entry in inventory())


def _inventory_stat(name: str, answered: frozenset[str]) -> HudStat | None:
    """The inventory entry of one name, or ``None`` when nothing answers it."""
    manual = MANUAL_STATS.get(name)
    if manual is not None:
        return HudStat(name=manual.name, label=manual.label, family=FACTS_MANUAL)
    if name not in answered:
        return None
    entry: StatEntry | None = next((entry for entry in inventory() if entry.name == name), None)
    if entry is None:
        return None
    return HudStat(name=entry.name, label=entry.label, family=entry.family)


# -- the presentation --------------------------------------------------------


@dataclass(frozen=True)
class HudCell:
    """One number of a block: its label, its text, and what colours it."""

    name: str
    label: str
    text: str
    role: str = ROLE_CORE
    #: ``low``, ``mid``, ``high`` or ``""``: the sample band, which colours the
    #: cell without changing the number.
    tone: str = ""
    #: Why the value is what it is -- the sample, or the reason there is none.
    tip: str = ""
    availability: str = AVAILABLE

    def as_dict(self) -> dict[str, Any]:
        """The cell as data, for a test or a diagnostic dump."""
        return {
            "name": self.name,
            "label": self.label,
            "text": self.text,
            "role": self.role,
            "tone": self.tone,
            "availability": self.availability,
            "tip": self.tip,
        }


@dataclass(frozen=True)
class HudBlock:  # pylint: disable=too-many-instance-attributes  # one panel of one seat
    """One seat's panel: a title, its cells, and where they come from."""

    role: str
    title: str
    cells: tuple[HudCell, ...] = ()
    #: The one-line form the placement falls back to: the sample, said plainly.
    compact_cells: tuple[HudCell, ...] = ()
    state: str = HUD_READY
    reason: str = ""
    title_background: str = PANEL_TITLE_BG

    @property
    def drawn(self) -> bool:
        """Whether the block has any cell to draw, a number or the mark for its absence.

        A block with no cell at all -- a folded seat's -- draws nothing: its name
        plate already says it folded, and a tag repeating it would say nothing
        about the player's tendencies.
        """
        return self.state in _DRAWN_STATES and bool(self.cells or self.compact_cells)

    def rows(self, *, compact: bool) -> tuple[HudCell, ...]:
        """The cells a block draws, in the form the placement gave it.

        Beside its seat a block shows its first :data:`HUD_BLOCK_MAX_ROWS`
        statistics and the sample they were counted over: the seat is what the
        frame is about, and a profile that names twelve numbers would otherwise
        grow a block taller than the table. The inspector lists the rest.
        """
        if not self.drawn:
            return ()
        if compact:
            return self.compact_cells
        return (*self.cells[:HUD_BLOCK_MAX_ROWS], *self.compact_cells)


@dataclass(frozen=True)
class HudSeat:
    """What one seat shows, and what the frame says it is doing."""

    player: str
    seat: int | None
    status: str
    hero: bool
    block: HudBlock
    state: str
    reason: str = ""
    #: The hands the seat's block was counted over, or ``None`` when nothing was read.
    sample: int | None = None

    @property
    def acting(self) -> bool:
        """Whether this is the seat whose decision the frame waits for."""
        return self.status == SEAT_ACTOR


@dataclass(frozen=True)
class HudHeader:
    """What the numbers are: the cutoff, the population, the profile, and the caveat."""

    cutoff: datetime | None
    cutoff_text: str
    profile: str
    population: str
    label: str
    state: str
    reason: str = ""

    def line(self) -> str:
        """The one line the canvas shows with the blocks."""
        parts = [self.cutoff_text or _("no cutoff"), self.profile, self.label]
        return " · ".join(part for part in parts if part)


@dataclass(frozen=True)
class ReplayHudView:  # pylint: disable=too-many-instance-attributes  # one frame is one record
    """Everything one frame shows, and nothing the painter has to work out."""

    state: str
    generation: int
    hand_key: str | None
    frame_index: int | None
    profile: str
    header: HudHeader
    seats: tuple[HudSeat, ...] = ()
    panel_id: str = ""
    notes: tuple[str, ...] = ()

    @property
    def visible(self) -> bool:
        """Whether the canvas draws any block at all.

        A panel whose own state says there is nothing to show -- no sample, an
        unsupported profile, an error -- leaves the table alone and says so in its
        status line and in the inspector. Only a panel that has numbers, or is
        still reading them, puts blocks beside the seats; a seat that alone has no
        number still draws its block, with "–" where the value would be.
        """
        if self.state not in (HUD_READY, HUD_LOADING):
            return False
        return any(seat.block.drawn for seat in self.seats)

    @property
    def sample(self) -> int | None:
        """The smallest sample of the seats shown, which is the one to trust least."""
        samples = [seat.sample for seat in self.seats if seat.sample is not None]
        return min(samples) if samples else None

    def seat(self, player: str) -> HudSeat | None:
        """One seat of the view, or ``None`` when it is not at the table."""
        return next((seat for seat in self.seats if seat.player == player), None)

    def status_line(self) -> str:
        """The line the window shows: the cutoff, the population, the profile, the sample, and why.

        It is the panel's contract in one sentence -- what instant the numbers
        stop at (#985), which hands they were counted over, which profile read
        them, how many hands that leaves, and that they are a reconstruction.
        A state that is not ``ready`` takes its label's place, with the reason
        behind it, so a reader is never left looking at numbers whose caveat is
        in a tooltip.
        """
        parts = [self.header.cutoff_text or _("no cutoff"), self.header.profile]
        parts.append(self.header.population)
        sample = self.sample
        if sample is not None:
            parts.append(_("n={sample}").format(sample=format_number(sample, 0)))
        if self.state != HUD_READY:
            parts.append(_(STATE_LABELS[self.state]))
            parts.append(self.header.reason)
        parts.append(self.header.label)
        return " · ".join(part for part in parts if part)

    def as_dict(self) -> dict[str, Any]:
        """The view as data, for a test or a diagnostic dump."""
        return {
            "state": self.state,
            "generation": self.generation,
            "hand_key": self.hand_key,
            "frame_index": self.frame_index,
            "profile": self.profile,
            "panel": self.panel_id,
            "header": {
                "cutoff": self.header.cutoff.isoformat() if self.header.cutoff else None,
                "profile": self.header.profile,
                "population": self.header.population,
                "label": self.header.label,
                "state": self.header.state,
                "reason": self.header.reason,
            },
            "seats": [
                {
                    "player": seat.player,
                    "status": seat.status,
                    "state": seat.state,
                    "title": seat.block.title,
                    "cells": [cell.as_dict() for cell in seat.block.cells],
                }
                for seat in self.seats
            ],
            "notes": list(self.notes),
        }


def _sample_of(stats: PointInTimeStats | None) -> int | None:
    """The hands behind one readout, or ``None`` when nothing was read for it."""
    return None if stats is None else stats.population.coverage.hands


@dataclass(frozen=True)
class SeatReadout:
    """What was read for one seat: its core population and, for the actor, its spot."""

    core: PointInTimeStats | None = None
    contextual: PointInTimeStats | None = None

    @property
    def present(self) -> bool:
        """Whether any read answered."""
        return self.core is not None or self.contextual is not None


def sample_tone(sample: int | None) -> str:
    """Which band a sample falls in, as the HUD's own thresholds decide it."""
    if sample is None:
        return ""
    if sample < SAMPLE_LOW:
        return "low"
    if sample > SAMPLE_HIGH:
        return "high"
    return "mid"


def format_reading(reading: StatReading, currency: str = "") -> str:
    """One reading as the HUD prints it, in the inventory's own units.

    A rate is basis points and prints through the analytics display contract
    (``percentage``), a count through ``count``; money is cents and prints with
    the application's own currency format. A value that is not available prints
    the HUD's unavailable mark -- never a zero, which reads as "never did it".
    """
    if not reading.available or reading.value is None:
        return UNAVAILABLE_TEXT
    if reading.unit == UNIT_BP:
        return _RATE_FORMAT.render(reading.value / 100.0)
    if reading.unit == UNIT_COUNT:
        return _COUNT_FORMAT.render(reading.value)
    if reading.unit == UNIT_CENTS:
        return format_currency(reading.value / 100.0, currency or "USD")
    return format_number(reading.value, 2)


def describe_population(spec: ReplayPopulationSpec, *, long: bool = False) -> str:
    """The population a value was taken on, in the profile's own terms.

    Short for the canvas, which has one line; long for the inspector, which has
    to let a reader check that the sample is the one the profile promises -- the
    game, the limit, the currency, the blind band and the table-size band.
    """
    game, seat = spec.game, spec.seat
    window = spec.interval
    parts = [_("every stored hand before the cutoff") if window.kind == WINDOW_ALL else window.label]
    if long:
        game_parts = [game.category or _("any game"), game.limit_type or _("any limit")]
        if game.currency:
            game_parts.append(game.currency)
        if game.big_blind:
            game_parts.append(_("{blind} BB band").format(blind=format_number(game.big_blind / 100.0, 2)))
        parts.append(" · ".join(game_parts))
        parts.append(_("{low} to {high} seats").format(low=seat.seats_low, high=seat.seats_high))
    return " · ".join(part for part in parts if part)


def build_hud_view(  # pylint: disable=too-many-arguments,too-many-locals  # one frame's whole panel
    context: ReplayContext | None,
    *,
    profile: HudProfile,
    spec: ReplayPopulationSpec | None = None,
    readouts: Mapping[str, SeatReadout] | None = None,
    state: str = HUD_READY,
    reason: str = "",
    generation: int = 0,
    hand_key: str | None = None,
    currency: str = "",
    panel_id: str = "",
) -> ReplayHudView:
    """The panel of one frame: its header, one block per seat, and their states.

    ``state`` is the state of the read as a whole -- ``loading``, ``error``,
    ``refused``, ``no_cutoff`` -- and every seat inherits it unless its own
    readout says otherwise. The actor's block is the contextual one, taken from
    the frame's immutable context (:meth:`ReplayContext.hud_for`); every other
    seat shows its core block, and a folded seat never inherits the actor's spot.
    """
    seats_read = dict(readouts or {})
    population = spec or next((readout.core.spec for readout in seats_read.values() if readout.core is not None), None)
    header = _header(profile, population, state=state, reason=reason)
    if context is None:
        return ReplayHudView(
            state=HUD_UNSUPPORTED if state == HUD_READY else state,
            generation=generation,
            hand_key=hand_key,
            frame_index=None,
            profile=profile.name,
            header=header,
            notes=tuple(note for note in (reason,) if note),
        )
    seats = tuple(
        _seat_view(
            context,
            seat.name,
            profile,
            seats_read.get(seat.name),
            state=state,
            reason=reason,
            currency=currency,
            panel=panel_id,
        )
        for seat in context.seats
    )
    return ReplayHudView(
        state=_overall_state(state, seats),
        generation=generation,
        hand_key=hand_key,
        frame_index=context.frame_index,
        profile=profile.name,
        header=header,
        seats=seats,
        panel_id=panel_id,
        notes=tuple(note for note in (reason, *_diagnostic_notes(context)) if note),
    )


def _header(
    profile: HudProfile,
    spec: ReplayPopulationSpec | None,
    *,
    state: str,
    reason: str,
) -> HudHeader:
    """The line that says what the numbers are -- and, when there are none, why."""
    cutoff = spec.hand.cutoff if spec is not None else None
    return HudHeader(
        cutoff=cutoff,
        cutoff_text=format_datetime(cutoff, long=True) if cutoff is not None else "",
        profile=profile.name,
        population=describe_population(spec, long=True) if spec is not None else "",
        label=_(RECONSTRUCTED_LABEL),
        state=state,
        reason=reason,
    )


def _diagnostic_notes(context: ReplayContext) -> tuple[str, ...]:
    """What the context refuses, in words a reader can act on."""
    notes: list[str] = []
    if context.phase != PHASE_PRE_ACTION:
        notes.append(_("This frame waits for no decision, so no seat has a spot to show."))
    elif context.hud is None and context.next_action is not None:
        notes.append(_("This hand's variant has no positional situation model: only core statistics show."))
    return tuple(notes)


def _overall_state(state: str, seats: Sequence[HudSeat]) -> str:
    """The panel's state: the read's, unless the seats answered for themselves.

    A panel where one seat has no opportunity and another has nothing to say is
    a panel with no sample -- the state a reader can act on -- not one still
    loading, which is what a mixed set would otherwise be mistaken for.
    """
    if state != HUD_READY:
        return state
    states = {seat.state for seat in seats}
    if not states:
        return HUD_LOADING
    if HUD_READY in states:
        return HUD_READY
    if states == {HUD_LOADING}:
        return HUD_LOADING
    if HUD_NO_SAMPLE in states:
        return HUD_NO_SAMPLE
    if HUD_UNSUPPORTED in states:
        return HUD_UNSUPPORTED
    return HUD_LOADING


def _seat_view(  # pylint: disable=too-many-arguments,too-many-locals  # one seat is one record
    context: ReplayContext,
    player: str,
    profile: HudProfile,
    readout: SeatReadout | None,
    *,
    state: str,
    reason: str,
    currency: str,
    panel: str,
) -> HudSeat:
    """One seat's block: the actor's contextual panel, or the seat's core one."""
    seat = context.seat(player)
    status = seat.status if seat is not None else SEAT_IN_HAND
    number = seat.seat if seat is not None else None
    hero = bool(seat.is_hero) if seat is not None else False
    if status == SEAT_FOLDED:
        return HudSeat(
            player=player,
            seat=number,
            status=status,
            hero=hero,
            block=_folded_block(),
            state=HUD_UNSUPPORTED,
            reason=_("Folded: this seat has no decision in this frame."),
            sample=_sample_of(readout.core if readout is not None else None),
        )
    spot = context.hud_for(player) if status == SEAT_ACTOR else None
    core = _core_block(profile, readout, state=state, reason=reason, currency=currency)
    if spot is not None:
        contextual_state = state if state != HUD_READY else _contextual_state(profile, readout)
        return HudSeat(
            player=player,
            seat=number,
            status=status,
            hero=hero,
            block=_contextual_block(profile, spot, readout, state=state, reason=reason, currency=currency, panel=panel),
            state=contextual_state,
            reason=reason,
            sample=_sample_of(
                (readout.contextual or readout.core) if readout is not None else None
            ),
        )
    if status == SEAT_ACTOR:
        # The frame waits for this seat, but not on a decision the contract can
        # describe: a forced post, a draw, or a street still to be dealt.
        return HudSeat(
            player=player,
            seat=number,
            status=status,
            hero=hero,
            block=core,
            state=core.state,
            reason=reason or _("The next action is not a decision this hand can describe."),
            sample=_sample_of(readout.core if readout is not None else None),
        )
    return HudSeat(
        player=player,
        seat=number,
        status=status,
        hero=hero,
        block=core,
        state=core.state,
        reason=reason,
        sample=_sample_of(readout.core if readout is not None else None),
    )


def _cell(stat: HudStat, reading: StatReading | None, *, currency: str) -> HudCell:
    """One stat cell, whatever the read answered."""
    role = ROLE_CONTEXTUAL if stat.contextual else ROLE_CORE
    if reading is None:
        return HudCell(
            name=stat.name,
            label=stat.label,
            text=UNAVAILABLE_TEXT,
            role=role,
            availability=MISSING,
            tip=_("Not read yet for this seat."),
        )
    return HudCell(
        name=stat.name,
        label=stat.label,
        text=format_reading(reading, currency),
        role=role,
        tip=_reading_tip(reading),
        availability=reading.availability,
    )


def _reading_tip(reading: StatReading) -> str:
    """The tooltip of one value: its sample, or the reason it has none."""
    if not reading.available:
        return reading.reason or reading.availability
    if reading.sample is None:
        return reading.label
    return _("{label}: {sample} behind it").format(label=reading.label, sample=format_number(reading.sample, 0))


def _sample_cell(stats: PointInTimeStats | None) -> HudCell:
    """The sample line of a block, coloured by the HUD's own bands."""
    coverage = stats.population.coverage if stats is not None else None
    hands = coverage.hands if coverage is not None else None
    tip = _("Hands played before the cutoff")
    if coverage is not None and coverage.hands:
        tip = _("{hands} hands, {decisions} decisions before the cutoff").format(
            hands=format_number(coverage.hands, 0), decisions=format_number(coverage.decisions, 0)
        )
    return HudCell(
        name="sample",
        label="n",
        text=UNAVAILABLE_TEXT if hands is None else format_number(hands, 0),
        role=ROLE_SAMPLE,
        tone=sample_tone(hands),
        tip=tip,
    )


def _core_block(
    profile: HudProfile,
    readout: SeatReadout | None,
    *,
    state: str,
    reason: str,
    currency: str,
) -> HudBlock:
    """The block every seat shows: who the player is, in numbers."""
    stats = readout.core if readout is not None else None
    block_state = state if state != HUD_READY else _core_state(readout)
    return HudBlock(
        role=ROLE_CORE,
        title=_("Core"),
        cells=tuple(_cell(stat, _reading_of(stats, stat.name), currency=currency) for stat in profile.core),
        compact_cells=(_sample_cell(stats),),
        state=block_state,
        reason=reason or _block_reason(block_state),
    )


def _contextual_block(  # pylint: disable=too-many-arguments  # one panel needs its whole setting
    profile: HudProfile,
    spot: HudSituationContext,
    readout: SeatReadout | None,
    *,
    state: str,
    reason: str,
    currency: str,
    panel: str,
) -> HudBlock:
    """The actor's block: the spot the panel rules named, and the numbers that go with it."""
    stats = readout.contextual if readout is not None else None
    block_state = state if state != HUD_READY else _contextual_state(profile, readout)
    cells = tuple(_cell(stat, _reading_of(stats, stat.name), currency=currency) for stat in profile.contextual)
    if not cells:
        cells = (
            HudCell(
                name="",
                label=_("Context"),
                text=UNAVAILABLE_TEXT,
                role=ROLE_CONTEXTUAL,
                availability=UNSUPPORTED,
                tip=_("This profile names no contextual statistic for the query engine to count."),
            ),
        )
    return HudBlock(
        role=ROLE_CONTEXTUAL,
        title=panel_title(panel) if panel else _spot_title(spot),
        cells=cells,
        compact_cells=(_sample_cell(stats),),
        state=block_state,
        reason=reason or _block_reason(block_state),
    )


def _folded_block() -> HudBlock:
    """A folded seat's block: said in words, because it has no decision to show."""
    return HudBlock(
        role=ROLE_CORE,
        title=_("Folded"),
        cells=(),
        compact_cells=(),
        state=HUD_UNSUPPORTED,
        reason=_("Folded: this seat has no decision in this frame."),
    )


def _spot_title(spot: HudSituationContext) -> str:
    """The spot in words, when no panel rule named one."""
    street = (spot.street or "").lower()
    if street in _STREETS:
        return _("{street} · no panel rule").format(street=_(_STREETS[street]))
    return _("This spot")


def _reading_of(stats: PointInTimeStats | None, name: str) -> StatReading | None:
    """One value out of a readout, or ``None`` when the read did not ask for it."""
    if stats is None:
        return None
    return stats.values.get(name)


def _core_state(readout: SeatReadout | None) -> str:
    """Whether the core block has a value to show."""
    if readout is None or readout.core is None:
        return HUD_LOADING
    return _readout_state(readout.core)


def _contextual_state(profile: HudProfile, readout: SeatReadout | None) -> str:
    """Whether the actor's block has a value to show."""
    if not profile.contextual:
        return HUD_UNSUPPORTED
    if readout is None or readout.contextual is None:
        return HUD_LOADING
    return _readout_state(readout.contextual)


def _readout_state(stats: PointInTimeStats) -> str:
    """One readout's state, from the inventory's own availability vocabulary."""
    availability = {reading.availability for reading in stats.values.values()}
    if AVAILABLE in availability:
        return HUD_READY
    if availability & {UNSUPPORTED, STALE}:
        return HUD_UNSUPPORTED
    return HUD_NO_SAMPLE


def _block_reason(state: str) -> str:
    """Why a block has no number, in a sentence the reader can use."""
    if state == HUD_LOADING:
        return _("Reading the hands played before this one...")
    if state == HUD_NO_SAMPLE:
        return _("No hand of this population before the cutoff.")
    if state == HUD_UNSUPPORTED:
        return _("Nothing computes this statistic over a point-in-time population.")
    return ""


# -- the replayer's geometry, as the model's own -----------------------------


def placement_slots(layout: Any) -> tuple[SeatSlot, ...]:
    """The seats of a ``GuiReplayer.ReplayLayout`` as placement slots.

    This is the only place the model reads the replayer's layout, and it copies
    numbers rather than rules: the panel and cards rectangles the layout already
    computed (#872), and which side of the felt the seat sits on, which decides
    where its block prefers to go.
    """
    center = layout.table_rect.center()
    table_x, table_y = float(center.x()), float(center.y())
    slots: list[SeatSlot] = []
    for player, seat in layout.seats.items():
        panel = as_rect(seat.panel_rect)
        slots.append(
            SeatSlot(
                player=player,
                panel=panel,
                cards=as_rect(seat.cards_rect),
                below_table_centre=panel.center_y > table_y,
                right_of_table_centre=panel.center_x > table_x,
            )
        )
    return tuple(slots)


def as_rect(rect: Any) -> HudRect:
    """A Qt rectangle as the model's own, without the model importing Qt."""
    return HudRect(float(rect.x()), float(rect.y()), float(rect.width()), float(rect.height()))


def layout_obstacles(layout: Any, extra: Iterable[Any] = ()) -> tuple[HudRect, ...]:
    """The rectangles a block must leave alone: the board, the pot, the bets.

    The felt itself is not one: it is the background a block sits on, and its
    bounding box is far larger than the ellipse -- excluding it would push every
    block to the inspector while the seats' own corners stay empty. What must not
    be covered is what carries information: the board, the pot and the amounts.
    ``extra`` carries whatever the frame itself placed -- the board run rects,
    the money pills, the pot -- as Qt rectangles or as :class:`HudRect` already.
    An empty rectangle is dropped: it marks something the frame does not draw.
    """
    obstacles = [as_rect(layout.board_rect), as_rect(layout.pot_rect)]
    obstacles.extend(rect if isinstance(rect, HudRect) else as_rect(rect) for rect in extra)
    return tuple(rect for rect in obstacles if rect.width > 0 and rect.height > 0)


__all__ = [
    "CORE_STATS",
    "STATE_LABELS",
    "HUD_BLOCK_GAP",
    "HUD_BLOCK_MAX_ROWS",
    "HUD_CANVAS_MARGIN",
    "HUD_ERROR",
    "HUD_INSPECTOR_FRACTION",
    "HUD_LOADING",
    "HUD_NO_CUTOFF",
    "HUD_NO_SAMPLE",
    "HUD_OFF",
    "HUD_READY",
    "HUD_REFUSED",
    "HUD_STAT_ALIASES",
    "HUD_UNSUPPORTED",
    "BlockSize",
    "HudBlock",
    "HudCell",
    "HudHeader",
    "HudProfile",
    "HudRect",
    "HudSeat",
    "HudStat",
    "Placement",
    "PlacedBlock",
    "ReplayHudView",
    "SeatReadout",
    "SeatSlot",
    "as_rect",
    "build_hud_view",
    "describe_population",
    "format_reading",
    "layout_obstacles",
    "place_blocks",
    "placement_slots",
    "resolve_profile",
    "sample_tone",
]
