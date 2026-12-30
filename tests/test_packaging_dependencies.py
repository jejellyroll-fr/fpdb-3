"""What the packaged application is given to run with.

briefcase does not read the project's dependencies: it installs the `requires`
list of its own section. The two drift apart silently, and the result only
shows up in the packaged application -- most of these imports sit inside the
function that needs them, so a missing one is a feature that quietly stops
working rather than an application that refuses to start.

This keeps the two lists reconciled, and makes every deliberate difference say
why it is one.
"""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]

# A runtime dependency briefcase is deliberately not given, and why.
NOT_PACKAGED = {
    # A meta-package pulling in every Objective-C framework binding. The macOS
    # section names the three fpdb actually imports instead, which is smaller.
    "pyobjc": "the macOS section names the individual pyobjc frameworks",
}


def requirement_name(spec: str) -> str:
    """ "beautifulsoup4==4.12.3" -> "beautifulsoup4"."""
    return re.split(r"[<>=!;\s]", spec.strip())[0].lower()


@pytest.fixture(scope="module")
def pyproject() -> dict:
    with (ROOT / "pyproject.toml").open("rb") as handle:
        return tomllib.load(handle)


@pytest.fixture(scope="module")
def briefcase_app(pyproject) -> dict:
    return pyproject["tool"]["briefcase"]["app"]["fpdb"]


@pytest.fixture(scope="module")
def pyoxidizer_requirements() -> set[str]:
    lines = (ROOT / "pyoxidizer-requirements.txt").read_text().splitlines()
    return {line.strip() for line in lines if line.strip() and not line.lstrip().startswith("#")}


def declared_to_briefcase(app: dict) -> set[str]:
    sections = (app, app.get("macOS", {}), app.get("windows", {}), app.get("linux", {}))
    return {requirement_name(spec) for section in sections for spec in section.get("requires", [])}


def test_every_runtime_dependency_reaches_the_package(pyproject, briefcase_app) -> None:
    wanted = {requirement_name(spec) for spec in pyproject["project"]["dependencies"]}

    missing = wanted - declared_to_briefcase(briefcase_app) - set(NOT_PACKAGED)

    assert missing == set(), (
        f"{sorted(missing)} would be absent from the packaged application. "
        f"Add them to [tool.briefcase.app.fpdb] requires, or to NOT_PACKAGED with the reason."
    )


def test_a_deliberate_omission_is_still_a_real_dependency(pyproject) -> None:
    # An entry left in NOT_PACKAGED after its dependency is gone hides the next
    # real omission behind a name nobody recognises.
    wanted = {requirement_name(spec) for spec in pyproject["project"]["dependencies"]}

    assert set(NOT_PACKAGED) <= wanted


def test_pyoxidizer_dependency_file_matches_project(pyproject, pyoxidizer_requirements) -> None:
    # pypoker-eval is installed separately, with the CMAKE_ARGS that keep the
    # runner's CPU features out of the release.
    wanted = {
        spec
        for spec in pyproject["project"]["dependencies"]
        if requirement_name(spec) != "pypoker-eval"
    }

    assert pyoxidizer_requirements == wanted


def test_pyoxidizer_poker_eval_pin_matches_project(pyproject) -> None:
    """The native build must use the wheel prepared from the project pin."""
    project_pins = [
        spec for spec in pyproject["project"]["dependencies"] if requirement_name(spec) == "pypoker-eval"
    ]
    manifest = (ROOT / "pyoxidizer.bzl").read_text()

    assert len(project_pins) == 1, "expected one pypoker-eval project dependency"
    assert "poker_eval_wheel_dir" in manifest
    assert '["--no-index", "--find-links", poker_eval_wheel_dir, "--no-deps", "pypoker-eval"]' in manifest
    workflow = (ROOT / ".github/workflows/ci.yml").read_text()
    assert "tools/install_ci_dependencies.py --download-wheel-dir" in workflow
    assert "pypoker-eval.git" not in manifest, "PyOxidizer must not clone poker-eval during packaging"


def test_poker_eval_version_and_artifact_smokes_match_the_project_pin(pyproject) -> None:
    project_pins = [spec for spec in pyproject["project"]["dependencies"] if requirement_name(spec) == "pypoker-eval"]
    assert len(project_pins) == 1, "expected one pypoker-eval project dependency"
    tag = project_pins[0].rsplit("@", 1)[1]

    lock = tomllib.loads((ROOT / "uv.lock").read_text())
    locked = [package for package in lock["package"] if package["name"] == "pypoker-eval"]
    assert len(locked) == 1
    expected_version = locked[0]["version"]
    assert f"?rev={tag}#" in locked[0]["source"]["git"]

    smoke = (ROOT / "fpdb_3_legacy/equity_smoke.py").read_text()
    assert f'PINNED_POKER_EVAL_VERSION = "{expected_version}"' in smoke

    workflow = (ROOT / ".github/workflows/ci.yml").read_text()
    assert "--copy-metadata pypoker-eval" in workflow, "PyInstaller must retain package version metadata"
    assert workflow.count("Smoke-test packaged poker evaluator") == 1, "PyOxidizer needs a packaged evaluator smoke"
    assert workflow.count("Smoke-test packaged PLO5 equity backend") == 1, "PyInstaller needs a packaged evaluator smoke"


@pytest.mark.parametrize("package", ["beautifulsoup4", "pymysql", "defusedxml"])
def test_a_dependency_imported_at_runtime_is_packaged(briefcase_app, package) -> None:
    # The three that were missing when this test was written.
    assert package in declared_to_briefcase(briefcase_app)


@pytest.mark.parametrize(
    "framework",
    ["pyobjc-framework-Cocoa", "pyobjc-framework-Quartz", "pyobjc-framework-ApplicationServices"],
)
def test_the_macos_frameworks_the_hud_needs_are_packaged(briefcase_app, framework) -> None:
    # Quartz is how the HUD finds a table, and ApplicationServices is how the
    # permission checks answer. Both are imported inside the function that uses
    # them and the ImportError is swallowed into "permission granted", so
    # leaving one out costs a working HUD without any error to go on.
    packaged = {requirement_name(spec) for spec in briefcase_app["macOS"]["requires"]}

    assert framework.lower() in packaged


def test_the_bundled_definitions_reach_every_packaging_path(pyproject) -> None:
    """The declarative libraries are data, and data is what packaging forgets.

    Every ``*.d`` directory under the package holds a shipped library -- the
    stat and filter definitions (#306), the dynamic panel rules (#298), the
    popup packs (#299), the cohorts (#307) and the research presets (#330).
    An install without one of them is quietly broken: an empty registry, panel
    rules that resolve to nothing, no presets. PyInstaller copies the package
    directory whole, but PyOxidizer allowlists extensions and setuptools
    installs modules only, so both have to name them.
    """
    libraries = sorted(
        path for path in Path("fpdb_3_legacy").glob("*.d") if any(path.iterdir())
    )
    assert libraries, "no bundled library directories found"

    manifest = Path("pyoxidizer.bzl").read_text()
    assert '/fpdb_3_legacy/**/*.json"' in manifest, "PyOxidizer ships no JSON from the package"

    package_data = pyproject["tool"]["setuptools"]["package-data"]["fpdb_3_legacy"]
    missing = [
        library.name
        for library in libraries
        if not any(pattern.startswith(f"{library.name}/") for pattern in package_data)
    ]
    assert missing == [], f"setuptools would install without {missing}"
