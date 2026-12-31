"""Time Version probes independently without opening a poker profile."""

import json
import platform
import time
from pathlib import Path

from PySide6.QtCore import qVersion
from PySide6.QtWidgets import QApplication

from fpdb_3_legacy import GuiVersionInfo, version_info


class SyntheticDatabase:
    def get_backend_name(self):
        return "SQLite"

    def is_connected(self):
        return True


def main():
    app = QApplication([])
    root = Path("fpdb_3_legacy").resolve()
    samples = []

    def measure(name, operation):
        start = time.perf_counter()
        value = operation()
        samples.append({"phase": name, "ms": (time.perf_counter() - start) * 1000})
        return value

    for pass_number in range(2):
        samples.append({"pass": pass_number})
        for args in (
            ["rev-parse", "--short", "HEAD"],
            ["rev-parse", "--abbrev-ref", "HEAD"],
            ["status", "--porcelain"],
        ):
            measure("git " + " ".join(args), lambda args=args: version_info._run_git(args, root))
        for module in ("numpy", "pandas"):
            measure("import " + module, lambda module=module: version_info._module_version(module))
        measure("platform", platform.platform)
        database = measure("database snapshot", lambda: version_info.database_status(SyntheticDatabase()))
        report = measure(
            "complete collection",
            lambda database=database: version_info.collect_report_from_snapshot("synthetic", "synthetic.xml", database),
        )
        widget = GuiVersionInfo.GuiVersionInfo(version="synthetic")
        widget.report = report
        widget._loading = False
        measure(
            "HTML and document layout",
            lambda widget=widget: (widget.browser.setHtml(widget._build_html()), widget.browser.document().size()),
        )
        widget.close()
    print(
        json.dumps(
            {
                "python": platform.python_version(),
                "qt": qVersion(),
                "os": platform.system(),
                "architecture": platform.machine(),
                "samples": samples,
            },
            indent=2,
        )
    )
    app.quit()


if __name__ == "__main__":
    main()
