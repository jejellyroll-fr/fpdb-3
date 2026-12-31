"""Capture the hand review UI using only the repository's synthetic histories."""

import argparse
import builtins
import gettext
import io
import json
import tempfile
import time
from pathlib import Path

from PySide6.QtCore import QPoint
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from fpdb_3_legacy.hh_batch_dialog import HandHistoryBatchDialog
from fpdb_3_legacy.i18n_compile import generate_mo, parse_po
from tests.helpers.hh_synthetic import HORSE_TRANSCRIPT


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--fr", action="store_true")
    parser.add_argument("--baseline", action="store_true")
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    if args.fr:
        catalog = Path(__file__).resolve().parents[1] / "locale" / "fpdb-fr_FR.po"
        builtins._ = gettext.GNUTranslations(io.BytesIO(generate_mo(parse_po(catalog)))).gettext
    app = QApplication([])
    manifest = {}

    def capture(name, window, action):
        app.processEvents()
        point = action.mapTo(window, QPoint())
        manifest[name] = {
            "window": [window.width(), window.height()],
            "action": [point.x(), point.y(), action.width(), action.height()],
            "available": [window.screen().availableGeometry().width(), window.screen().availableGeometry().height()],
            "device_pixel_ratio": window.devicePixelRatioF(),
            "platform": app.platformName(),
        }
        if not window.grab().save(str(args.out / (name + ".png"))):
            raise RuntimeError("Could not save the Qt capture")

    with tempfile.TemporaryDirectory(prefix="fpdb-synthetic-") as directory:
        source = Path(directory) / "synthetic-horse.txt"
        source.write_text(HORSE_TRANSCRIPT, encoding="utf-8")
        dialog = HandHistoryBatchDialog()
        dialog.show()
        QTest.qWait(100)
        dialog.resize(1000, 650)
        dialog._add([str(source)])
        if args.baseline:
            dialog.review.click()
        deadline = time.monotonic() + 30
        while dialog._preview is None and time.monotonic() < deadline:
            QTest.qWait(50)
        if dialog._preview is None or not dialog._preview.report.ready:
            raise RuntimeError("Synthetic preview did not validate")
        action = getattr(dialog, "review_export", dialog.close_button) if args.baseline else dialog.review_export
        capture("before" if args.baseline else "preview", dialog, action)
        if not args.baseline:
            dialog.reveal.click()
            capture("comparison", dialog, dialog.review_export)
            dialog.reveal.click()
            dialog.resize(640, 680)
            QTest.qWait(50)
            capture("compact", dialog, dialog.review_export)
            dialog.resize(1000, 650)
            QTest.qWait(50)

            dialog.review_export.click()
            QTest.qWait(50)
            capture("export", dialog, dialog.save)
        dialog.close()
        app.processEvents()
    (args.out / ("before.json" if args.baseline else "manifest.json")).write_text(
        json.dumps(manifest, indent=2) + "\n", encoding="utf-8"
    )


if __name__ == "__main__":
    main()
