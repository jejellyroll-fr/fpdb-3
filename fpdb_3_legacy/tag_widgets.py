"""The one tag picker, icon renderer and tag row every surface shares (#1083).

Three surfaces used to tag a hand three ways -- a bare list of names in the
bookmark dialog, a comma-separated string behind a modal button in the Replayer's
pane, a third text-only checkable menu in the Hand Viewer -- so the same
catalogue looked like three different features and none of them showed a tag's
icon, colour or description. This package is the one implementation they share:
`TagPicker` is the closed control, `TagCatalogView` the searchable list behind it,
`TagChipRow` the compact row of what a hand carries, and `tag_icon`/`tag_pixmap`
the renderer that draws a tag's semantic shape in an accent that reads here.

The widgets are presentation only. They are handed a catalogue and the ids a
hand carries, and they emit what the person did; the surfaces commit through
:mod:`fpdb_3_legacy.hand_review_actions`. Nothing here writes the database, and
nothing is queried while painting (#1083).

This module is the façade the callers import from, the way
:mod:`fpdb_3_legacy.hand_bookmarks` re-exports its parts: the code is split by
responsibility -- the painted icons and metrics in :mod:`fpdb_3_legacy.tag_icons`,
the compact row in :mod:`fpdb_3_legacy.tag_chips`, the catalogue in
:mod:`fpdb_3_legacy.tag_catalog`, the closed control and its popup in
:mod:`fpdb_3_legacy.tag_picker` -- so that no one module has to hold the whole
surface, and every name below stays importable from here.
"""

from __future__ import annotations

from fpdb_3_legacy.tag_catalog import ASSIGN, FILTER, TagCatalogView
from fpdb_3_legacy.tag_chips import TagChipRow
from fpdb_3_legacy.tag_icons import tag_icon, tag_pixmap, theme_colors
from fpdb_3_legacy.tag_picker import TagPicker

__all__ = [
    "ASSIGN",
    "FILTER",
    "TagCatalogView",
    "TagChipRow",
    "TagPicker",
    "tag_icon",
    "tag_pixmap",
    "theme_colors",
]
