"""Unit tests for the legacy Configuration module.

Builds a real Config from the checked-in HUD_config.xml and exercises the many
accessor methods, plus the standalone default-builders (General, GUICashStats,
GUITourStats). This drives a large share of Configuration.py without a DB.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from fpdb_3_legacy import Configuration
from fpdb_3_legacy.Configuration import (
    Config,
    General,
    GUICashStats,
    GUITourStats,
)

CONFIG_FILE = "HUD_config.xml"


@pytest.fixture(scope="module")
def cfg() -> Config:
    return Config(file=CONFIG_FILE)


def test_config_constructs_with_collections(cfg: Config) -> None:
    assert len(cfg.supported_sites) > 0
    assert len(cfg.supported_games) > 0
    assert len(cfg.stat_sets) > 0
    assert len(cfg.aux_windows) > 0
    assert len(cfg.layout_sets) > 0
    assert len(cfg.supported_databases) >= 1


def test_no_arg_getters_return_values(cfg: Config) -> None:
    assert cfg.get_doc() is not None
    assert isinstance(cfg.get_db_parameters(), dict)
    assert isinstance(cfg.get_hud_ui_parameters(), dict)
    assert isinstance(cfg.get_import_parameters(), dict)
    assert isinstance(cfg.get_default_paths(), dict)
    assert isinstance(cfg.get_supported_sites(), list)
    assert isinstance(cfg.get_supported_sites(all=True), list)
    assert isinstance(cfg.get_aux_windows(), list)
    assert isinstance(cfg.get_stat_sets(), (list, dict))
    assert isinstance(cfg.get_layout_sets(), (list, dict))
    assert isinstance(cfg.get_supported_games(), list)
    assert isinstance(cfg.get_general_params(), dict)
    assert cfg.get_gui_cash_stat_params() is not None
    assert cfg.get_gui_tour_stat_params() is not None


def test_get_layout_set_locations(cfg: Config) -> None:
    # Default args reference a "mucked" set/max that may not exist; the method
    # raises KeyError in that case. A known layout set should resolve.
    name = next(iter(cfg.layout_sets))
    ls = cfg.layout_sets[name]
    a_max = next(iter(ls.layout))
    locations = cfg.get_layout_set_locations(set=name, max=a_max)
    assert locations is not None


def test_ipoker_6max_layout_matches_pmu_visual_ring(cfg: Config) -> None:
    layout = cfg.layout_sets["ipoker_default"].layout[6]

    assert layout.hh_seats == [None, 1, 3, 5, 6, 8, 10]
    assert layout.location[1] == (473, 128)
    assert layout.location[2] == (749, 195)
    assert layout.location[3] == (737, 472)
    assert layout.location[4] == (420, 500)
    assert layout.location[5] == (65, 469)
    assert layout.location[6] == (38, 197)


def test_each_site_parameters(cfg: Config) -> None:
    # get_site_parameters reads self.hhcs[site]; only sites with a hand-history
    # converter resolve. (Sites without an HHC raise KeyError - see below.)
    for site in cfg.supported_sites:
        assert cfg.get_site_node(site) is not None
        if site not in cfg.hhcs:
            continue
        params = cfg.get_site_parameters(site)
        assert isinstance(params, dict)
        cfg.get_site_id(site)


def test_get_site_parameters_without_hhc_returns_none_converter(cfg: Config, monkeypatch: pytest.MonkeyPatch) -> None:
    # A supported site with no hand-history converter entry must NOT raise
    # (that would abort auto-import / HUD for every site): get_site_parameters
    # returns converter=None for it instead. See PR #232.
    # A regional PokerStars site is no such site since #990: with no <hhc> and no
    # network it still goes through PokerStars' converter (tests/test_pokerstars_ro.py).
    siteless = [s for s in cfg.supported_sites if s not in cfg.hhcs and not s.startswith("PokerStars.")]
    if not siteless:
        pytest.skip("every supported site has an HHC in this config")
    # A skin with no <hhc> of its own borrows its network's (#888): one on no
    # known network is the site with no converter at all.
    site = siteless[0]
    monkeypatch.setattr(cfg.supported_sites[site], "network", "Unknown")
    params = cfg.get_site_parameters(site)
    assert params["converter"] is None
    assert params["summaryImporter"] is None


def test_each_aux_window_parameters(cfg: Config) -> None:
    for aux in cfg.get_aux_windows():
        assert cfg.get_aux_node(aux) is not None
        assert isinstance(cfg.get_aux_parameters(aux), dict)


def test_each_stat_set_node(cfg: Config) -> None:
    for ss in cfg.stat_sets:
        assert cfg.get_stat_set_node(ss) is not None


def test_each_layout_set(cfg: Config) -> None:
    for ls in cfg.layout_sets:
        assert cfg.get_layout_set_node(ls) is not None
        assert isinstance(cfg.get_layout_set_parameters(ls), dict)


def test_each_database_node(cfg: Config) -> None:
    for db_name in cfg.supported_databases:
        assert cfg.get_db_node(db_name) is not None


def test_each_supported_game_parameters(cfg: Config) -> None:
    for name in cfg.get_supported_games():
        for game_type in ("ring", "tour"):
            params = cfg.get_supported_games_parameters(name, game_type)
            # Returns a dict when the game supports the type, else None/empty.
            assert params is None or isinstance(params, dict)


def test_get_layout_for_sites(cfg: Config) -> None:
    for site in list(cfg.supported_sites)[:5]:
        for game_type in ("ring", "tour"):
            # get_layout may return None when no layout matches; should not raise.
            cfg.get_layout(site, game_type)


def test_get_backend_known_names(cfg: Config) -> None:
    assert cfg.get_backend("sqlite") is not None
    assert cfg.get_backend("postgresql") is not None
    assert cfg.get_backend("mysql") is not None


def test_general_defaults() -> None:
    general = General()
    general.get_defaults()
    assert "ui_language" in general
    assert "config_difficulty" in general


def test_gui_cash_stats_defaults() -> None:
    stats = GUICashStats()
    stats.get_defaults()
    assert len(stats) > 0
    # Each row is a list describing a stat column.
    assert all(isinstance(row, list) for row in stats)


def test_gui_tour_stats_defaults() -> None:
    stats = GUITourStats()
    stats.get_defaults()
    assert len(stats) > 0
    assert all(isinstance(row, list) for row in stats)


def test_get_site_parameters_unknown_site_raises_or_none(cfg: Config) -> None:
    # Unknown site is not in supported_sites; accessing it should not silently
    # succeed with a populated dict.
    with pytest.raises((KeyError, AttributeError, TypeError)):
        cfg.get_site_parameters("NoSuchSite_xyz")


def test_module_get_config_helper(tmp_path) -> None:
    # get_config returns a path string (and a flag) for an existing file.
    result = Configuration.get_config(CONFIG_FILE, fallback=True)
    assert result is not None


def test_frozen_resource_root_prefers_pyinstaller_bundle(tmp_path, monkeypatch) -> None:
    bundle_dir = tmp_path / "bundle"
    monkeypatch.setattr(Configuration.sys, "_MEIPASS", str(bundle_dir), raising=False)
    monkeypatch.setattr(Configuration.sys, "executable", str(tmp_path / "fpdb"))

    assert Configuration._frozen_resource_root() == str(bundle_dir)


def test_frozen_resource_root_falls_back_to_executable(tmp_path, monkeypatch) -> None:
    executable = tmp_path / "bin" / "fpdb"
    monkeypatch.delattr(Configuration.sys, "_MEIPASS", raising=False)
    monkeypatch.setattr(Configuration.sys, "executable", str(executable))

    assert Configuration._frozen_resource_root() == str(executable.parent)


def test_frozen_resource_root_macos_app_bundle_resources(tmp_path, monkeypatch) -> None:
    macos_dir = tmp_path / "Contents" / "MacOS"
    resources_dir = tmp_path / "Contents" / "Resources"
    macos_dir.mkdir(parents=True)
    resources_dir.mkdir(parents=True)
    executable = macos_dir / "fpdb"

    monkeypatch.delattr(Configuration.sys, "_MEIPASS", raising=False)
    monkeypatch.setattr(Configuration.sys, "executable", str(executable))

    assert Configuration._frozen_resource_root() == str(resources_dir)


def test_get_config_bootstraps_user_file_from_source_example(tmp_path, monkeypatch) -> None:
    config_dir = tmp_path / "config"
    source_dir = tmp_path / "source"
    config_dir.mkdir()
    source_dir.mkdir()
    example = source_dir / "isolated-config.xml.example"
    example.write_text("<config/>", encoding="utf-8")

    monkeypatch.setattr(Configuration, "CONFIG_PATH", str(config_dir))
    monkeypatch.setattr(Configuration, "SOURCE_ROOT_PATH", source_dir)
    monkeypatch.setattr(Configuration, "SOURCE_DIR", tmp_path / "missing-source")
    monkeypatch.setattr(Configuration, "FPDB_ROOT_PATH", str(tmp_path / "missing-root"))
    monkeypatch.setattr(Configuration, "PYFPDB_PATH", str(tmp_path / "missing-pyfpdb"))

    config_path, example_copy, example_path = Configuration.get_config("isolated-config.xml", fallback=True)

    # get_config normalises separators to "/" on every platform, so compare against
    # posix paths: str(Path) is backslash-separated on Windows, and interpolating it
    # into an f-string with a "/" would expect a mix the code never produces.
    assert config_path == (config_dir / "isolated-config.xml").as_posix()
    assert example_path == example.as_posix()
    assert example_copy is True
    assert (config_dir / "isolated-config.xml").read_text(encoding="utf-8") == "<config/>"


# --- Frozen/source path resolution (#1296) -------------------------------------
#
# Configuration computes its path constants at import time, so each simulated
# platform/frozen context below runs in a fresh subprocess: the probe patches
# platform.system / sys.frozen / sys._MEIPASS / APPDIR *before* importing
# Configuration, which exercises the real resolution chain end to end.

REPO_ROOT = Path(__file__).resolve().parents[2]

_RESOLUTION_PROBE = """
import json
import os
import platform
import sys

system = os.environ.get("FPDB_SIM_SYSTEM")
if system:
    platform.system = lambda: system
if os.environ.get("FPDB_SIM_FROZEN"):
    sys.frozen = True
meipass = os.environ.get("FPDB_SIM_MEIPASS")
if meipass:
    sys._MEIPASS = meipass
if os.environ.get("FPDB_SIM_NO_APPDIR"):
    os.environ.pop("APPDIR", None)

from fpdb_3_legacy import Configuration as C

print(json.dumps({
    "install_method": C.INSTALL_METHOD,
    "os_family": C.OS_FAMILY,
    "fpdb_root_path": C.FPDB_ROOT_PATH,
    "graphics_path": C.GRAPHICS_PATH,
    "pyfpdb_path": C.PYFPDB_PATH,
    "source_root_path": str(C.SOURCE_ROOT_PATH),
}))
"""


def _same_path(actual: str, expected: Path) -> bool:
    """Compare a resolved path with an expected one, ignoring separator style.

    Configuration normalizes separators to "/" on Windows (the Win7 branch
    applies .replace("\\\\", "/") to GRAPHICS_PATH), while str(Path) emits the
    platform separator — a plain string comparison is therefore
    platform-dependent and failed on the Windows runner (#1303). Path equality
    parses both separator styles on Windows and is exact on POSIX, so the
    assertion checks the resolved location, not the separator bytes.
    """
    return Path(actual) == expected


def _resolve_paths_in_subprocess(
    tmp_path: Path,
    *,
    system: str | None = None,
    frozen: bool = False,
    meipass: Path | None = None,
    appdir: Path | None = None,
    cwd: Path | None = None,
) -> dict[str, str]:
    """Import Configuration in a subprocess under a simulated platform context."""
    env = os.environ.copy()
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    env["HOME"] = str(home)
    env["PYTHONPATH"] = str(REPO_ROOT) + os.pathsep + env.get("PYTHONPATH", "")
    env.pop("APPDIR", None)
    if system:
        env["FPDB_SIM_SYSTEM"] = system
    if frozen:
        env["FPDB_SIM_FROZEN"] = "1"
        env["FPDB_SIM_NO_APPDIR"] = "1"
    if meipass:
        env["FPDB_SIM_MEIPASS"] = str(meipass)
    if appdir:
        env["APPDIR"] = str(appdir)
        env.pop("FPDB_SIM_NO_APPDIR", None)
    # Fixed argv: sys.executable is already an absolute interpreter path (no
    # shutil.which needed), "-c" runs the committed probe constant above, and
    # env is a copy of os.environ with test-controlled overrides — no shell,
    # so no value can inject a command. Documented false positive for the audit
    # rule that flags subprocess.run with a non-literal argv; the nosemgrep
    # comment must sit directly above the call line (#1303 Codacy leg).
    # nosemgrep: python.lang.security.audit.dangerous-subprocess-use-audit.dangerous-subprocess-use-audit
    proc = subprocess.run(  # nosec B603 - fixed argv, no shell
        [sys.executable, "-c", _RESOLUTION_PROBE],
        capture_output=True,
        text=True,
        cwd=cwd or tmp_path,
        env=env,
        timeout=120,
        check=False,  # the return code is asserted below with stderr context
    )
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout.strip().splitlines()[-1])


def test_linux_frozen_without_appdir_resolves_paths_inside_bundle(tmp_path: Path) -> None:
    """#1296: frozen Linux without APPDIR must resolve from the bundle, not the cwd.

    The PyInstaller onedir tarball sets sys._MEIPASS to its _internal directory,
    which holds the bundled gfx/; the process cwd can be anywhere.
    """
    bundle = tmp_path / "bundle"
    (bundle / "gfx" / "cards").mkdir(parents=True)
    cwd = tmp_path / "cwd"  # deliberately no gfx/ here
    cwd.mkdir()

    resolved = _resolve_paths_in_subprocess(tmp_path, system="Linux", frozen=True, meipass=bundle, cwd=cwd)

    assert resolved["install_method"] == "unknown"
    assert _same_path(resolved["fpdb_root_path"], bundle)
    assert _same_path(resolved["graphics_path"], bundle / "gfx")


def test_linux_frozen_ignores_cwd_gfx_when_bundle_has_artwork(tmp_path: Path) -> None:
    """#1296: a cwd containing gfx/ must not shadow the bundled artwork."""
    bundle = tmp_path / "bundle"
    (bundle / "gfx" / "cards").mkdir(parents=True)
    cwd = tmp_path / "cwd"
    (cwd / "gfx" / "cards").mkdir(parents=True)  # decoy artwork in the cwd

    resolved = _resolve_paths_in_subprocess(tmp_path, system="Linux", frozen=True, meipass=bundle, cwd=cwd)

    assert _same_path(resolved["graphics_path"], bundle / "gfx")
    assert not _same_path(resolved["graphics_path"], cwd / "gfx")


def test_source_resolution_unchanged_by_linux_frozen_fix(tmp_path: Path) -> None:
    """Blast-radius guard (#1296): source checkouts resolve exactly as before."""
    resolved = _resolve_paths_in_subprocess(tmp_path)

    assert resolved["install_method"] == "source"
    assert _same_path(resolved["fpdb_root_path"], Path(resolved["source_root_path"]))
    assert _same_path(resolved["graphics_path"], Path(resolved["source_root_path"]) / "gfx")


def test_linux_appimage_resolves_graphics_inside_pyinstaller_bundle(tmp_path: Path) -> None:
    """#1296: AppImage's APPDIR must not shadow PyInstaller's bundled gfx/."""
    appdir = tmp_path / "appdir"
    (appdir / "gfx" / "cards").mkdir(parents=True)
    bundle = tmp_path / "appdir" / "usr" / "bin" / "_internal"
    (bundle / "gfx" / "cards").mkdir(parents=True)

    resolved = _resolve_paths_in_subprocess(
        tmp_path, system="Linux", frozen=True, appdir=appdir, meipass=bundle
    )

    assert resolved["install_method"] == "appimage"
    assert _same_path(resolved["fpdb_root_path"], bundle)
    assert _same_path(resolved["graphics_path"], bundle / "gfx")


def test_windows_exe_branch_unchanged_by_linux_frozen_fix(tmp_path: Path) -> None:
    """Blast-radius guard (#1296): the Windows frozen branch still uses _frozen_resource_root."""
    bundle = tmp_path / "bundle"
    (bundle / "gfx" / "cards").mkdir(parents=True)

    resolved = _resolve_paths_in_subprocess(tmp_path, system="Windows", frozen=True, meipass=bundle)

    assert resolved["install_method"] == "exe"
    assert _same_path(resolved["graphics_path"], bundle / "gfx")


def test_macos_app_branch_unchanged_by_linux_frozen_fix(tmp_path: Path) -> None:
    """Blast-radius guard (#1296): the macOS frozen branch still uses _frozen_resource_root."""
    bundle = tmp_path / "bundle"
    (bundle / "gfx" / "cards").mkdir(parents=True)

    resolved = _resolve_paths_in_subprocess(tmp_path, system="Darwin", frozen=True, meipass=bundle)

    assert resolved["install_method"] == "app"
    assert _same_path(resolved["fpdb_root_path"], bundle)
    assert _same_path(resolved["graphics_path"], bundle / "gfx")
