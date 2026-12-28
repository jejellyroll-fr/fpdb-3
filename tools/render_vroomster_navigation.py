#!/usr/bin/env python3
"""Capture actual report widgets in the navigation host on a disposable corpus.

Run from the repository root with QT_QPA_PLATFORM=offscreen. These are assembled
Qt widgets, not native desktop or packaged-installation certification.
"""

from __future__ import annotations

import argparse
import builtins
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PySide6.QtCore import QLocale
from PySide6.QtGui import QFontInfo
from PySide6.QtWidgets import QApplication, QMainWindow, QTabWidget

from fpdb_3_legacy import Hand, L10n
from fpdb_3_legacy.i18n_compile import compile_locale
from fpdb_3_legacy.nav_sidebar import NavigationHost, entry_for_tab
from fpdb_3_legacy.replay_render import RenderOptions, render_frame_image
from fpdb_3_legacy.replay_skin_renderer import load_skin_renderer
from fpdb_3_legacy.results_calendar import ResultsCalendar
from fpdb_3_legacy.ThemeManager import ThemeManager
from tools import report_corpus, report_screens


def capture_report(corpus, manager, out, language, theme, screen, size, modern=True):
    window = QMainWindow()
    tabs = QTabWidget()
    host = NavigationHost(tabs)
    window.setCentralWidget(host)
    host.set_modern(modern)
    corpus.config.general["navigation_layout"] = "sidebar" if modern else "classic"
    assembly = None
    if screen == "calendar":
        page = ResultsCalendar(corpus.config, corpus.db.sql, None, manager.get_theme_colors())
        report_corpus.select_hero(page.filters)
        page.refresh()
        report_screens.settle(lambda: page.results is not None, timeout_ms=15000)
        if page.results is None:
            raise RuntimeError("Calendar did not load")
    else:
        name = "ring player stats" if screen == "statistics" else "hand viewer"
        assembly = report_screens.assemble(name, corpus, chips=None)
        page = assembly.page
        if screen == "hands":
            model = page.filterModel
            hand_id = model.index(0, page.colnum["HandId"]).data()
            page._select_hand_row(hand_id)
    title = {"statistics": "Ring Player Stats", "hands": "Hand Viewer", "calendar": "Results Calendar"}[screen]
    tabs.addTab(page, title)
    host.sidebar.set_current(entry_for_tab(title))
    window.resize(*size)
    window.show()
    report_screens.settle()
    layout = "sidebar" if modern else "classic"
    filename = f"{language}-{Path(theme).stem}-{screen}-{layout}-{size[0]}x{size[1]}.png"
    if not window.grab().save(str(out / filename)):
        raise RuntimeError(f"Unable to save {filename}")
    record = {
        "file": filename,
        "language": language,
        "theme": theme,
        "screen": screen,
        "requested_size": list(size),
        "size": [window.width(), window.height()],
        "content_size": [page.width(), page.height()],
        "device_pixel_ratio": window.devicePixelRatioF(),
        "backend": QApplication.platformName(),
        "locale": QLocale().name(),
        "font": [QFontInfo(page.font()).family(), QFontInfo(page.font()).pointSizeF()],
        "platform": window.windowHandle().screen().name(),
        "layout": layout,
        "source": "repository fixture corpus",
    }
    window.hide()
    if assembly is not None:
        report_screens.close(assembly)
    else:
        page.shutdown_workers()
        page.close_owned_database()
    window.deleteLater()
    report_screens.application().processEvents()
    return record


def capture_scenes(corpus, out):
    row = corpus.db.get_cursor().execute("SELECT id FROM Hands WHERE tourneyId IS NULL ORDER BY id LIMIT 1").fetchone()
    hand = Hand.hand_factory(row[0], corpus.config, corpus.db)
    hand.hero = hand.players[0][1]
    records = []
    for skin in ("builtin", "obsidian"):
        for deck in ("simple", "simple_4color"):
            renderer = load_skin_renderer(ROOT / "gfx/replay-skins/obsidian") if skin == "obsidian" else None
            options = RenderOptions(
                logical_width=900,
                logical_height=620,
                deck_type=deck,
                graphics_path=corpus.config.graphics_path,
                hero_name=hand.hero,
                skin=renderer,
                skin_from_env=False,
                header_info="Sample hand",
            )
            frame = render_frame_image(hand, 2, options)
            filename = f"scene-{skin}-{deck}.png"
            if not frame.image.save(str(out / filename)):
                raise RuntimeError(f"Unable to save {filename}")
            records.append({"file": filename, "frame": 2, "skin": skin, "deck": deck})
    return records


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    report_screens.application()
    compile_locale(ROOT / "locale", "fr_FR")
    records = []
    with tempfile.TemporaryDirectory(prefix="fpdb-navigation-") as work:
        corpus = report_corpus.build_corpus(Path(work))
        manager = ThemeManager()
        manager.initialize(config=corpus.config)
        for language in ("en", "fr_FR"):
            if language == "en":
                builtins._ = lambda text: text
            else:
                L10n.set_translation(language)
            for theme in ("graphite.xml", "graphite_felt.xml", "graphite_ledger.xml"):
                if not manager.set_qt_material_theme(theme, save=False):
                    raise RuntimeError(f"Unable to apply {theme}")
                for screen in ("statistics", "hands", "calendar"):
                    size = (1580, 980) if screen == "calendar" else (1366, 768)
                    records.append(capture_report(corpus, manager, args.out, language, theme, screen, size))
        if not manager.set_qt_material_theme("graphite.xml", save=False):
            raise RuntimeError("Unable to apply graphite.xml")
        for size in ((960, 768), (1264, 768), (1920, 1080)):
            records.append(capture_report(corpus, manager, args.out, "fr_FR", "graphite.xml", "hands", size))
        records.append(
            capture_report(corpus, manager, args.out, "fr_FR", "graphite.xml", "statistics", (1366, 768), modern=False)
        )
        records.extend(capture_scenes(corpus, args.out))
        corpus.db.disconnect()
    (args.out / "manifest.json").write_text(json.dumps(records, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
