"""Build one disposable bundle and verify the sample and review dialogs."""

import subprocess  # nosec B404
import sys
import tempfile
from pathlib import Path

from tools.hh_build_frozen_smoke import ROOT, build_command


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="fpdb-hh-dialog-build-") as directory:
        output = Path(directory)
        subprocess.run(build_command(ROOT, output), cwd=ROOT, check=True)  # noqa: S603  # nosec B603  # nosemgrep
        bundle = output / "dist" / ("fpdb.app" if sys.platform == "darwin" else "fpdb")
        for module in ("tools.hh_samples_frozen_smoke", "tools.hh_dialog_frozen_smoke"):
            result = subprocess.run(  # noqa: S603  # nosec B603  # nosemgrep
                [sys.executable, "-m", module, "--bundle", str(bundle)], cwd=ROOT, check=False,
            )
            if result.returncode:
                return result.returncode
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
