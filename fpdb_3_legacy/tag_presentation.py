"""What a tag looks and reads like, and how a hand's tags fit in one line (#1083). Qt-free.

Three surfaces used to describe a tag three different ways: the bookmark dialog
listed bare names, the Replayer's pane printed a comma-separated string, and the
Hand Viewer's filter menu listed names again. This module is the one description
they now share -- the icon a tag is drawn with, the accent it carries, the words
a screen reader hears, and how a selection of tags is summarised -- and it holds
no widget, no query and no repository: :mod:`fpdb_3_legacy.tag_widgets` draws
what this module says, and the surfaces feed it from the catalogue.

Colour is never the only meaning (#1083). A tag is recognised by its name and by
its icon key; the accent only reinforces them, and every accent is derived so it
reads on the surface it is drawn over. A tag with no accent of its own borrows
the theme's accent rather than getting a colour invented for it.

Nothing here translates at import time. ``fpdb.pyw`` imports the hand viewer,
which imports the annotation widgets, and only then does startup install the
catalogue, so the tables below hold message ids (:func:`N_`) and the functions
that hand a name to a widget translate it when it is shown.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final

from fpdb_3_legacy import color_contrast
from fpdb_3_legacy.filter_presentation import MANY, NONE, ONE, Summary, summarize
from fpdb_3_legacy.hand_annotation_model import (
    REVIEW_REVIEWED,
    REVIEW_UNREVIEWED,
    TAG_ICON_GENERIC,
    TAG_ORIGIN_PRESET,
    TAG_ORIGIN_USER,
    HandTag,
)
from fpdb_3_legacy.i18n import N_
from fpdb_3_legacy.i18n import gettext as _

__all__ = [
    "MAX_INLINE_TAGS",
    "REVIEW_MESSAGES",
    "TagVisual",
    "assignment_summary",
    "group_label",
    "icon_name",
    "inline_tags",
    "mark_color",
    "review_label",
    "tags_text",
    "visual",
    "visuals",
]

#: How many tags a closed summary spells out before it counts the rest as ``+N``.
MAX_INLINE_TAGS: Final = 2

#: The words for each semantic icon key, by message id. A key the renderer draws
#: and a person cannot name would be a picture with no meaning: this is the name
#: that accompanies it (a tooltip, an accessible description), never a substitute
#: for the tag's own name.
ICON_MESSAGES: Final[dict[str, str]] = {
    TAG_ICON_GENERIC: N_("Tag"),
    "circle-question": N_("Question"),
    "warning": N_("Warning"),
    "thumbs-up": N_("Good"),
    "book-open": N_("Study"),
    "lightning": N_("Quick"),
    "speech-bubble": N_("Note"),
}

#: The two groups a catalogue lists: what fpdb offers, and what the person wrote.
GROUP_MESSAGES: Final[dict[str, str]] = {
    TAG_ORIGIN_PRESET: N_("Default tags"),
    TAG_ORIGIN_USER: N_("Your tags"),
}

#: A review status as a control names it: the state, in two words.
REVIEW_MESSAGES: Final[dict[str, str]] = {
    REVIEW_UNREVIEWED: N_("To review"),
    REVIEW_REVIEWED: N_("Reviewed"),
}

_HEX_COLOR: Final = re.compile(r"#[0-9a-fA-F]{6}")


@dataclass(frozen=True)
class TagVisual:
    """One tag as a surface shows it: its identity, its look, and the words for it.

    ``id`` is what a surface commits; the name, icon and accent are presentation.
    The dataclass is frozen so a picker can hold a catalogue it read once and
    never mutate what a repository returned.
    """

    id: int
    name: str
    icon: str = TAG_ICON_GENERIC
    color: str | None = None
    description: str = ""
    origin: str = TAG_ORIGIN_USER

    @property
    def group(self) -> str:
        """The catalogue group this tag is listed under, in words."""
        return group_label(self.origin)

    @property
    def icon_name(self) -> str:
        """What the tag's icon means, in words."""
        return icon_name(self.icon)

    @property
    def accessible(self) -> str:
        """What a screen reader announces: the name, then what the icon means.

        The icon is decorative for a sighted reader -- the name is beside it -- but
        a reader who never sees it still has to know a tag's semantics, so the
        description of the icon goes in the accessible description, never in place
        of the tag's name.
        """
        return f"{self.name}, {self.icon_name}"

    @property
    def tooltip(self) -> str:
        """The full tag: its name, what it means, where it comes from, its description."""
        lines = [f"{self.name} \u2014 {self.icon_name}"]
        if self.description:
            lines.append(self.description)
        lines.append(self.group)
        return "\n".join(lines)


def visual(tag: HandTag) -> TagVisual:
    """The presentation form of a stored tag, with an icon key its renderer knows."""
    return TagVisual(
        id=int(tag.id),
        name=tag.name,
        icon=tag.icon,
        color=tag.color,
        description=(tag.description or "").strip(),
        origin=tag.origin,
    )


def visuals(tags: Sequence[HandTag]) -> list[TagVisual]:
    """The presentation form of a catalogue, in the order it was read."""
    return [visual(tag) for tag in tags]


def icon_name(icon_key: str) -> str:
    """What a semantic icon key means; an unknown key is spoken as the generic tag."""
    return _(ICON_MESSAGES.get(icon_key, ICON_MESSAGES[TAG_ICON_GENERIC]))


def group_label(origin: str) -> str:
    """A tag's group as the catalogue lists it; an unknown origin reads as a person's tag."""
    return _(GROUP_MESSAGES.get(origin, GROUP_MESSAGES[TAG_ORIGIN_USER]))


def review_label(status: str) -> str:
    """A review status in the words the control shows; an unknown one as "to review"."""
    return _(REVIEW_MESSAGES.get(status, REVIEW_MESSAGES[REVIEW_UNREVIEWED]))


def mark_color(color: str | None, backgrounds: Sequence[str], theme_accent: str) -> str:
    """The colour to draw a tag's icon in, readable on every surface it sits on.

    A tag with no accent of its own borrows the theme's accent, and a colour the
    catalogue would have refused is not drawn either: inventing a pastel per tag
    is how the backlog of low-contrast defects was built (#1083). An accent that
    is too pale or too dark for the surface keeps its hue and moves towards black
    or white until it reads, so the icon is never a smudge.
    """
    usable = color if color and _HEX_COLOR.fullmatch(color) else theme_accent
    surfaces = tuple(background for background in backgrounds if background) or (theme_accent,)
    return color_contrast.readable_on(usable, surfaces, color_contrast.GRAPHIC_MIN)


def assignment_summary(labels: Sequence[str]) -> Summary:
    """What an assignment picker says when closed: None, the one tag, or how many.

    The wording is the one closed selectors already use (#1089), so a tag picker
    and the filter sidebar speak the same three states instead of a fourth style.
    """
    shown = tuple(label for label in labels if label)
    if not shown:
        return summarize(NONE, ())
    return summarize(ONE if len(shown) == 1 else MANY, shown)


def inline_tags(labels: Sequence[str], limit: int = MAX_INLINE_TAGS) -> tuple[tuple[str, ...], int]:
    """The tags a compact row spells out, and how many it folds into ``+N``.

    The whole list stays in the tooltip and the accessible description, so folding
    never hides which tags a hand carries; it only keeps the row one line high.
    A ``limit`` below zero is read as zero, which leaves the count alone on the row.
    """
    shown = tuple(label for label in labels if label)
    room = max(int(limit), 0)
    if len(shown) <= room:
        return shown, 0
    return shown[:room], len(shown) - room


def tags_text(labels: Sequence[str]) -> str:
    """Every tag in one line, for a tooltip or an accessible description."""
    return ", ".join(label for label in labels if label)
