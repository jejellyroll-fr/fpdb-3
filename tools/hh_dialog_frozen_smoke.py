"""Check the packaged hand-history review dialog on a disposable bundle (#1630).

Run with `python -m tools.hh_dialog_frozen_smoke --bundle PATH_TO_BUNDLE`.
The probe uses only synthetic input and the worker's isolated environment.
"""

import argparse
import json
import os
import re
import sys
from pathlib import Path

EXPECTED_EVIDENCE = {"status": "passed", "dialog_review": "passed", "reviewed_save": "passed"}

_HAND = """PokerStars Hand #900000000901: Tournament #9900000009, $10+$1 USD Hold'em No Limit - Level I (10/20) - 2024/01/15 12:00:00 ET
Table '9900000009 1' 9-max Seat #1 is the button
Seat 1: SmokeAlice (1500 in chips)
Seat 2: SmokeBob (1500 in chips)
SmokeAlice: posts small blind 10
SmokeBob: posts big blind 20
*** HOLE CARDS ***
Dealt to SmokeAlice [Ah Kd]
SmokeAlice: folds
Uncalled bet (10) returned to SmokeBob
SmokeBob collected 20 from pot
SmokeBob: doesn't show hand
*** SUMMARY ***
Total pot 20 | Rake 0
Seat 1: SmokeAlice (button) (small blind) folded before Flop
Seat 2: SmokeBob (big blind) collected (20)
"""


def _space(widget):
    from PySide6.QtCore import QCoreApplication, QEvent, Qt
    from PySide6.QtGui import QKeyEvent

    for event_type in (QEvent.Type.KeyPress, QEvent.Type.KeyRelease):
        QCoreApplication.sendEvent(widget, QKeyEvent(event_type, Qt.Key.Key_Space, Qt.KeyboardModifier.NoModifier))


def exercise(folder):
    from PySide6.QtWidgets import QApplication

    from fpdb_3_legacy.hh_batch_dialog import HandHistoryBatchDialog

    app = QApplication.instance() or QApplication([])
    source = folder / "synthetic é.txt"
    source.write_text(_HAND, encoding="utf-8")
    dialog = HandHistoryBatchDialog()
    try:
        dialog.resize(640, 480)
        dialog.show()
        app.processEvents()
        dialog._add([str(source)])
        dialog.destination.setText(str(folder / "reviewed"))
        dialog.review.click()
        job = dialog._active
        if job is None:
            raise AssertionError("review did not start")
        _wait_job(job)
        _check_review(dialog, _space)
        dialog.review_export.click()
        dialog.approve.setFocus()
        _space(dialog.approve)
        dialog.save.click()
        if dialog._active is None:
            raise AssertionError("save did not start")
        _wait_job(dialog._active)
        output = folder / "reviewed"
        files = [path for path in output.rglob("*") if path.is_file()]
        if len(files) != 1 or any(b"SmokeAlice" in path.read_bytes() or b"SmokeBob" in path.read_bytes()
                                  for path in files):
            raise AssertionError("reviewed output missing or unmasked")
    finally:
        dialog.close()
        app.processEvents()
    if source.read_text(encoding="utf-8") != _HAND:
        raise AssertionError("source changed")
    return {"status": "passed", "dialog_review": "passed", "reviewed_save": "passed"}


class ProbeJobError(Exception):
    """A safe worker reason code, without private paths or messages."""


def _wait_job(job):
    from PySide6.QtCore import QEventLoop, QTimer

    loop = QEventLoop()
    timer = QTimer()
    timer.setSingleShot(True)
    poll = QTimer()
    failures = []

    def failed(code):
        failures.append(code if re.fullmatch(r"[a-z_]+(?:\.[a-z_]+)+", code) else "worker.failed")
        loop.quit()

    timer.timeout.connect(loop.quit)
    job.finished.connect(loop.quit)
    job.failed.connect(failed)
    # The dialog can disconnect the job's signals while retiring it.
    # Poll the announcement as well so a save cannot strand the probe.
    def check_done():
        if hasattr(job, "done") and job.done():
            error = job._session.error
            if error is not None:
                failed(error.code)
            loop.quit()

    poll.timeout.connect(check_done)
    poll.start(20)
    timer.start(120_000)
    loop.exec()
    timed_out = not timer.isActive()
    timer.stop()
    poll.stop()
    if failures or timed_out:
        raise ProbeJobError(failures[0] if failures else "worker.timeout")


def _check_review(dialog, press_space):
    from PySide6.QtGui import QAccessible

    if not dialog._preview or not dialog._preview.report.ready or dialog.original.isVisible():
        raise AssertionError("preview was not private and ready")
    if not dialog.settings_toggle.isVisible():
        raise AssertionError("compact settings are unavailable")
    for control in (dialog.settings_toggle, dialog.review_export, dialog.approve, dialog.save):
        interface = QAccessible.queryAccessibleInterface(control)
        if interface is None or not interface.text(QAccessible.Text.Name):
            raise AssertionError("review control lacks an accessible name")
    dialog.settings_toggle.setFocus()
    press_space(dialog.settings_toggle)
    if not dialog.settings_scroll.isVisible():
        raise AssertionError("keyboard could not open settings")
    dialog.reveal.click()
    if not dialog.original.isVisible():
        raise AssertionError("explicit reveal failed")
    dialog.review_export.click()
    if dialog.original.isVisible() or dialog.save.isEnabled():
        raise AssertionError("export exposed source or retained approval")
    dialog.approve.setFocus()
    press_space(dialog.approve)
    if not dialog.save.isEnabled():
        raise AssertionError("keyboard approval failed")
    dialog.back_to_preview.click()
    if dialog.approve.isChecked() or dialog.save.isEnabled():
        raise AssertionError("returning to review did not revoke approval")


def main():
    if getattr(sys, "frozen", False):
        try:
            result = exercise(Path(os.environ["FPDB_HH_SMOKE_ROOT"]))
        except ProbeJobError as error:
            result = {"status": "failed", "error_type": type(error).__name__, "error_code": str(error)}
        except Exception as error:  # Do not expose private paths or parser messages.
            result = {"status": "failed", "error_type": type(error).__name__}
        Path(os.environ["FPDB_HH_SMOKE_RESULT"]).write_text(json.dumps(result), encoding="utf-8")
        return 0 if result["status"] == "passed" else 1
    from tools.frozen_probe_runner import run_bundle

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bundle", type=Path, required=True)
    return run_bundle(parser.parse_args().bundle, probe_source=Path(__file__), expected_evidence=EXPECTED_EVIDENCE)


if __name__ == "__main__":
    raise SystemExit(main())
