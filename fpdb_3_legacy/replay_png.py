"""Anonymous PNG export of a public replay spot (#1117).

Parent epic #1108 (replay sharing). This module renders the *sanitized*
scene of one selected decision into a forum-readable PNG -- the epic's first
visual deliverable. It consumes the layers already delivered:

* #1113 (:mod:`fpdb_3_legacy.replay_prefix`): the selected decision becomes a
  :class:`DecisionCutoff` and a prefix hand -- only what was known when the
  decision comes up: no ending, no hidden cards, no private identifiers;
* #1111 (:mod:`fpdb_3_legacy.replay_share`): the prefix becomes the
  allowlisted :class:`PublicHandView` -- fail-closed visibility checks and
  the deterministic ``Hero`` / ``Villain N`` seat aliases;
* #1115 (:mod:`fpdb_3_legacy.replay_render`): the anonymous hand is rendered
  offscreen through the shared scene painter, byte-identical for equal inputs.

The hand that reaches the renderer is a new anonymous object
(:func:`build_spot_hand`): a real :class:`~fpdb_3_legacy.Hand.Hand` subclass
instance -- so the renderer's own ``join_holecards`` logic applies unchanged,
card backs included -- whose every attribute is rebuilt from the allowlisted
prefix and view. Players are their seat aliases, the header line is explicit
public text, identifiers (hand id, site, table, time) are neutral, and no raw
history rides along. The suggested file name comes from
:func:`fpdb_3_legacy.replay_share.suggested_filename`, built from public game
facts only.

**Serial rendering.** :func:`fpdb_3_legacy.replay_render.render_frame_image`
swaps the process-global gettext builtin and the numeric-format locale for
the duration of a render -- that swap is its determinism guarantee. Both are
process-wide state, so renders are serialized through the module-level
``_RENDER_LOCK``: concurrent export requests queue, they never interleave,
and the calling thread must be the GUI thread (Qt resources are created
there; ``Deck`` enforces it). If a future need for concurrent renders appears
-- batch export of several spots -- that is a design question: the
gettext/locale scope would have to move out of the process-global state into
an explicit context passed to the renderer. Do not work around the lock.

No network I/O happens anywhere in this module: nothing is ever uploaded,
and desktop playback is never touched (the offscreen render path
instantiates no widget).
"""

from __future__ import annotations

import os
import tempfile
import threading
from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any, Final

from PySide6.QtCore import QBuffer, QIODevice
from PySide6.QtGui import QImage

from fpdb_3_legacy.Card import games as _CARD_GAMES
from fpdb_3_legacy.Hand import DrawHand, HoldemOmahaHand, Pot, StudHand
from fpdb_3_legacy.hand_share import big_blind, supports_bb_amounts
from fpdb_3_legacy.replay_prefix import DecisionCutoff, PrefixHand
from fpdb_3_legacy.replay_render import (
    RenderCancelled,
    RenderOptions,
    build_replay_model,
    render_frame_image,
)
from fpdb_3_legacy.replay_share import (
    _STREET_TITLES,  # private import; precedent: replay_forum imports _ESCAPES from hand_share
    ExportOptions,
    PublicHandView,
    build_export_view,
    suggested_filename,
)

#: Gametype keys the render pipeline reads. Anything else a parser stores in
#: the gametype dict stays out of the anonymous hand.
_SPOT_GAMETYPE_KEYS: Final = ("category", "base", "limitType", "bb", "sb", "currency", "type", "buyinType")

#: Gametype keys the pipeline indexes directly; a hand missing one is refused.
_REQUIRED_GAMETYPE_KEYS: Final = ("category", "base", "limitType", "bb", "currency")

#: Renders are serialized process-wide: render_frame_image swaps the
#: process-global gettext builtin and format locale (see the module docstring).
_RENDER_LOCK: Final = threading.Lock()

#: The canonical unknown-card token (one of replay_share.UNKNOWN_CARDS), written
#: in place of a hidden card so the renderer draws a back at the right position.
_UNKNOWN_CARD: Final = "0x"


class PngRefused(ValueError):
    """The PNG export was refused: fail closed, with every reason listed."""

    def __init__(self, reasons: list[str]) -> None:
        super().__init__("; ".join(reasons))
        self.reasons: tuple[str, ...] = tuple(reasons)


@dataclass(frozen=True)
class PngOptions:
    """The explicit render inputs for one exported spot image.

    Everything the pixels depend on is a value here, so equal inputs render
    byte-identical images: the logical size, the device pixel ratio, the
    bundled theme and the locale. No ambient desktop state (skin, locale,
    clock) can reach the image.
    """

    logical_width: int = 1280
    logical_height: int = 800
    dpr: float = 1.0
    theme: str = "dark_teal.xml"
    locale: str = "en"
    max_pixels: int = 16_777_216  # bound the target image (4096x4096)
    amounts: str = "bb"


@dataclass(frozen=True)
class SpotPng:  # pylint: disable=too-many-instance-attributes  # the image plus its public metrics, one field each
    """One rendered anonymous spot: the image, its neutral name and its metrics.

    ``image`` is what a preview shows and :meth:`png_bytes` encodes -- the
    saved file carries exactly the preview's pixels, at the requested
    resolution, by construction.
    """

    image: QImage
    filename: str
    header: str
    logical_width: int
    logical_height: int
    dpr: float
    frame_index: int
    frame_count: int
    elapsed_ms: float
    memory_bytes: int

    def png_bytes(self) -> bytes:
        """The PNG encoding of :attr:`image` -- the exact bytes :meth:`save` writes."""
        buffer = QBuffer()
        buffer.open(QIODevice.OpenModeFlag.ReadWrite)
        if not self.image.save(buffer, "PNG"):
            buffer.close()
            raise PngRefused(["the rendered image could not be encoded as PNG"])
        data = bytes(buffer.data())
        buffer.close()
        return data

    def save(self, directory: str | Path, cancel: Callable[[], bool] | None = None) -> Path:
        """Write the PNG into *directory* under its neutral name, atomically.

        Delegates to :meth:`save_to`; a missing directory is refused up front.
        """
        target_dir = Path(directory)
        if not target_dir.is_dir():
            raise PngRefused([f"the target directory {target_dir} does not exist"])
        return self.save_to(target_dir / self.filename, cancel=cancel)

    def save_to(self, path: str | Path, cancel: Callable[[], bool] | None = None) -> Path:
        """Write the PNG to an explicit file *path*, atomically; return the path.

        The bytes go to a temporary file in the same directory and are moved
        into place with ``os.replace``, so a reader never sees a partial
        file. A write failure is reported as :class:`PngRefused` and a
        cancellation as :class:`RenderCancelled`; in both cases the temporary
        file is removed -- no partial file is ever left behind.
        """
        target = Path(path)
        if not target.parent.is_dir():
            raise PngRefused([f"the target directory {target.parent} does not exist"])
        data = self.png_bytes()
        try:
            fd, tmp_name = tempfile.mkstemp(dir=target.parent, prefix=".fpdb-spot-", suffix=".part")
        except OSError as error:
            raise PngRefused([f"the image could not be written: {error}"]) from error
        tmp = Path(tmp_name)
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
            if cancel is not None and bool(cancel()):
                raise RenderCancelled("cancelled before the atomic rename")
            os.replace(tmp, target)
        except OSError as error:
            raise PngRefused([f"the image could not be written: {error}"]) from error
        finally:
            # A callback or file operation may raise an unexpected exception too.
            # Never leave the temporary image behind on any exit path.
            tmp.unlink(missing_ok=True)
        return target


class _SpotHoldemHand(HoldemOmahaHand):
    """The anonymous renderable spot hand for hold'em and Omaha (#1117)."""

    drawBoardStreets: dict[str, str]

    @classmethod
    def from_prefix(
        cls, prefix: PrefixHand, alias_of_name: dict[str, str], source: Any, hero_cards: bool
    ) -> _SpotHoldemHand:
        spot = cls.__new__(cls)
        _fill_spot_hand(spot, prefix, alias_of_name, source, hero_cards)
        return spot


class _SpotDrawHand(DrawHand):
    """The anonymous renderable spot hand for draw games (#1117)."""

    drawBoardStreets: dict[str, str]

    @classmethod
    def from_prefix(
        cls, prefix: PrefixHand, alias_of_name: dict[str, str], source: Any, hero_cards: bool
    ) -> _SpotDrawHand:
        spot = cls.__new__(cls)
        _fill_spot_hand(spot, prefix, alias_of_name, source, hero_cards)
        return spot


class _SpotStudHand(StudHand):
    """The anonymous renderable spot hand for stud games (#1117)."""

    drawBoardStreets: dict[str, str]

    @classmethod
    def from_prefix(
        cls, prefix: PrefixHand, alias_of_name: dict[str, str], source: Any, hero_cards: bool
    ) -> _SpotStudHand:
        spot = cls.__new__(cls)
        _fill_spot_hand(spot, prefix, alias_of_name, source, hero_cards)
        return spot


_SPOT_HAND_CLASSES: Final[dict[str, type[_SpotHoldemHand] | type[_SpotDrawHand] | type[_SpotStudHand]]] = {
    "hold": _SpotHoldemHand,
    "draw": _SpotDrawHand,
    "stud": _SpotStudHand,
}


def _anon_actions(prefix: PrefixHand, alias_of_name: dict[str, str], hero_cards: bool) -> dict[str, list[tuple]]:
    """The prefix's actions with every actor replaced by their seat alias.

    Only the fields the renderer reads are carried -- the word, the amount
    and the fourth field -- so nothing a parser may store beyond them can
    ride into the anonymous hand. That fourth field is a discard action's
    cards, and those stay only for the hero, when ``hero_cards`` is on: the
    same rule the #1111 text view applies, so image and text agree.
    """
    hero_alias = alias_of_name.get(str(prefix.hero))
    actions: dict[str, list[tuple]] = {}
    for street, street_actions in prefix.actions.items():
        rebuilt: list[tuple] = []
        for action in street_actions:
            if len(action) < 2:
                raise PngRefused(["an action in the prefix carries no action word"])
            alias = alias_of_name.get(str(action[0]))
            if alias is None:
                raise PngRefused(["an action in the prefix belongs to a seat with no public alias"])
            word = str(action[1])
            fields = list(action[1:4])
            if word == "discards" and len(fields) > 2:
                keep_cards = hero_cards and hero_alias is not None and alias == hero_alias
                fields = fields[:2] + ([fields[2]] if keep_cards else [])
            rebuilt.append((alias, *fields))
        actions[str(street)] = rebuilt
    return actions


def _anon_card_data(
    prefix: PrefixHand, alias_of_name: dict[str, str], hero_cards: bool
) -> tuple[dict[str, dict[str, list[list[str]]]], dict[str, dict[str, set[str]]]]:
    """The hole cards and retained discards of the anonymous hand, per the visibility options.

    With hero_cards=False the hero's cards become unknown-card sentinels --
    structure preserved, so the renderer draws the right number of backs --
    exactly what the #1111 text view hides (Codex P1 on #1284), and the hero's
    retained discards drop out entirely. Opponents' face-up stud cards are
    public table facts and stay.
    """
    hero_alias = alias_of_name.get(str(prefix.hero))

    def card_pair(name: Any, pair: Any) -> list[list[str]] | None:
        """The hole-card pair to store for *name*, or None when it may not ride along."""
        alias = alias_of_name.get(str(name))
        if alias is None:
            return None
        if not hero_cards and alias == hero_alias:
            return [[_UNKNOWN_CARD] * len(pair[0]), [_UNKNOWN_CARD] * len(pair[1])]
        return [list(pair[0]), list(pair[1])]

    holecards: dict[str, dict[str, list[list[str]]]] = {}
    for street, rows in prefix.holecards.items():
        row: dict[str, list[list[str]]] = {}
        for name, pair in rows.items():
            data = card_pair(name, pair)
            if data is not None:
                row[alias_of_name[str(name)]] = data
        if row:
            holecards[str(street)] = row
    discards = {
        str(street): {
            alias_of_name[str(name)]: set(cards)
            for name, cards in rows.items()
            if str(name) in alias_of_name and (hero_cards or alias_of_name[str(name)] != hero_alias)
        }
        for street, rows in prefix.discards.items()
    }
    return holecards, discards


def _fill_spot_hand(
    spot: Any, prefix: PrefixHand, alias_of_name: dict[str, str], source: Any, hero_cards: bool
) -> None:
    """Set every attribute of the anonymous hand from allowlisted data only.

    Names become seat aliases, identifiers become neutral values, and
    everything the prefix does not carry stays out. ``source`` is read only
    for deal-time public facts the prefix deliberately does not duplicate
    (the bomb/splash pot markers, the draw-board mapping, the community
    street structure) -- all known from the deal, before any action.
    """
    spot.gametype = {key: prefix.gametype[key] for key in _SPOT_GAMETYPE_KEYS if key in prefix.gametype}
    spot.players = [
        [int(row[0]), alias_of_name[str(row[1])], row[2]] for row in prefix.players if str(row[1]) in alias_of_name
    ]
    spot.sitout = set()
    spot.hero = alias_of_name.get(str(prefix.hero), "")
    spot.buttonpos = int(prefix.buttonpos or 0)
    spot.maxseats = prefix.maxseats
    spot.sym = str(prefix.sym or "")
    spot.sb = Decimal(str(prefix.sb)) if prefix.sb is not None else Decimal(0)
    spot.bb = Decimal(str(prefix.bb)) if prefix.bb is not None else Decimal(0)
    spot.allStreets = list(prefix.allStreets)
    spot.actionStreets = list(prefix.actionStreets)
    spot.holeStreets = list(prefix.holeStreets)
    spot.communityStreets = list(getattr(source, "communityStreets", None) or [])
    spot.discardStreets = list(getattr(source, "discardStreets", None) or [])
    spot.actions = _anon_actions(prefix, alias_of_name, hero_cards)
    spot.board = {str(street): list(cards) for street, cards in prefix.board.items()}
    spot.holecards, spot.discards = _anon_card_data(prefix, alias_of_name, hero_cards)
    spot.shown = set()
    spot.mucked = set()
    pot = Pot()
    pot.stp = prefix.pot.stp
    pot.returned = {}
    spot.pot = pot
    spot.totalpot = None
    spot.totalcollected = None
    spot.cashOutAmounts = {}
    spot.splashWinnings = {}
    spot.runItTimes = int(prefix.runItTimes or 0)
    spot.handText = ""
    spot.handid = 0
    spot.sitename = ""
    spot.collectees = {}
    spot.bombPot = int(getattr(source, "bombPot", 0) or 0)
    spot.splashPot = int(getattr(source, "splashPot", 0) or 0)
    spot.sharedCard7Players = set()
    spot.sharedCard7 = None
    spot.drawBoardStreets = dict(getattr(source, "drawBoardStreets", None) or {})


def _spot_parts(
    hand: Any, cutoff: DecisionCutoff, export_options: ExportOptions | None, hero: str | None = None
) -> tuple[Any, PublicHandView, dict[str, str]]:
    """The anonymous hand, the public view and the name-to-alias map of one spot.

    Raises :class:`PngRefused` -- fail closed, with every reason -- when a
    visibility rule of the hand is not modeled for images. :class:`PrefixRefused`
    and :class:`ExportRefused` from the #1113/#1111 layers propagate unchanged.
    ``hero`` threads a caller-resolved hero through to the prefix (the Replayer
    resolves it from the configuration for legacy hands; the hand is not
    mutated).
    """
    options = export_options or ExportOptions()
    prefix = PrefixHand(hand, cutoff, hero=hero)
    view = build_export_view(prefix, options)
    reasons: list[str] = []

    base = str(prefix.gametype.get("base", ""))
    spot_class = _SPOT_HAND_CLASSES.get(base)
    if spot_class is None:
        # Raised immediately rather than collected: without a render hand nothing
        # else can be judged, and an explicit raise survives python -O (an assert
        # would be stripped) while keeping the refusal pattern for the caller's input.
        raise PngRefused([f"the game base {base!r} has no anonymous render hand"])
    category = str(prefix.gametype.get("category", ""))
    if category not in _CARD_GAMES:
        reasons.append(f"the game category {category!r} is not a known card game")
    for key in _REQUIRED_GAMETYPE_KEYS:
        if key not in prefix.gametype:
            reasons.append(f"the gametype carries no {key!r}: the render header cannot be built")
    raw_maxseats = prefix.maxseats
    try:
        maxseats = int(raw_maxseats) if raw_maxseats is not None else 0
    except (TypeError, ValueError):
        maxseats = 0
    if maxseats <= 0:
        reasons.append("the table size is unknown: the seat ring cannot be laid out")
    if getattr(hand, "sharedCard7Players", None):
        reasons.append("a shared seventh street card is not modeled for image exports")
    if base in ("stud", "draw") and len(prefix.actionStreets) < 2:
        reasons.append("the prefix reaches no second betting street: the renderer needs one")

    seat_alias = {seat.seat: seat.alias for seat in view.seats}
    alias_of_name = {str(row[1]): seat_alias[int(row[0])] for row in prefix.players if int(row[0]) in seat_alias}
    if reasons:
        raise PngRefused(reasons)
    spot = spot_class.from_prefix(prefix, alias_of_name, hand, bool(options.hero_cards))
    spot.maxseats = maxseats
    return spot, view, alias_of_name


def build_spot_hand(
    hand: Any, cutoff: DecisionCutoff, export_options: ExportOptions | None = None, hero: str | None = None
) -> Any:
    """The anonymous, renderable hand of one public spot (#1117).

    The returned object is a real :class:`~fpdb_3_legacy.Hand.Hand` subclass
    instance -- the renderer's own card logic applies unchanged -- built only
    from the #1113 prefix and the #1111 allowlisted view: seat aliases instead
    of names, neutral identifiers, no ending, no hidden cards, no history.
    Inspect it freely: no private identifier can be found in it. ``hero``
    threads a caller-resolved hero through to the prefix.
    """
    spot, _view, _aliases = _spot_parts(hand, cutoff, export_options, hero=hero)
    return spot


def _header_line(view: PublicHandView, cutoff: DecisionCutoff, alias_of_name: dict[str, str]) -> str:
    """The explicit public header line painted into the image.

    Variant, stakes and kind from the view's title, the street, and who is to
    act -- all public facts; no identifier can reach the pixels through it.
    """
    street = _STREET_TITLES.get(cutoff.street, cutoff.street.capitalize())
    parts = [view.title, street]
    actor = alias_of_name.get(str(cutoff.actor))
    if actor:
        parts.append(f"{actor} to act")
    return " · ".join(parts)


def render_spot_png(
    hand: Any,
    cutoff: DecisionCutoff,
    options: PngOptions | None = None,
    export_options: ExportOptions | None = None,
    cancel: Callable[[], bool] | None = None,
    hero: str | None = None,
) -> SpotPng:
    """Render the anonymous PNG of one public spot -- the #1118 dialog path.

    The selected decision becomes the #1113 prefix, the prefix becomes the
    #1111 view and the anonymous hand, and the hand is rendered offscreen at
    the decision frame -- the state the cutoff waits for, with the cutoff
    street's opening dealt, exactly like the desktop frame the player
    selected. Renders are serialized through ``_RENDER_LOCK`` (see the module
    docstring); the calling thread must be the GUI thread. Nothing is
    uploaded and the source hand is only read, never mutated. ``hero``
    threads a caller-resolved hero through to the prefix, so the seat labels
    and the hero-card visibility follow it.
    """
    options = options or PngOptions()
    if options.amounts not in ("native", "bb"):
        raise PngRefused(["amounts must be 'native' or 'bb'"])
    effective_export = export_options or ExportOptions()
    spot, view, alias_of_name = _spot_parts(hand, cutoff, effective_export, hero=hero)
    header = _header_line(view, cutoff, alias_of_name)
    # spot.hero is the alias _fill_spot_hand derived from the prefix's hero:
    # one derivation point, so the layout anchor always matches the cards.
    hero_alias = spot.hero
    render_options = RenderOptions(
        logical_width=options.logical_width,
        logical_height=options.logical_height,
        dpr=options.dpr,
        theme=options.theme,
        locale=options.locale,
        max_pixels=options.max_pixels,
        header_info=header,
        skin_from_env=False,  # the built-in theme: no ambient skin reaches a shared image
        hero_name=hero_alias,
        hero_cards_visible=effective_export.hero_cards,  # hero_cards=False hides them behind backs
        big_blind=big_blind(spot) if options.amounts == "bb" and supports_bb_amounts(spot) else None,
    )
    with _RENDER_LOCK:
        model = build_replay_model(spot, info=header, open_streets=(cutoff.street,))
        frame_index = len(model.states) - 2  # the last state before the appended end-of-hand state
        if frame_index < 0 or getattr(model.states[frame_index], "street", None) != cutoff.street:
            raise PngRefused(["the replay model did not reach the cutoff street: no decision frame to render"])
        if cancel is not None and bool(cancel()):
            raise RenderCancelled("cancelled before the render")
        result = render_frame_image(spot, frame_index, render_options, cancel=cancel, open_streets=(cutoff.street,))
    return SpotPng(
        image=result.image,
        filename=suggested_filename(view, "png"),
        header=header,
        logical_width=result.logical_width,
        logical_height=result.logical_height,
        dpr=result.dpr,
        frame_index=result.frame_index,
        frame_count=result.frame_count,
        elapsed_ms=result.elapsed_ms,
        memory_bytes=result.memory_bytes,
    )
