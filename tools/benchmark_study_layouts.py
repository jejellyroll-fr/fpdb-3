"""Measure saved-study panel redraws on the synthetic NLHE golden corpus."""

from __future__ import annotations

import argparse
import os
import statistics
import tempfile
import time
from pathlib import Path


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repetitions", type=int, default=20)
    args = parser.parse_args()
    if args.repetitions < 1:
        parser.error("repetitions must be positive")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication  # noqa: PLC0415

    from fpdb_3_legacy.Database import Database  # noqa: PLC0415
    from fpdb_3_legacy.GuiStudyDashboard import GuiStudyDashboard  # noqa: PLC0415
    from fpdb_3_legacy.GuiStudyLayouts import default_layout  # noqa: PLC0415
    from fpdb_3_legacy.Importer import Importer  # noqa: PLC0415
    from fpdb_3_legacy.research_studies import builtin_studies  # noqa: PLC0415
    from fpdb_3_legacy.research_study_layouts import open_layout  # noqa: PLC0415
    from tests.helpers import analytics_golden as golden  # noqa: PLC0415

    app = QApplication([])
    with tempfile.TemporaryDirectory() as directory:
        config = golden.build_config(Path(directory))
        db = Database(config)
        db.recreate_tables()
        importer = Importer(caller=None, settings={"testData": False, "threads": 1}, config=config, sql=None)
        importer.database = db
        for path in golden.golden_files():
            importer.addImportFile(str(path), "PokerStars")
        importer.runImport()
        registry = builtin_studies()
        model = open_layout(default_layout(registry, "preflop_rfi", "Benchmark"), registry)
        dashboard = GuiStudyDashboard(config, None, None, db, model=model, layout_registry=registry)
        dashboard.resize(960, 720)
        dashboard.show()

        def wait_for_panel(row: int) -> None:
            dashboard.panel_list.setCurrentRow(row)
            deadline = time.monotonic() + 15
            while model.fingerprint(model.state.active_panel) not in dashboard._results:
                if time.monotonic() > deadline:
                    raise TimeoutError("Panel did not finish")
                app.processEvents()
                time.sleep(0.001)
            app.processEvents()

        wait_for_panel(0)
        wait_for_panel(1)
        times = []
        for i in range(args.repetitions):
            start = time.perf_counter()
            wait_for_panel(i % 2)
            dashboard.grab()
            times.append((time.perf_counter() - start) * 1000)
        print(f"golden NLHE, cached panel redraw, {len(times)} samples, median {statistics.median(times):.2f} ms, "
              f"max {max(times):.2f} ms")
        dashboard.close()
        app.processEvents()


if __name__ == "__main__":
    main()
