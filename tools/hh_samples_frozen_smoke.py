"""Exercise the local sample dialog in a disposable packaged application.

Run with ``python tools/hh_samples_frozen_smoke.py --bundle dist/fpdb.app``.
The probe uses the same isolated bundle launcher as the batch smoke.
"""

import argparse
import json
import os
import sys
import time
from pathlib import Path
from unittest.mock import patch


def _check_local_sample(dialog, folder, wait_for, settled):
    from PySide6.QtWidgets import QFileDialog

    from fpdb_3_legacy.hh_samples import SAMPLES

    source = folder / "private-sample.txt"
    original = SAMPLES[0].text.replace("Charlie", "PrivateMarker").encode("utf-8")
    source.write_bytes(original)
    with patch.object(QFileDialog, "getOpenFileName", return_value=(str(source), "")):
        dialog._load()
    wait_for(settled)
    if not dialog.preview.toPlainText() or "PrivateMarker" in dialog.preview.toPlainText():
        raise AssertionError("local sample was not masked")
    dialog.reset.click()
    wait_for(settled)
    if dialog._local is not None or dialog.examples.count() != len(SAMPLES):
        raise AssertionError("reset retained local sample")
    if "PrivateMarker" in dialog.preview.toPlainText() or source.read_bytes() != original:
        raise AssertionError("reset changed or exposed the source")


def _check_batch_reset(dialog, batch, selected, wait_for, settled):
    # A late result must not replace the restored sample or alter the real batch.
    dialog.examples.setCurrentIndex(1)
    dialog._reset()
    wait_for(settled)
    if "Hero" not in dialog.preview.toPlainText() or "Triple Draw" in dialog.preview.toPlainText():
        raise AssertionError("a superseded sample reappeared")
    if batch.inputs.count() != 1 or batch._input_path(batch.inputs.item(0)) != str(selected):
        raise AssertionError("sample changed the real batch selection")
    if selected.read_bytes() != b"synthetic batch selection" or batch.approve.isChecked():
        raise AssertionError("sample changed or approved the real batch")


def exercise(folder: Path) -> dict:
    from PySide6.QtWidgets import QApplication

    from fpdb_3_legacy.hh_batch_dialog import HandHistoryBatchDialog
    from fpdb_3_legacy.hh_sample_dialog import SampleDialog

    app = QApplication.instance() or QApplication([])
    selected = folder / "selected-batch.txt"
    selected.write_bytes(b"synthetic batch selection")
    batch = HandHistoryBatchDialog()
    batch._add([str(selected)])
    dialog = SampleDialog(batch)

    def wait_for(predicate):
        deadline = time.monotonic() + 90
        while time.monotonic() < deadline:
            app.processEvents()
            if predicate():
                return
            time.sleep(0.02)
        raise AssertionError("sample did not settle")

    def settled():
        return dialog._started and not dialog._jobs

    dialog.show()
    try:
        wait_for(settled)
        if "Hero" not in dialog.preview.toPlainText():
            raise AssertionError("first sample was not masked")
        dialog.examples.setCurrentIndex(1)
        wait_for(settled)
        if "Triple Draw 2-7 Lowball" not in dialog.preview.toPlainText():
            raise AssertionError("draw sample did not validate")
        dialog.examples.setCurrentIndex(2)
        wait_for(settled)
        if dialog.preview.toPlainText() or "blocked" not in dialog.status.text().lower():
            raise AssertionError("ambiguous sample was not blocked")
        _check_local_sample(dialog, folder, wait_for, settled)
        _check_batch_reset(dialog, batch, selected, wait_for, settled)
    finally:
        dialog.close()
        wait_for(lambda: not dialog._jobs)
        batch.close()
    data_dir = os.environ.get("FPDB_DATA_DIR")
    if data_dir and any(path.suffix.lower() in {".db", ".sqlite", ".sqlite3"}
                        for path in Path(data_dir).rglob("*")):
        raise AssertionError("sample created a database in the application data directory")
    return {"builtins": "validated_and_blocked", "local": "masked", "reset": "passed",
            "source": "unchanged", "batch_selection": "unchanged", "approval": "not_granted"}


def main() -> int:
    if getattr(sys, "frozen", False):
        result = Path(os.environ["FPDB_HH_SMOKE_RESULT"])
        try:
            evidence = {"status": "passed", **exercise(Path(os.environ["FPDB_HH_SMOKE_ROOT"]))}
        except Exception as error:  # Keep private paths and parser errors out of evidence.
            evidence = {"status": "failed", "error_type": type(error).__name__}
        result.write_text(json.dumps(evidence), encoding="utf-8")
        return 0 if evidence["status"] == "passed" else 1
    if __package__:
        from tools.frozen_probe_runner import run_bundle
    else:
        from frozen_probe_runner import run_bundle

    parser = argparse.ArgumentParser()
    parser.add_argument("--bundle", type=Path, required=True)
    return run_bundle(parser.parse_args().bundle, probe_source=Path(__file__))


if __name__ == "__main__":
    raise SystemExit(main())
