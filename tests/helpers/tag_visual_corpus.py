"""The catalogue and the palettes the tag-widget tests draw from (#1083).

The module that uses this holds the contract of the shared picker, of its icon
renderer and of the compact row; what lives here is only what those cases
*prepare*: a small catalogue of tags covering both origins, an unknown icon key
and an accent the theme has to soften, plus the two palettes an icon is measured
against.

Nothing here asserts. A helper that judged would be a test in disguise; these
functions return a catalogue or a palette, and every expectation stays in the
test that has it. ``tests/helpers`` is not collected by pytest
(``python_files = test_*.py``), so none of this runs on its own.
"""

from __future__ import annotations

from fpdb_3_legacy.hand_bookmarks import HandTag


def catalogue() -> list[HandTag]:
    """Three tags: two the build offers, one written by hand, and one with no accent."""
    return [
        HandTag(
            id=1,
            name="Mistake",
            color="#dc2626",
            description="",
            icon_key="warning",
            origin="preset",
            sort_order=1,
        ),
        HandTag(
            id=2,
            name="Bluff",
            color="#7c3aed",
            description="",
            icon_key="lightning",
            origin="preset",
            sort_order=2,
        ),
        HandTag(
            id=3,
            name="my note.key*",
            color=None,
            description="a river call",
            icon_key="speech-bubble",
            origin="user",
        ),
    ]


def dark_palette() -> dict[str, str]:
    """The roles a dark theme hands the renderer, with the one accent every theme shares."""
    return {"base": "#1b2026", "surface_panel": "#30363c", "window": "#30363c", "accent": "#b64fd8"}


def light_palette() -> dict[str, str]:
    """The same roles in a light theme: what an accent has to stay legible on."""
    return {"base": "#ffffff", "surface_panel": "#f1f5f9", "window": "#f8fafc", "accent": "#b64fd8"}
