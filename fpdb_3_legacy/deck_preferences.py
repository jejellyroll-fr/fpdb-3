# deck_preferences.py
# PokerStats, an online poker statistics tracking software for Linux
# Copyright (C) 2007-2011 Mika Boström <bostik@iki.fi>
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, version 3 of the License.
#
"""Shared deck preferences across screens (#1187, phase 1: read path).

Qt-free on purpose (same convention as help_manifest.py): this module only
reads configuration through duck-typed accessors, so it can be unit-tested
without a QApplication and imported from any layer.

Precedence, resolved independently for the face and the back of each
screen, from the most specific to the most general:

1. **Per-screen explicit override** (opt-in): ``<general>`` attributes
   ``<screen>_deck_type`` / ``<screen>_card_back``. Absent by default.
2. **Shared choice** (opt-in per screen and aspect): the existing
   ``hud_ui`` ``deck_type`` / ``card_back`` attributes, inherited only
   when ``<general>`` ``deck_share`` lists the screen (``<screen>.face``,
   ``<screen>.back`` or ``<screen>.all``). Off by default wherever no
   inheritance exists today.
3. **Current behaviour** (fallback, guarantees an identical upgrade):
   the HUD reads the ``hud_ui`` node, the Replayer's faces read it too,
   and every other screen/aspect uses the built-in defaults.

The returned names are raw preferences: validity and fallback stay with
``Deck`` (``resolve_deck_type`` / ``resolve_card_back`` against the
inventory, #1183), which every consumer already runs.

Phase 1 wires the read path into the two Hand Viewers. Phase 2 (after
#1216 merges) adds the write path (setters + picker UI) and wires the
Replayer and the HUD through the same resolver.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

#: The screens a deck preference can be resolved for.
HUD = "hud"
REPLAYER = "replayer"
HAND_VIEWER = "hand_viewer"
TOUR_HAND_VIEWER = "tour_hand_viewer"
SCREENS = (HUD, REPLAYER, HAND_VIEWER, TOUR_HAND_VIEWER)

#: The two independent aspects of a deck choice.
FACE = "face"
BACK = "back"

#: Built-in defaults. They mirror ``Deck.DEFAULT_DECK_TYPE`` and
#: ``Deck.DEFAULT_CARD_BACK``; tests/test_deck_preferences.py pins the
#: equality so the two can never drift. Kept local so this module stays
#: Qt-free (Deck imports PySide6).
DEFAULT_FACE = "simple"
DEFAULT_BACK = "back04"

#: The ``<general>`` attribute holding the opt-in sharing tokens.
SHARE_ATTR = "deck_share"


def _general(config: Any) -> Mapping[str, Any]:
    """The ``<general>`` settings of a config-like object, or {} when absent.

    Guarded with isinstance so mock configs (MagicMock and friends) resolve
    to defaults instead of crashing the consumers that construct decks.
    """
    general = getattr(config, "general", None)
    return general if isinstance(general, Mapping) else {}


def _hud_ui(config: Any) -> Mapping[str, Any]:
    """The shared ``hud_ui`` parameters, or {} when unreadable."""
    getter = getattr(config, "get_hud_ui_parameters", None)
    if not callable(getter):
        return {}
    try:
        params = getter()
    except Exception:  # a broken config must not break deck construction
        return {}
    return params if isinstance(params, Mapping) else {}


def _clean(value: Any) -> str | None:
    """A preference value as a non-empty string, or None when absent/invalid."""
    if not isinstance(value, str):
        return None
    stripped = value.strip()
    return stripped or None


def parse_share(raw: Any) -> frozenset[str]:
    """The sharing tokens of a raw ``deck_share`` attribute value."""
    if not isinstance(raw, str):
        return frozenset()
    return frozenset(token.strip() for token in raw.split(",") if token.strip())


def parse_override(general: Mapping[str, Any], screen: str) -> tuple[str | None, str | None]:
    """The explicit per-screen override (face, back) held by ``general``."""
    if screen not in SCREENS:
        raise ValueError(f"unknown screen {screen!r}; expected one of {SCREENS}")
    return (_clean(general.get(f"{screen}_deck_type")), _clean(general.get(f"{screen}_card_back")))


def _shares(config: Any, screen: str, aspect: str) -> bool:
    """Whether ``screen`` opted into inheriting the shared choice for ``aspect``."""
    tokens = parse_share(_general(config).get(SHARE_ATTR))
    return f"{screen}.all" in tokens or f"{screen}.{aspect}" in tokens


def _shared(config: Any, aspect: str) -> str | None:
    """The shared choice for one aspect, when the hud_ui node provides one."""
    key = "deck_type" if aspect == FACE else "card_back"
    return _clean(_hud_ui(config).get(key))


def _current(config: Any, screen: str, aspect: str) -> str:
    """Level 3: today's behaviour, preserved so an upgrade changes nothing.

    The HUD reads the hud_ui node for both aspects; the Replayer's faces
    read it too (existing behaviour), while its back and both Hand Viewers
    use the built-in defaults.
    """
    if screen == HUD or (screen == REPLAYER and aspect == FACE):
        return _shared(config, aspect) or (DEFAULT_FACE if aspect == FACE else DEFAULT_BACK)
    return DEFAULT_FACE if aspect == FACE else DEFAULT_BACK


@dataclass(frozen=True)
class DeckChoice:
    """The raw preferred face and back names for one screen."""

    face: str
    back: str


def _resolve_aspect(config: Any, screen: str, aspect: str) -> str:
    """One aspect of one screen through the three precedence levels."""
    face_override, back_override = parse_override(_general(config), screen)
    override = face_override if aspect == FACE else back_override
    if override:
        return override
    if _shares(config, screen, aspect):
        shared = _shared(config, aspect)
        if shared:
            return shared
    return _current(config, screen, aspect)


def resolve_deck_choice(config: Any, screen: str) -> DeckChoice:
    """The preferred (face, back) names for ``screen`` after precedence.

    Raw names only: ``Deck`` resolves them against the artwork inventory
    (#1183), so a stale or broken preference falls back with a diagnostic
    exactly like today. With no override and no sharing token this returns
    exactly what each screen uses today.
    """
    if screen not in SCREENS:
        raise ValueError(f"unknown screen {screen!r}; expected one of {SCREENS}")
    return DeckChoice(face=_resolve_aspect(config, screen, FACE), back=_resolve_aspect(config, screen, BACK))


def deck_kwargs(config: Any, screen: str, width: int, height: int) -> dict[str, Any]:
    """The ``Deck`` constructor kwargs for ``screen`` at the given logical size."""
    choice = resolve_deck_choice(config, screen)
    return {"deck_type": choice.face, "card_back": choice.back, "width": width, "height": height}
