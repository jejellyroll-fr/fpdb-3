"""Exercise the learning preview in a disposable frozen app outside a checkout."""

import argparse
import json
import os
import sys
import time
from pathlib import Path

EXPECTED_EVIDENCE = {
    "status": "passed", "samples": "passed", "local_preview": "masked", "reset": "passed", "source": "unchanged",
}


def _assert_no_markers(root: Path, source: Path) -> None:
    for path in root.rglob("*"):
        if path.is_file() and path != source:
            if "PRIVATE_SAMPLE" in str(path.relative_to(root)):
                raise AssertionError("local sample path was retained")
            if path.stat().st_size <= 4 * 1024 * 1024:
                data = path.read_bytes()
                if b"PRIVATE_MARKER" in data or b"PRIVATE_SAMPLE" in data:
                    raise AssertionError("local sample marker was retained")


def _wait_for(app, predicate):
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        app.processEvents()
        if predicate():
            return
        time.sleep(0.01)
    raise AssertionError("sample preview timed out")


def exercise(root: Path) -> dict:
    from PySide6.QtWidgets import QApplication, QFileDialog

    from fpdb_3_legacy.hh_sample_dialog import SampleDialog
    from fpdb_3_legacy.hh_samples import SAMPLES

    app = QApplication.instance() or QApplication([])

    dialog = SampleDialog()
    try:
        dialog.show()
        _wait_for(app, lambda: bool(dialog.preview.toPlainText()) and not dialog._jobs)
        if any(name in dialog.preview.toPlainText() for name in ("Alice", "Bob", "Charlie")):
            raise AssertionError("synthetic names appeared in masked preview")
        dialog.examples.setCurrentIndex(1)
        _wait_for(app, lambda: "Triple Draw" in dialog.preview.toPlainText() and not dialog._jobs)
        dialog.examples.setCurrentIndex(2)
        _wait_for(app, lambda: not dialog._jobs and not dialog.preview.toPlainText())
        source = root / "PRIVATE_SAMPLE.txt"
        original = SAMPLES[0].text.replace("Alice", "PRIVATE_MARKER").encode("utf-8")
        source.write_bytes(original)
        choose = QFileDialog.getOpenFileName
        try:
            QFileDialog.getOpenFileName = lambda *_args, **_kwargs: (str(source), "")
            dialog._load()
            _wait_for(app, lambda: bool(dialog.preview.toPlainText()) and not dialog._jobs)
        finally:
            QFileDialog.getOpenFileName = choose
        if "PRIVATE_MARKER" in dialog.preview.toPlainText() or "PRIVATE_SAMPLE" in dialog.status.text():
            raise AssertionError("local marker appeared in public preview")
        dialog._reset()
        _wait_for(app, lambda: bool(dialog.preview.toPlainText()) and not dialog._jobs)
        if dialog._local is not None or source.read_bytes() != original:
            raise AssertionError("reset changed the source or retained the path")
    finally:
        dialog.close()
        _wait_for(app, lambda: not dialog._jobs)
    _assert_no_markers(root, source)
    return {"samples": "passed", "local_preview": "masked", "reset": "passed", "source": "unchanged"}


def main() -> int:
    if getattr(sys, "frozen", False):
        root = Path(os.environ["FPDB_HH_SMOKE_ROOT"])
        result = Path(os.environ["FPDB_HH_SMOKE_RESULT"])
        try:
            evidence = {"status": "passed", **exercise(root)}
        except Exception as error:  # Keep private paths and source text out of diagnostics.
            evidence = {"status": "failed", "error_type": type(error).__name__}
        result.write_text(json.dumps(evidence), encoding="utf-8")
        return 0 if evidence["status"] == "passed" else 1
    from tools.frozen_probe_runner import run_bundle

    parser = argparse.ArgumentParser()
    parser.add_argument("--bundle", type=Path, required=True)
    return run_bundle(parser.parse_args().bundle, probe_source=Path(__file__), expected_evidence=EXPECTED_EVIDENCE)


if __name__ == "__main__":
    raise SystemExit(main())
