from __future__ import annotations

"""Console entry point for the legacy FPDB launcher."""

import runpy
import sys
from contextlib import contextmanager
from os import chdir, environ
from pathlib import Path

from fpdb_3_legacy.startup_paths import DATA_DIR_ENV, absolutize_path_args, config_dir_override


@contextmanager
def pushd(path: Path):
    """Temporarily run the legacy launcher from its own directory."""
    previous = Path.cwd()
    chdir(path)
    try:
        yield
    finally:
        chdir(previous)


def _anchor_user_paths() -> None:
    """Resolve relative -c / --data-dir paths before the working directory changes."""
    sys.argv[1:] = absolutize_path_args(sys.argv[1:], str(Path.cwd()))
    data_dir = config_dir_override(environ)
    if data_dir:
        environ[DATA_DIR_ENV] = data_dir


def main() -> None:
    """Run the legacy full launcher from an installed console script.

    ``uv run fpdb_3_legacy`` executes this function from the repository root or
    an installed environment. The GUI expects its working directory to be
    ``fpdb_3_legacy`` because it spawns sibling scripts such as
    ``HUD_main.pyw``.
    """
    legacy_dir = Path(__file__).resolve().parent
    sys.path.insert(0, str(legacy_dir))
    _anchor_user_paths()
    with pushd(legacy_dir):
        runpy.run_path(str(legacy_dir / "fpdb.pyw"), run_name="__main__")


if __name__ == "__main__":
    main()
