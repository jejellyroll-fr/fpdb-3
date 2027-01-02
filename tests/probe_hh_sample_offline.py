"""Subprocess probe for the offline, scaled sample dialog."""

import os
import time
from pathlib import Path

from PySide6.QtWidgets import QApplication

from fpdb_3_legacy.hh_batch_dialog import HandHistoryBatchDialog
from fpdb_3_legacy.hh_sample_dialog import SampleDialog


def main():
    root = Path(os.environ["FPDB_SAMPLE_PROBE_ROOT"])
    app = QApplication([])
    source = root / "selected.txt"
    source.write_bytes(b"synthetic selection")
    main_dialog = HandHistoryBatchDialog()
    main_dialog._add([str(source)])
    main_dialog.show()
    dialog = SampleDialog(main_dialog)
    dialog.resize(480, 320)
    dialog.show()

    def settle():
        deadline = time.monotonic() + 90
        while time.monotonic() < deadline:
            app.processEvents()
            if dialog._started and not dialog._jobs:
                return
            time.sleep(0.01)
        raise AssertionError("sample did not settle")

    try:
        settle()
        assert dialog.devicePixelRatioF() >= 2
        for control in (dialog.examples, dialog.load, dialog.reset, dialog.close_button):
            assert control.isVisible() and dialog.rect().contains(control.geometry())
        assert "Hero" in dialog.preview.toPlainText()
        dialog.examples.setCurrentIndex(1)
        settle()
        assert "Triple Draw" in dialog.preview.toPlainText()
        dialog._reset()
        settle()
        assert "Hero" in dialog.preview.toPlainText()
        assert main_dialog.inputs.count() == 1
        assert main_dialog._input_path(main_dialog.inputs.item(0)) == str(source)
        assert source.read_bytes() == b"synthetic selection"
    finally:
        dialog.close()
        app.processEvents()
        main_dialog.close()


if __name__ == "__main__":
    main()
