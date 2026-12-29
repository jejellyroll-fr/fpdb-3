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


class Journey:
    """Count scripted interactions and reject routes that reach the wrong state."""

    def __init__(self):
        self.steps = 0
        self.wrong_turns = 0
        self.stale_updates = 0

    def step(self, action, reached):
        self.steps += 1
        action()
        if not reached():
            self.wrong_turns += 1
            raise ValueError("Scripted navigation did not reach its expected state")

    def check_selection(self, widget, study):
        selected = widget._selected
        if widget.study_rows.selected_id() != study or selected is None or selected.id != study:
            self.stale_updates += 1
            raise ValueError("Study preview does not match the selected row")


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
    sqlite_attempts = []

    def reject_sqlite(*args, **kwargs):
        sqlite_attempts.append((args, kwargs))
        raise AssertionError("Catalogue navigation opened SQLite")

    with tempfile.TemporaryDirectory() as temporary, patch.object(
        sqlite3, "connect", side_effect=reject_sqlite,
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
                        journey = Journey()
                        widget.game_combo.setCurrentIndex(widget.game_combo.findData(game))
                        widget.format_combo.setCurrentIndex(widget.format_combo.findData(tournament))
                        scrolls = []
                        widget.study_list.verticalScrollBar().valueChanged.connect(scrolls.append)
                        def search_route(mode=mode, journey=journey, widget=widget, question=question, study=study, name=name):
                            if mode == "guided":
                                journey.step(lambda: widget._set_mode("guided"), lambda: widget._mode == "guided")
                                combo = widget.question_combo
                                def choose_question():
                                    QTest.keyClick(combo, Qt.Key.Key_Home)
                                    for _ in range(combo.findData(question)):
                                        QTest.keyClick(combo, Qt.Key.Key_Down)
                                journey.step(choose_question, lambda: widget._question_id == question)
                            elif mode == "favorites":
                                journey.step(lambda: widget._toggle_favorite(study),
                                             lambda: widget.model.is_favorite(study))
                                journey.step(lambda: widget._choose_navigation(("collection", "favorites")),
                                             lambda: widget._collection == "favorites")
                            else:
                                journey.step(lambda: QTest.keyClicks(widget.search_edit, SEARCH[name]),
                                             lambda: widget.search_edit.text() == SEARCH[name])
                            app.processEvents()

                        _, search = timed(search_route)

                        def preview(journey=journey, widget=widget, study=study):
                            journey.step(lambda: widget.study_rows.select_id(study),
                                         lambda: widget.study_rows.selected_id() == study)
                            journey.check_selection(widget, study)
                            if widget._compact:
                                journey.step(widget._reveal_detail, lambda: widget.pane_switcher.active() == 1)
                            widget.detail.title.repaint()
                            app.processEvents()
                            journey.check_selection(widget, study)

                        _, preview_ms = timed(preview)
                        panel = widget.selected_panel_id()
                        model = StudyDashboardModel(widget._preview_selection(), initial_panel_id=panel)
                        contracts.append((panel, model.panel(panel), model.state.comparison))
                        back = None
                        if widget._compact:
                            def return_to_list(journey=journey, widget=widget):
                                journey.step(widget._back_to_list, lambda: widget.pane_switcher.active() == 0)
                                app.processEvents()
                            _, back = timed(return_to_list)
                        record = results.setdefault(f"{name}/{mode}", {"startup_ms": [], "search_ms": [],
                            "preview_ms": [], "scroll_changes": [], "wrong_turns": [],
                            "scripted_steps": [], "stale_updates": [], "sqlite_connections": []})
                        if back is not None:
                            record.setdefault("return_ms", []).append(back)
                        for key, value in (("startup_ms", startup), ("search_ms", search),
                                           ("preview_ms", preview_ms), ("scroll_changes", len(scrolls)),
                                           ("wrong_turns", journey.wrong_turns), ("scripted_steps", journey.steps),
                                           ("stale_updates", journey.stale_updates),
                                           ("sqlite_connections", len(sqlite_attempts))):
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
