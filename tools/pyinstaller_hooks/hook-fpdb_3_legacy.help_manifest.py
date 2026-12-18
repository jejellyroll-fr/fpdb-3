"""Bundle the staged offline help guides into a PyInstaller build (#1128).

``tools/build_help_manifest.py`` stages the manifest and exactly the guides it
lists into ``build/help/`` before packaging; this hook adds that one directory
to the bundle as ``help/``, so ``fpdb_3_legacy.help_manifest`` finds
``help/manifest.json`` under ``sys._MEIPASS`` at runtime, independent of the
working directory.

The hook only fires when ``fpdb_3_legacy.help_manifest`` is analyzed, so the
build scripts list it among the hidden imports. When the staging tool has not
run there is no ``build/help/`` and ``datas`` is empty -- the build keeps the
online-only behaviour it had before rather than failing.
"""

from pathlib import Path

# The hook lives in tools/pyinstaller_hooks/, so the repository root is three
# levels up; the staging directory is the one tools/build_help_manifest.py
# writes by default.
_STAGING = Path(__file__).resolve().parent.parent.parent / "build" / "help"

datas = [(str(_STAGING), "help")] if _STAGING.is_dir() else []
