"""``python -m fpdb_3_legacy.tiramisu``: open the launcher."""

from __future__ import annotations

import sys

from PySide6.QtWidgets import QApplication

from fpdb_3_legacy.tiramisu.window import LauncherWindow


def main() -> int:
    app = QApplication.instance() or QApplication(sys.argv)
    window = LauncherWindow()
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
