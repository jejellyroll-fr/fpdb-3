#!/usr/bin/env python3
"""Measure scripted catalogue navigation in the current Qt checkout without a database.

Use benchmark_study_explorer.py for SQL populations and completed panel timing.
"""

from __future__ import annotations

import argparse
import json
import platform
import sqlite3
import sys
import tempfile
import time
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tools.benchmark_study_explorer import summarize  # noqa: E402

SCENARIOS = (
    ("cash_cbet_ip", "srp_pfr_ip_flop", "holdem", False, "cbet"),
    ("mtt_open_depth", "mtt_preflop_rfi", "holdem", True, "first-in"),
    ("plo4_river", "plo_river_srp_bb_facing_barrel", "omahahi", False, "omaha-river"),
    ("favorite", "preflop_rfi", "holdem", False, None),
)
SEARCH = {"cash_cbet_ip": "c-bet", "mtt_open_depth": "mtt", "plo4_river": "river", "favorite": "preflop"}


def timed(action):
    start = time.perf_counter_ns()
    result = action()
    return result, (time.perf_counter_ns() - start) / 1e6


def run_discovery(repetitions=20, catalogue_size=0, width=1200):  # noqa: C901, PLR0915
    """Return per-route summaries after verifying both routes select the same panel."""
    from PySide6.QtCore import QLocale, Qt, qVersion
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication

    from fpdb_3_legacy.GuiStudyExplorer import GuiStudyExplorer
    from fpdb_3_legacy.research_studies import StudyRegistry, builtin_studies
    from fpdb_3_legacy.research_study_dashboard import StudyDashboardModel

    if repetitions < 1:
        raise ValueError("Repetitions must be positive")
    app = QApplication.instance() or QApplication([])
    registry = builtin_studies()
    if catalogue_size and catalogue_size < len(registry.studies):
        raise ValueError("Catalogue size is smaller than the built-in catalogue")
    if catalogue_size:
        original = registry.studies
        extra = tuple(replace(original[i % len(original)], id=f"benchmark_{i:06d}",
                              title=f"{original[i % len(original)].title} [synthetic {i:06d}]")
                      for i in range(catalogue_size - len(original)))
        registry = StudyRegistry((*original, *extra))
    results = {}
    with tempfile.TemporaryDirectory() as temporary, patch.object(
        sqlite3, "connect", side_effect=AssertionError("Catalogue navigation opened SQLite"),
    ):
        for repetition in range(repetitions):
            for name, study, game, tournament, question in SCENARIOS:
                contracts = []
                for mode in ("browse", "guided") if question else ("favorites",):
                    path = Path(temporary) / f"{repetition}-{name}-{mode}.json"
                    def create(path=path):
                        widget = GuiStudyExplorer(registry=registry, state_path=path)
                        widget.resize(width, 900)
                        widget.show()
                        app.processEvents()
                        return widget

                    widget, startup = timed(create)
                    try:
                        widget.game_combo.setCurrentIndex(widget.game_combo.findData(game))
                        widget.format_combo.setCurrentIndex(widget.format_combo.findData(tournament))
                        scrolls = []
                        widget.study_list.verticalScrollBar().valueChanged.connect(scrolls.append)
                        if mode == "guided":
                            widget._set_mode("guided")
                            def choose_question():
                                combo = widget.question_combo
                                QTest.keyClick(combo, Qt.Key.Key_Home)
                                for _ in range(combo.findData(question)):
                                    QTest.keyClick(combo, Qt.Key.Key_Down)
                            _, search = timed(choose_question)
                        elif mode == "favorites":
                            widget._toggle_favorite(study)
                            _, search = timed(lambda: widget._choose_navigation(("collection", "favorites")))
                        else:
                            _, search = timed(lambda: QTest.keyClicks(widget.search_edit, SEARCH[name]))

                        def preview():
                            if not widget.study_rows.select_id(study):
                                raise ValueError(f"{name}: study not found")
                            widget._reveal_detail()
                            widget.detail.title.repaint()
                            app.processEvents()

                        _, preview_ms = timed(preview)
                        panel = widget.selected_panel_id()
                        model = StudyDashboardModel(widget._preview_selection(), initial_panel_id=panel)
                        contracts.append((panel, model.panel(panel), model.state.comparison))
                        _, back = timed(lambda: (widget._back_to_list(), app.processEvents()))
                        record = results.setdefault(f"{name}/{mode}", {"startup_ms": [], "search_ms": [],
                            "preview_ms": [], "return_ms": [], "scroll_changes": [], "wrong_turns": [],
                            "scripted_steps": []})
                        for key, value in (("startup_ms", startup), ("search_ms", search),
                                           ("preview_ms", preview_ms), ("return_ms", back),
                                           ("scroll_changes", len(scrolls)), ("wrong_turns", 0),
                                           ("scripted_steps", 4 if widget._compact else 3)):
                            record[key].append(value)
                    finally:
                        widget.close()
                        widget.deleteLater()
                        app.processEvents()
                if len(contracts) == 2 and contracts[0] != contracts[1]:
                    raise ValueError(f"{name}: guided and browse panel definitions differ")
    return {"metadata": {"os": platform.platform(), "qt": qVersion(), "backend": app.platformName(),
                         "locale": QLocale().name(), "width": width, "height": 900,
                         "catalogue_size": len(registry.studies), "repetitions": repetitions,
                         "measurement": "scripted Qt navigation; no SQL or panel execution"},
            "results": {name: {metric: summarize(values) for metric, values in series.items()}
                        for name, series in results.items()}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repetitions", type=int, default=20)
    parser.add_argument("--catalogue-size", type=int, default=0)
    parser.add_argument("--width", type=int, default=1200)
    args = parser.parse_args()
    print(json.dumps(run_discovery(args.repetitions, args.catalogue_size, args.width), indent=2))


if __name__ == "__main__":
    main()
