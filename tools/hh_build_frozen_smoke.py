"""Build a disposable native onedir bundle and run the history privacy smoke."""

import os
import subprocess  # nosec B404
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def build_command(root: Path, output: Path) -> list[str]:
    """Use native paths and the same hooks and resources as the packaged smoke."""
    command = [sys.executable, "-m", "PyInstaller", "--noconfirm", "--onedir", "--windowed", "--name", "fpdb",
               "--distpath", str(output / "dist"), "--workpath", str(output / "build"),
               "--specpath", str(output), "--paths", str(root / "fpdb_3_legacy"), "--paths", str(root),
               "--additional-hooks-dir", str(root / "tools" / "pyinstaller_hooks"),
               "--copy-metadata", "pypoker-eval"]
    for module in ("numpy", "pokereval", "fpdb_3_legacy.equity_smoke", "fpdb_3_legacy.Aux_Hud",
                   "fpdb_3_legacy.Aux_Classic_Hud", "fpdb_3_legacy.Mucked", "fpdb_3_legacy.help_manifest"):
        command.extend(("--hidden-import", module))
    for source, target in (("fpdb_3_legacy", "fpdb_3_legacy"), ("gfx", "gfx"), ("icons", "icons"),
                           ("fonts", "fonts"), ("locale", "locale"), ("HUD_config.xml.example", ".")):
        command.extend(("--add-data", f"{root / source}{os.pathsep}{target}"))
    command.append(str(root / "fpdb_3_legacy" / "fpdb.pyw"))
    return command


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="fpdb-hh-build-") as directory:
        output = Path(directory)
        subprocess.run(build_command(ROOT, output), cwd=ROOT, check=True)  # noqa: S603  # nosec B603  # nosemgrep - fixed Python executable and build arguments
        bundle = output / "dist" / ("fpdb.app" if sys.platform == "darwin" else "fpdb")
        return subprocess.run(  # noqa: S603  # nosec B603  # nosemgrep - fixed Python executable and build arguments
            [sys.executable, "-m", "tools.hh_wave3_frozen_smoke", "--bundle", str(bundle)], cwd=ROOT, check=False
        ).returncode


if __name__ == "__main__":
    raise SystemExit(main())
