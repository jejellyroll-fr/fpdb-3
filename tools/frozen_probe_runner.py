"""Run a temporary probe module in a disposable PyInstaller bundle."""

import json
import os
import shutil
import subprocess  # nosec B404
import tempfile
from pathlib import Path


def bundle_paths(bundle: Path, probe_name: str) -> tuple[Path, Path]:
    """Locate the executable and Python resources in a PyInstaller bundle."""
    if bundle.suffix == ".app":
        return (
            bundle / "Contents" / "MacOS" / "fpdb",
            bundle / "Contents" / "Frameworks" / probe_name,
        )
    return bundle / ("fpdb.exe" if os.name == "nt" else "fpdb"), bundle / "_internal" / probe_name


def run_bundle(bundle: Path, *, probe_source: Path, expected_evidence: dict) -> int:
    bundle = bundle.resolve()
    executable, module = bundle_paths(bundle, probe_source.name)
    source_path = probe_source
    if not executable.is_file() or not module.parent.is_dir() or module.exists():
        raise SystemExit("Expected a fresh PyInstaller onedir bundle or macOS app")
    try:
        probe = module.open("xb")
    except FileExistsError:
        raise SystemExit("Expected a fresh PyInstaller onedir bundle or macOS app") from None
    try:
        with probe, source_path.open("rb") as source:
            shutil.copyfileobj(source, probe)
        with tempfile.TemporaryDirectory(prefix="fpdb-hh-smoke-") as directory:
            root = Path(directory)
            for name in ("data", "tmp", "home"):
                (root / name).mkdir()
            result = root / "result.json"
            env = dict(os.environ)
            for key in ("PYTHONPATH", "PYTHONHOME", "FPDB_HH_SMOKE_OWNER", "FPDB_HH_SMOKE_ARCHIVE",
                        "FPDB_HH_SMOKE_BOUNDARY"):
                env.pop(key, None)
            env.update(
                FPDB_DATA_DIR=str(root / "data"),
                FPDB_HH_SMOKE_ROOT=str(root),
                FPDB_HH_SMOKE_RESULT=str(result),
                HOME=str(root / "home"),
                USERPROFILE=str(root / "home"),
                APPDATA=str(root / "data"),
                LOCALAPPDATA=str(root / "data"),
                XDG_CONFIG_HOME=str(root / "data"),
                XDG_DATA_HOME=str(root / "data"),
                TMPDIR=str(root / "tmp"),
                TEMP=str(root / "tmp"),
                TMP=str(root / "tmp"),
                QT_QPA_PLATFORM="offscreen",
            )
            # The selected bundle is executed directly with fixed dispatcher arguments.
            try:
                process = subprocess.run(  # nosec B603  # nosemgrep
                    [str(executable), "--run-module", module.stem],
                    cwd=root,
                    env=env,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=480,
                    check=False,
                )
                with result.open("rb") as stream:
                    payload = stream.read(4097)
                if len(payload) > 4096:
                    raise ValueError
                evidence = json.loads(payload)
            except (OSError, ValueError, subprocess.TimeoutExpired):
                print("Frozen batch smoke failed before producing valid evidence")
                return 1
            # Only publish the fixed aggregate result. Unexpected worker fields
            # may contain paths or private diagnostics.
            if process.returncode != 0 or evidence != expected_evidence:
                print("Frozen batch smoke failed or returned unexpected evidence")
                return 1
            print(json.dumps(expected_evidence, sort_keys=True))
            return 0
    finally:
        module.unlink(missing_ok=True)
