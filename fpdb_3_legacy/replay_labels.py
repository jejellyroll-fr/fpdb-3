"""The words the replayer shows for its actions and streets.

``player.action`` ("folds", "collected") and the street names ("PREFLOP",
"DRAWONE") are keys: the replay states, the colours and the glyphs compare
them, so they stay as they are everywhere in the code. They are turned into
words here, at the moment they are drawn, in the language of the interface.

Nothing here touches Qt, so the action history can use it without a display.
"""

from __future__ import annotations

from typing import Final

from fpdb_3_legacy.i18n import N_
from fpdb_3_legacy.i18n import gettext as _

_ACTION_LABELS: Final[dict[str, str]] = {
    "folds": N_("folds"),
    "checks": N_("checks"),
    "calls": N_("calls"),
    "bets": N_("bets"),
    "raises": N_("raises"),
    "ante": N_("ante"),
    "small blind": N_("small blind"),
    "secondsb": N_("small blind"),
    "big blind": N_("big blind"),
    "both": N_("both blinds"),
    "bringin": N_("bring-in"),
    "discards": N_("discards"),
    "stands pat": N_("stands pat"),
    "collected": N_("collected"),
}

_STREET_LABELS: Final[dict[str, str]] = {
    "START": N_("Start"),
    "BLINDSANTES": N_("Blinds and antes"),
    "PREFLOP": N_("Preflop"),
    "FLOP": N_("Flop"),
    "TURN": N_("Turn"),
    "RIVER": N_("River"),
    "DEAL": N_("Deal"),
    "DRAWONE": N_("Draw 1"),
    "DRAWTWO": N_("Draw 2"),
    "DRAWTHREE": N_("Draw 3"),
    "SECOND": N_("Second"),
    "THIRD": N_("Third"),
    "FOURTH": N_("Fourth"),
    "FIFTH": N_("Fifth"),
    "SIXTH": N_("Sixth"),
    "SEVENTH": N_("Seventh"),
}


def action_label(action: str | None) -> str:
    """The word for an action key; a key this module does not know is shown as it is.

    A discard carries its count in the key ("discards 2"), which follows the word.
    """
    key = action or ""
    label = _ACTION_LABELS.get(key)
    if label is not None:
        return _(label)
    verb, _space, count = key.partition(" ")
    if verb == "discards" and count:
        return _("discards %s") % count
    return key


def street_label(street: str | None) -> str:
    """The name of a street, with the number of its board when there are several ("Flop 2")."""
    key = street or "START"
    label = _STREET_LABELS.get(key)
    if label is not None:
        return _(label)
    base = key.rstrip("123")
    if base != key and base in _STREET_LABELS:
        return f"{_(_STREET_LABELS[base])} {key[len(base) :]}"
    return key.capitalize()


def step_heading(street: str | None, index: int, count: int) -> str:
    """The line above the table: the street on screen, then the step it is at."""
    step = _("action %(step)s/%(total)s") % {"step": index + 1, "total": max(1, count)}
    return f"{street_label(street).upper()}  ·  {step}"


def collected_text(amount: str) -> str:
    """What a winner took, the amount already written in the hand's currency or in big blinds."""
    return _("collected %s") % amount


def seat_result(hi_winner: bool, lo_winner: bool) -> str:
    """Which halves of a split pot a seat won."""
    return " / ".join(part for part, won in ((_("HI winner"), hi_winner), (_("LO winner"), lo_winner)) if won)


def named_line(name: str, text: str) -> str:
    """A line about one player: their name, then what they did."""
    return _("%(name)s: %(text)s") % {"name": name, "text": text}


def with_all_in(text: str, allin: bool) -> str:
    """An action line, marked when it put the player all-in."""
    return _("%s (all-in)") % text if allin else text
