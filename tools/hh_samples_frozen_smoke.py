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

# Synthetic hand used to establish a real, private batch preview.
_BATCH_HAND = "PokerStars Hand #880000000002: Tournament #9900000001, $10+$1 USD HORSE (Hold'em Limit) - Level II (30/60) - 2024/01/15 12:03:00 ET\nTable '9900000001 3' 8-max Seat #1 is the button\nSeat 1: Alice (1500 in chips)\nSeat 2: Bob (1500 in chips)\nSeat 3: Charlie (1500 in chips)\nSeat 4: David (1500 in chips)\nSeat 5: Emma (1500 in chips)\nBob: posts small blind 15\nCharlie: posts big blind 30\n*** HOLE CARDS ***\nDealt to Charlie [As Kd]\nDavid: folds\nEmma: folds\nAlice: folds\nBob: calls 15\nCharlie: checks\n*** FLOP *** [2c 7d Th]\nBob: checks\nCharlie: bets 30\nBob: folds\nUncalled bet (30) returned to Charlie\nCharlie collected 60 from pot\nCharlie: doesn't show hand\n*** SUMMARY ***\nTotal pot 60 | Rake 0\nBoard [2c 7d Th]\nSeat 1: Alice (button) folded before Flop (didn't bet)\nSeat 2: Bob (small blind) folded on the Flop\nSeat 3: Charlie (big blind) collected (60)\nSeat 4: David folded before Flop (didn't bet)\nSeat 5: Emma folded before Flop (didn't bet)\n"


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


def _check_batch_reset(dialog, batch, selected, original, wait_for, settled):
    # A late result must not replace the restored sample or alter the real batch.
    preview = batch._preview
    approved = batch.approve.isChecked()
    if preview is None or not preview.report.ready or not approved:
        raise AssertionError("batch did not reach an approved preview")
    dialog.examples.setCurrentIndex(1)
    dialog._reset()
    wait_for(settled)
    if "Hero" not in dialog.preview.toPlainText() or "Triple Draw" in dialog.preview.toPlainText():
        raise AssertionError("a superseded sample reappeared")
    if batch.inputs.count() != 1 or batch._input_path(batch.inputs.item(0)) != str(selected):
        raise AssertionError("sample changed the real batch selection")
    if selected.read_bytes() != original or batch._preview is not preview or batch.approve.isChecked() != approved:
        raise AssertionError("sample changed the batch preview or approval")


def _batch_closed(batch):
    from shiboken6 import isValid

    return not isValid(batch) or (batch._active is None and not batch._superseded and not batch.isVisible())


def _prepare_batch(batch, wait_for):
    wait_for(lambda: batch._active is None and batch._preview is not None)
    if not batch._preview.report.ready:
        raise AssertionError("batch preview is not ready")
    batch.review_export.click()
    batch.approve.setChecked(True)


def exercise(folder: Path) -> dict:
    from PySide6.QtWidgets import QApplication

    from fpdb_3_legacy.hh_batch_dialog import HandHistoryBatchDialog
    from fpdb_3_legacy.hh_sample_dialog import SampleDialog

    app = QApplication.instance() or QApplication([])
    selected = folder / "selected-batch.txt"
    original = _BATCH_HAND.encode("utf-8")
    selected.write_bytes(original)
    batch = HandHistoryBatchDialog()
    batch.profile.setCurrentIndex(1)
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
        _prepare_batch(batch, wait_for)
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
        _check_batch_reset(dialog, batch, selected, original, wait_for, settled)
    finally:
        try:
            dialog.close()
            wait_for(lambda: not dialog._jobs)
        finally:
            batch.close()
            wait_for(lambda: _batch_closed(batch))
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
