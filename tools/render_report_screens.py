#!/usr/bin/env python3
"""Screenshot the eight report screens on the corpus, with the state each one was captured in (#1086).

    QT_QPA_PLATFORM=offscreen .venv/bin/python tools/render_report_screens.py --out /tmp/reports

The pictures are for a human: fonts, antialiasing and window decorations differ per
platform, so they prove what a screen looks like rather than what it measures. The
automated check is ``tests/qt/test_report_matrix.py``, which measures the same screens on
the same corpus and fails on a regression.

Every capture writes two things: a PNG, and a line in ``manifest.json`` recording what it
was taken with -- window size in logical pixels, theme, text scale, sidebar density,
whether the labels were lengthened, the dataset (hand count, tournaments, hero profile),
the filter state the load read and the chips the bar shows, with where they came from --
plus the measurement of the bar/results stack and any problem
:func:`tools.report_screens.stack_problems` found. A picture without its state is not
evidence, and a run that finds a problem says so in the manifest rather than only drawing
it.

The bar shows the chips the load published, so a picture describes the population its
numbers come from. ``--synthetic-chips`` puts back the fixed chips of the geometry checks
(:data:`tools.report_screens.CHIPS`) for a bar of known width; the manifest then says
``"chips_source": "synthetic"``, because those chips describe no population at all.

Nothing has to be redacted: the corpus is built from the repository's hand fixtures, whose
players are invented (``Player1``, ``betsenvrac``, ``alice``), and neither the user's
``~/.fpdb`` nor their database is ever opened -- the configuration is a copy under the
output directory. Keep the output outside the repository anyway: a screenshot is not a
source file.

Two limits of the offscreen platform, both recorded rather than worked around: the
application palette stays light whatever theme is asked for, so the chips (whose own
background is ``palette(base)``) draw white text on white; and the Graph Viewer's canvas
is not pixel-deterministic -- two runs of the same revision differ by a mean of about 10
per channel -- so its pictures are for triage and its numbers come from
``tests/qt/test_report_matrix.py``. A native session on each platform is what closes both.
"""

from __future__ import annotations

import argparse
import dataclasses
import enum
import itertools
import json
import sys
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

#: The two themes a visual review compares, light first: under the offscreen platform
#: ``qt_material`` reports its theme applied but leaves the application palette light, so
#: the chips -- whose background is ``palette(base)`` -- read white-on-white in the dark
#: captures. A native session is what settles the dark theme; see the module docstring.
THEMES: tuple[str, ...] = ("light_teal.xml", "dark_teal.xml")

#: The window sizes of the matrix, in logical pixels.
SIZES: tuple[tuple[int, int], ...] = ((1024, 768), (1280, 800), (1600, 1000))

#: The sidebar widths exercised where the tab splits its two sides.
SIDEBAR_WIDTHS: tuple[int, ...] = (240, 320)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", type=Path, required=True, help="directory for the PNGs and manifest.json")
    parser.add_argument("--work", type=Path, default=None, help="where to build the corpus (default: under --out)")
    parser.add_argument("--only", action="append", default=[], help="capture only screens whose name contains this")
    parser.add_argument(
        "--full-matrix",
        action="store_true",
        help="every size, both themes, three densities, 125%% text scale, long labels and both sidebar widths",
    )
    parser.add_argument("--theme", action="append", default=[], help=f"one of {THEMES}")
    parser.add_argument("--size", action="append", default=[], help="WIDTHxHEIGHT, repeatable")
    parser.add_argument("--density", action="append", default=[], help="compact, standard or comfortable")
    parser.add_argument("--text-scale", type=float, action="append", default=[], help="1.0, 1.25, ...")
    parser.add_argument("--sidebar", type=int, action="append", default=[], help="sidebar width in logical pixels")
    parser.add_argument("--long-labels", action="store_true", help="lengthen every translated string")
    parser.add_argument(
        "--synthetic-chips",
        action="store_true",
        help="show the fixed chips of the geometry checks instead of the ones the load published",
    )
    return parser


def _parse_size(text: str) -> tuple[int, int]:
    width, _, height = text.partition("x")
    return int(width), int(height)


def _file_stem(screen: str, state: dict[str, Any], width: int, height: int) -> str:
    """Name one capture after everything it was taken with, so no run overwrites another.

    The state is joined part by part rather than appended to a stem and re-suffixed: the
    text scale carries a dot of its own, and a full-matrix run once wrote every scale,
    density and theme to the same file because the last ``.`` won.
    """
    parts = [screen.replace(" ", "-"), f"{width}x{height}"]
    for key in ("theme", "density", "text_scale", "labels", "sidebar"):
        if state.get(key):
            parts.append(str(state[key]).removesuffix(".xml"))
    return "-".join(parts)


def _capture(
    screen: str, corpus: Any, out: Path, state: dict[str, Any], *, synthetic_chips: bool = False
) -> dict[str, Any]:
    """Assemble one screen, show it in ``state``, capture it and measure it."""
    from tools import report_screens as screens

    assembly = screens.assemble(screen, corpus, chips=screens.CHIPS if synthetic_chips else None)
    try:
        width, height = state["size"]
        assembly.show(int(width), int(height))
        sidebar = state.get("sidebar")
        if sidebar:
            assembly.set_sidebar_width(int(sidebar))
        measurement = screens.measure(assembly)
        target = out / (_file_stem(screen, state, width, height) + ".png")
        assembly.page.grab().save(str(target))
        return {
            "screen": screen,
            "image": target.name,
            "state": state,
            "loaded": assembly.loaded,
            "chips": screens.shown_chips(assembly),
            "chips_source": "synthetic" if synthetic_chips else "filters",
            "filters": _filter_state(assembly.page.filters),
            "measurement": asdict(measurement),
            "problems": screens.stack_problems(assembly, measurement),
            # Truncated labels are recorded rather than failed on: their width is a
            # property of the platform's font, and the review is where they are judged.
            "labels_cut": list(measurement.label_cut),
            "popups": list(assembly.popups),
        }
    finally:
        screens.close(assembly)


def main() -> int:
    args = _parser().parse_args()
    from fpdb_3_legacy import text_scale
    from fpdb_3_legacy.ThemeManager import ThemeManager
    from tools import report_screens as screens
    from tools.report_corpus import build_corpus

    out: Path = args.out
    out.mkdir(parents=True, exist_ok=True)
    work = args.work or out / "corpus"
    corpus = build_corpus(work)
    app = screens.application()

    names = sorted(name for name in screens.SCREENS if not args.only or any(part in name for part in args.only))
    themes = args.theme or (list(THEMES) if args.full_matrix else [THEMES[0]])
    sizes = [_parse_size(part) for part in args.size] if args.size else list(SIZES if args.full_matrix else (SIZES[1],))
    densities = args.density or (["compact", "standard", "comfortable"] if args.full_matrix else ["standard"])
    scales = args.text_scale or ([1.0, 1.25] if args.full_matrix else [1.0])
    sidebars = args.sidebar or (list(SIDEBAR_WIDTHS) if args.full_matrix else [0])
    labels = ["long"] if args.long_labels or args.full_matrix else ["default"]

    manager = ThemeManager()
    previous_theme = manager.get_qt_material_theme()
    previous_density = manager.get_filter_density()
    previous_scale = text_scale.current()
    manifest: list[dict[str, Any]] = []
    cases = itertools.product(names, sizes, themes, densities, scales, labels, sidebars)
    try:
        for screen, size, theme, density, scale, label, sidebar in cases:
            manager.set_qt_material_theme(theme, save=False)
            manager.set_filter_density(density, save=False)
            text_scale.apply(scale, app)
            state = {
                "size": size,
                "theme": theme,
                "density": density,
                "text_scale": scale,
                "labels": label,
                "sidebar": sidebar or None,
                "dataset": _dataset(corpus),
            }
            with screens.long_translations() if label == "long" else _nothing():
                entry = _capture(screen, corpus, out, state, synthetic_chips=args.synthetic_chips)
            manifest.append(entry)
            print(f"{entry['image']}  {_note(entry)}")
    finally:
        manager.set_qt_material_theme(previous_theme, save=False)
        manager.set_filter_density(previous_density, save=False)
        text_scale.apply(previous_scale, app)

    path = out / "manifest.json"
    path.write_text(
        json.dumps(
            {
                "generated": datetime.now(UTC).isoformat(timespec="seconds"),
                "platform": sys.platform,
                "qt": _qt_version(),
                "corpus": str(work),
                "captures": manifest,
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    problems = sum(1 for entry in manifest if entry["problems"] or not entry["loaded"])
    print(f"\n{len(manifest)} captures in {out} ({problems} with problems or unloaded); state in {path.name}")
    return 1 if problems else 0


def _note(entry: dict[str, Any]) -> str:
    """What a reviewer has to know about one capture, on the line that names it."""
    notes = list(entry["problems"])
    if not entry["loaded"]:
        notes.append("nothing loaded: no result shown and no empty state stated")
    return "; ".join(notes) or "OK"


class _nothing:
    """A no-op context manager, so the capture loop reads the same either way."""

    def __enter__(self) -> None:
        return None

    def __exit__(self, *_exc: object) -> None:
        return None


def _filter_state(filters: Any) -> dict[str, Any]:
    """The population the sidebar describes, as JSON: criterion id -> value."""
    return {criterion: _plain(value) for criterion, value in filters.capture_state().as_dict().items()}


def _plain(value: Any) -> Any:
    """``value`` with its dataclasses, enums and tuples turned into JSON types."""
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return {field.name: _plain(getattr(value, field.name)) for field in dataclasses.fields(value)}
    if isinstance(value, enum.Enum):
        return value.value
    if isinstance(value, (list, tuple, set, frozenset)):
        return [_plain(item) for item in value]
    if isinstance(value, dict):
        return {str(key): _plain(item) for key, item in value.items()}
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    return str(value)


def _dataset(corpus: Any) -> dict[str, Any]:
    """What the screenshots were drawn from, so a picture can be reproduced."""
    return {
        "cash_hands": corpus.cash_hands_count,
        "tournaments": len(corpus.tourneys),
        "rooms": sorted({hand.site for hand in corpus.cash_hands}),
        "hero_net": {currency: str(value) for currency, value in corpus.hero_net.items()},
        "hero": "profile spanning PokerStars and Winamax",
    }


def _qt_version() -> str:
    from PySide6 import __version__

    return __version__


if __name__ == "__main__":
    raise SystemExit(main())
