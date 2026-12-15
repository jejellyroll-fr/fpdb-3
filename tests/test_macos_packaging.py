"""Assembly and signing of the macOS PyOxidizer bundle.

codesign itself is not exercised here (it only exists on macOS runners); the
layout it demands is, because getting that wrong is what breaks the build.
"""

from __future__ import annotations

import plistlib
import re
from pathlib import Path

import pytest

from tools import adhoc_sign_macos, package_pyoxidizer_macos

MACH_O_HEADER = b"\xcf\xfa\xed\xfe" + b"\x00" * 60
REPO_ROOT = Path(__file__).resolve().parent.parent
CI_WORKFLOW = REPO_ROOT / ".github" / "workflows" / "ci.yml"


def _workflow_job(workflow: str, job: str, next_job: str | None = None) -> str:
    start = workflow.index(f"  {job}:\n")
    if next_job is None:
        return workflow[start:]
    return workflow[start : workflow.index(f"\n  {next_job}:\n", start)]


@pytest.fixture
def install_dir(tmp_path: Path) -> Path:
    """A minimal PyOxidizer install directory."""
    root = tmp_path / "install"
    (root / "lib" / "shiboken6").mkdir(parents=True)
    (root / "fpdb_3_legacy").mkdir()
    (root / "fpdb").write_bytes(MACH_O_HEADER)
    (root / "lib" / "shiboken6" / "libshiboken6.dylib").write_bytes(MACH_O_HEADER)
    (root / "fpdb_3_legacy" / "fpdb.pyw").write_text("# entry point\n")
    (root / "HUD_config.xml").write_text("<config/>\n")
    return root


def test_mach_o_detection_ignores_everything_else(tmp_path: Path) -> None:
    binary = tmp_path / "libfoo.dylib"
    binary.write_bytes(MACH_O_HEADER)
    script = tmp_path / "script.py"
    script.write_text("print('hi')\n")

    assert adhoc_sign_macos.is_mach_o(binary)
    assert not adhoc_sign_macos.is_mach_o(script)


#: Windows refuses ``symlink_to`` to an account without
#: SeCreateSymbolicLinkPrivilege, which Developer Mode grants and an ordinary
#: login does not.
_WIN_NO_SYMLINK_PRIVILEGE = 1314


def test_mach_o_search_covers_extensionless_framework_binaries(tmp_path: Path) -> None:
    """Qt framework binaries have no extension and are not executable."""
    framework = tmp_path / "QtCore.framework" / "Versions" / "A"
    framework.mkdir(parents=True)
    (framework / "QtCore").write_bytes(MACH_O_HEADER)
    (tmp_path / "notes.txt").write_text("data\n")
    try:
        # The symlink is part of the subject, not scaffolding: the search must
        # report the real binary and not the alias pointing at it. So it is
        # created rather than skipped over, and only an account that cannot
        # create one at all skips the test -- anyone on Windows with Developer
        # Mode keeps running it.
        (tmp_path / "alias.dylib").symlink_to(framework / "QtCore")
    except OSError as exc:
        if getattr(exc, "winerror", None) != _WIN_NO_SYMLINK_PRIVILEGE:
            raise
        pytest.skip("creating a symlink needs SeCreateSymbolicLinkPrivilege (Developer Mode)")

    found = adhoc_sign_macos.find_mach_o_files(tmp_path)

    assert found == [framework / "QtCore"]


def test_release_signing_gate_rejects_ad_hoc_identity(monkeypatch) -> None:
    monkeypatch.setenv(adhoc_sign_macos.REQUIRE_STABLE_SIGNING_ENV, "1")
    monkeypatch.delenv(adhoc_sign_macos.SIGNING_IDENTITY_ENV, raising=False)

    with pytest.raises(RuntimeError, match="Developer ID"):
        adhoc_sign_macos.resolve_signing_identity()


def test_developer_id_signing_enables_runtime_timestamp_and_entitlements(tmp_path: Path) -> None:
    entitlements = tmp_path / "entitlements.plist"
    entitlements.touch()

    command = adhoc_sign_macos._codesign_command(  # noqa: SLF001
        [tmp_path / "fpdb.app"],
        identity="Developer ID Application: FPDB (TEAMID1234)",
        deep=True,
        entitlements=entitlements,
    )

    assert "--options" in command
    assert "runtime" in command
    assert "--timestamp" in command
    assert command[command.index("--entitlements") + 1] == str(entitlements)


def test_ad_hoc_signing_does_not_claim_hardened_runtime(tmp_path: Path) -> None:
    command = adhoc_sign_macos._codesign_command(  # noqa: SLF001
        [tmp_path / "fpdb.app"],
        identity=adhoc_sign_macos.ADHOC_IDENTITY,
        deep=True,
        entitlements=package_pyoxidizer_macos.ENTITLEMENTS,
    )

    assert "runtime" not in command
    assert "--timestamp" not in command
    assert "--entitlements" not in command


def test_release_entitlements_allow_apple_events() -> None:
    with package_pyoxidizer_macos.ENTITLEMENTS.open("rb") as handle:
        entitlements = plistlib.load(handle)

    assert entitlements["com.apple.security.automation.apple-events"] is True


def test_bundle_keeps_only_the_launcher_in_macos(install_dir: Path, tmp_path: Path, monkeypatch) -> None:
    """codesign refuses to seal a bundle whose MacOS directory holds payload."""
    monkeypatch.setattr(package_pyoxidizer_macos, "sign", lambda paths, **kwargs: None)
    monkeypatch.setattr(package_pyoxidizer_macos, "sign_bundle", lambda app, **kwargs: None)
    monkeypatch.setattr(package_pyoxidizer_macos.subprocess, "run", lambda *args, **kwargs: None)
    icon = tmp_path / "tribal.icns"
    icon.write_bytes(b"icns")

    app = package_pyoxidizer_macos.build_app(install_dir, tmp_path / "fpdb.app", "fpdb", "3.0.0", icon)

    macos = app / "Contents" / "MacOS"
    resources = app / "Contents" / "Resources"
    assert [entry.name for entry in macos.iterdir()] == ["fpdb"]
    assert (resources / "lib" / "shiboken6" / "libshiboken6.dylib").is_file()
    assert (resources / "fpdb_3_legacy" / "fpdb.pyw").is_file()
    assert (resources / "HUD_config.xml").is_file()
    assert not (resources / "fpdb").exists()


def test_deferred_bundle_is_not_signed(install_dir: Path, tmp_path: Path, monkeypatch) -> None:
    calls: list[str] = []
    monkeypatch.setattr(package_pyoxidizer_macos, "sign_app", lambda *args, **kwargs: calls.append("sign"))
    monkeypatch.setattr(package_pyoxidizer_macos.subprocess, "run", lambda *args, **kwargs: None)

    package_pyoxidizer_macos.build_app(
        install_dir,
        tmp_path / "fpdb.app",
        "fpdb",
        "3.0.0",
        None,
        defer_signing=True,
    )

    assert calls == []


def test_sign_existing_seals_nested_code_before_bundle(tmp_path: Path, monkeypatch) -> None:
    app = tmp_path / "fpdb.app"
    resources = app / "Contents" / "Resources"
    resources.mkdir(parents=True)
    nested = resources / "libexample.dylib"
    nested.write_bytes(MACH_O_HEADER)
    calls: list[tuple[str, object]] = []

    monkeypatch.setattr(package_pyoxidizer_macos, "resolve_signing_identity", lambda identity: "identity")
    monkeypatch.setattr(package_pyoxidizer_macos, "sign", lambda paths, **kwargs: calls.append(("nested", paths)))
    monkeypatch.setattr(
        package_pyoxidizer_macos,
        "sign_bundle",
        lambda bundle, **kwargs: calls.append(("bundle", bundle)),
    )

    result = package_pyoxidizer_macos.sign_app(app)

    assert result == app
    assert calls == [("nested", [nested]), ("bundle", app)]


def test_release_pyoxidizer_rejects_a_non_developer_id_identity(tmp_path: Path, monkeypatch) -> None:
    app = tmp_path / "fpdb.app"
    (app / "Contents" / "Resources").mkdir(parents=True)
    monkeypatch.setenv(adhoc_sign_macos.REQUIRE_STABLE_SIGNING_ENV, "1")

    with pytest.raises(RuntimeError, match="Developer ID Application"):
        package_pyoxidizer_macos.sign_app(
            app,
            signing_identity="Apple Development: FPDB (TEAMID1234)",
        )


def test_ci_smokes_precede_final_pyoxidizer_signature() -> None:
    workflow = CI_WORKFLOW.read_text()
    start = workflow.index("- name: Assemble PyOxidizer macOS application")
    end = workflow.index("- name: Notarize and staple PyOxidizer macOS release", start)
    assemble = workflow[start:end]

    unsigned = assemble.index("--defer-signing")
    last_smoke = assemble.index("--run-module fpdb.infrastructure.platform.macos")
    final_sign = assemble.index("--sign-existing dist/fpdb.app")
    immutable_smoke = assemble.index("--run-module fpdb_3_legacy.winamax_ax_seats")
    final_verify = assemble.index("codesign --verify --deep --strict dist/fpdb.app")

    assert unsigned < last_smoke < final_sign < immutable_smoke < final_verify
    assert 'PYTHONDONTWRITEBYTECODE: "1"' in assemble
    assert "Contents/MacOS/fpdb" not in assemble[final_verify:]


def test_ci_distributes_macos_only_with_pyoxidizer() -> None:
    workflow = CI_WORKFLOW.read_text()
    pyinstaller = _workflow_job(workflow, "build", "build-pyoxidizer")
    pyoxidizer = _workflow_job(workflow, "build-pyoxidizer")

    assert "os: ubuntu-latest" in pyinstaller
    assert "os: windows-latest" in pyinstaller
    assert "fpdb-pyinstaller-linux-x64" in pyinstaller
    assert "fpdb-pyinstaller-windows-x64" in pyinstaller
    assert "macos-latest" not in pyinstaller
    assert "fpdb-pyinstaller-macos" not in workflow
    assert "fpdb.app" not in pyinstaller
    assert "if: runner.os != 'macOS'" in pyinstaller
    assert "if: env.FPDB_RELEASE_TAG != '' && runner.os != 'macOS'" in pyinstaller

    assert "os: macos-latest" in pyoxidizer
    assert "artifact: fpdb-pyoxidizer-macos-arm64" in pyoxidizer


def test_native_ci_installs_the_released_poker_eval_wheel() -> None:
    workflow = CI_WORKFLOW.read_text()
    test_job = _workflow_job(workflow, "test", "coverage-badge")
    start = test_job.index("- name: Install the native equity backend (Python 3.13)")
    native = test_job[start : test_job.index("\n      - name:", start + 1)]

    # The wheel the CI tests against is the version the project pins.
    pinned = re.search(r"poker-eval\.git@v(\d+\.\d+\.\d+)", (REPO_ROOT / "pyproject.toml").read_text())
    assert pinned is not None
    version = pinned.group(1)

    assert "runner.os != 'Windows'" in native
    assert f"releases/download/v{version}/" in native
    assert f"pypoker_eval-{version}-cp313-" in native
    assert "git clone --depth 1 https://github.com/jejellyroll-fr/poker-eval.git" not in native
    assert "manylinux_2_17_x86_64.manylinux2014_x86_64.whl" in native
    assert "macosx_11_0_arm64.whl" in native
    # Its own environment: the 3.11 suite keeps testing the pure-Python fallback.
    assert 'uv venv --python 3.13 "$venv"' in native


def test_ci_gives_each_operating_system_one_job() -> None:
    """The account runs 5 macOS jobs at once: a check of its own costs a slot.

    The interposer compile, the native backend and the coverage measurement
    each had jobs of their own, and the small ones waited hours for a runner.
    """
    workflow = CI_WORKFLOW.read_text()

    for gone in ("interposer", "native", "coverage"):
        assert f"\n  {gone}:\n" not in workflow, f"{gone} is a job of its own again"
    test_job = _workflow_job(workflow, "test", "coverage-badge")
    assert "- name: Compile the SwC interposer" in test_job
    assert "- name: Run native equity tests (Python 3.13)" in test_job
    assert "- name: Enforce coverage ratchet" in test_job


def test_release_and_rc_pyoxidizer_artifacts_require_stable_developer_id() -> None:
    workflow = CI_WORKFLOW.read_text()
    pyoxidizer = _workflow_job(workflow, "build-pyoxidizer")

    # A version tag cuts final releases and prereleases (including RCs) alike,
    # so it is the shared distribution gate.
    assert "tags: [ 'v*' ]" in workflow
    assert "FPDB_RELEASE_TAG: ${{ startsWith(github.ref, 'refs/tags/v') && github.ref_name || '' }}" in workflow
    # Both need the tag: the certificate is only imported for one, so a manual
    # branch build that selected the identity would fail to sign.
    on_tag = "startsWith(github.ref, 'refs/tags/v')"
    assert f"FPDB_MACOS_SIGNING_IDENTITY: ${{{{ {on_tag} && secrets.MACOS_SIGNING_IDENTITY || '-' }}}}" in pyoxidizer
    assert (
        f"FPDB_REQUIRE_STABLE_MACOS_SIGNING: ${{{{ {on_tag} && secrets.MACOS_SIGNING_IDENTITY != '' && '1' || '0' }}}}"
        in pyoxidizer
    )
    assert 'if [[ -n "$FPDB_RELEASE_TAG" && "$FPDB_REQUIRE_STABLE_MACOS_SIGNING" == "1" ]]; then' in pyoxidizer
    assert '"Developer ID Application: "*' in pyoxidizer
    assert 'grep -Fqx "Authority=$FPDB_MACOS_SIGNING_IDENTITY"' in pyoxidizer
    assert 'grep -Fqx "TeamIdentifier=$expected_team_id"' in pyoxidizer
    assert "grep -Fq 'anchor apple generic'" in pyoxidizer
    assert "grep -q 'designated => cdhash'" in pyoxidizer
    assert "spctl --assess --type execute --verbose=4 dist/fpdb.app" in pyoxidizer

    archive = pyoxidizer.index('tar -czf "${{ matrix.artifact }}.tar.gz" -C dist fpdb.app')
    extract = pyoxidizer.index('tar -xzf "${{ matrix.artifact }}.tar.gz" -C "$verify_dir"')
    verify = pyoxidizer.index('codesign --verify --deep --strict --verbose=2 "$verify_dir/fpdb.app"')
    upload = pyoxidizer.index("- name: Upload PyOxidizer artifact")
    assert archive < extract < verify < upload


def _signing_gate() -> str:
    workflow = CI_WORKFLOW.read_text()
    pyoxidizer = _workflow_job(workflow, "build-pyoxidizer")
    start = pyoxidizer.index("- name: Validate macOS release credentials")
    return pyoxidizer[start : pyoxidizer.index("- name: Import Developer ID certificate", start)]


def test_a_release_with_no_signing_identity_warns_and_ships_ad_hoc() -> None:
    """With nothing configured, the release still produces a macOS bundle.

    An ad-hoc identity changes with every build, so macOS treats each release
    as a different application: the Accessibility and Automation grants the
    HUD depends on stop applying after an update, and the bundle is subject to
    App Translocation. Every fpdb release to date has paid that cost, and
    turning it into a hard failure would withhold the only macOS artefact the
    project ships rather than improve it. So this branch warns loudly and
    carries on -- deliberately, not by omission.
    """
    gate = _signing_gate()

    assert "if: runner.os == 'macOS' && env.FPDB_RELEASE_TAG != ''" in gate
    assert "::warning::MACOS_SIGNING_IDENTITY is not configured" in gate
    missing_branch = gate[gate.index('if [[ -z "${FPDB_MACOS_SIGNING_IDENTITY}"') :]
    unconfigured = missing_branch[: missing_branch.index("\n          fi\n")]
    assert "exit 0" in unconfigured
    assert "exit 1" not in unconfigured


def test_a_half_configured_release_fails_instead_of_downgrading_to_ad_hoc() -> None:
    """Signing configured halfway is a mistake, and must not ship silently.

    Once an identity exists the maintainer means to publish a signed build, so
    a missing certificate or notary credential has to stop the release rather
    than quietly fall back to the ad-hoc path above.
    """
    gate = _signing_gate()

    for credential in (
        "MACOS_CERTIFICATE_P12_BASE64",
        "MACOS_CERTIFICATE_PASSWORD",
        "MACOS_NOTARY_API_KEY_P8_BASE64",
        "MACOS_NOTARY_KEY_ID",
        "MACOS_NOTARY_ISSUER_ID",
    ):
        assert credential in gate

    assert "::error::Missing required macOS release credential" in gate
    # A malformed identity is caught too: it must be a Developer ID Application
    # identity carrying a 10-character Team ID.
    assert '"Developer ID Application: "*' in gate
    assert "::error::MACOS_SIGNING_IDENTITY must be a Developer ID Application identity" in gate
    assert 'exit "$missing"' in gate


def test_release_verification_rejects_an_ad_hoc_signature() -> None:
    """The published bundle is asserted not to be ad-hoc, not merely signed."""
    workflow = CI_WORKFLOW.read_text()
    pyoxidizer = _workflow_job(workflow, "build-pyoxidizer")

    assert "grep -Fq 'Signature=adhoc'" in pyoxidizer
    assert "::error::Release bundle is ad-hoc signed" in pyoxidizer


def test_pyoxidizer_runtime_cannot_mutate_a_signed_bundle_with_bytecode() -> None:
    config = (Path(__file__).resolve().parent.parent / "pyoxidizer.bzl").read_text()

    assert '"sys.dont_write_bytecode = True"' in config


def test_bundle_declares_the_launcher_and_icon(install_dir: Path, tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(package_pyoxidizer_macos, "sign", lambda paths, **kwargs: None)
    monkeypatch.setattr(package_pyoxidizer_macos, "sign_bundle", lambda app, **kwargs: None)
    monkeypatch.setattr(package_pyoxidizer_macos.subprocess, "run", lambda *args, **kwargs: None)
    icon = tmp_path / "tribal.icns"
    icon.write_bytes(b"icns")

    app = package_pyoxidizer_macos.build_app(install_dir, tmp_path / "fpdb.app", "fpdb", "3.0.0", icon)

    with (app / "Contents" / "Info.plist").open("rb") as handle:
        info = plistlib.load(handle)
    assert info["CFBundleExecutable"] == "fpdb"
    assert info["CFBundleIconFile"] == "tribal.icns"
    assert info["CFBundleShortVersionString"] == "3.0.0"
    assert info["CFBundleIdentifier"] == package_pyoxidizer_macos.BUNDLE_IDENTIFIER
    assert "NSAppleEventsUsageDescription" in info
    assert "NSScreenCaptureUsageDescription" in info
    assert "NSAccessibilityUsageDescription" in info
    assert "poker client data files" in info["NSAppDataUsageDescription"]
    assert (app / "Contents" / "Resources" / "tribal.icns").is_file()


def test_bundle_rejects_an_install_without_the_launcher(tmp_path: Path) -> None:
    empty = tmp_path / "install"
    empty.mkdir()

    with pytest.raises(FileNotFoundError, match="no fpdb executable"):
        package_pyoxidizer_macos.build_app(empty, tmp_path / "fpdb.app", "fpdb", "3.0.0", None)


def test_version_falls_back_when_pyproject_is_unreadable(tmp_path: Path) -> None:
    assert package_pyoxidizer_macos.read_version(tmp_path / "absent.toml") == package_pyoxidizer_macos.DEFAULT_VERSION


def test_version_comes_from_pyproject() -> None:
    pyproject = Path(__file__).resolve().parent.parent / "pyproject.toml"

    assert package_pyoxidizer_macos.read_version(pyproject) != package_pyoxidizer_macos.DEFAULT_VERSION


def test_fast_hud_qt_contracts_do_not_hang_windows_ci() -> None:
    workflow = CI_WORKFLOW.read_text()
    test_job = _workflow_job(workflow, "test", "coverage-badge")

    start = test_job.index("- name: Run FastHUD Qt regression tests (offscreen)")
    step = test_job[start : test_job.index("\n      - name:", start + 1)]

    assert "if: runner.os != 'Windows'" in step
    assert "tests/test_HUD_main.py" in step


def test_fast_hud_platform_contract_command_is_powershell_safe() -> None:
    workflow = CI_WORKFLOW.read_text()
    test_job = _workflow_job(workflow, "test", "coverage-badge")
    start = test_job.index("- name: Run FastHUD platform contracts")
    step = test_job[start : test_job.index("\n      - name:", start + 1)]

    command = next(line.strip() for line in step.splitlines() if line.strip().startswith("python -m pytest -q"))
    assert "\\" not in command


def test_no_step_of_the_test_job_uses_a_shell_continuation() -> None:
    """The test job runs on windows-latest, where the shell is PowerShell.

    A trailing backslash is a line continuation in bash and nothing at all in
    PowerShell, which reads the next line's "--cov" as a unary operator and
    fails the step before pytest ever starts. The one-step version of this
    check existed already and did not cover the step that then broke, so it
    now covers every step in the job.

    Write the command on one line, or add `shell: bash` to the step.
    """
    workflow = CI_WORKFLOW.read_text()
    test_job = _workflow_job(workflow, "test", "coverage-badge")

    offenders = [
        line.strip()
        for line in test_job.splitlines()
        if line.rstrip().endswith("\\") and not line.strip().startswith("#")
    ]

    assert not offenders, (
        "these lines continue with a backslash, which PowerShell does not understand:\n"
        + "\n".join(offenders)
    )


def test_the_fast_hud_coverage_gate_is_wired_up() -> None:
    """The gate is what stops the Fast-Fold modules slipping below 100%."""
    workflow = CI_WORKFLOW.read_text()
    test_job = _workflow_job(workflow, "test", "coverage-badge")
    start = test_job.index("- name: Run tests (no GUI) and check FastHUD coverage has not dropped")
    step = test_job[start : test_job.index("\n      - name:", start + 1)]

    assert "--cov-fail-under=100" in step
    assert "--cov-branch" in step
    for module in (
        "fast_fold_engine",
        "winamax_ax_seats",
        "winamax_live_log_reader",
        "winamax_pool_games",
        "hud_window_registry",
        "hud_diagnostics",
        "OSXTables",
    ):
        assert f"--cov=fpdb_3_legacy.{module}" in step, f"{module} is no longer held at 100%"


def test_the_fast_hud_coverage_gate_holds_on_linux_too() -> None:
    """On Linux the gate reads the whole-application measurement, before Qt is appended."""
    workflow = CI_WORKFLOW.read_text()
    test_job = _workflow_job(workflow, "test", "coverage-badge")
    start = test_job.index("- name: Check FastHUD coverage has not dropped (Linux)")
    step = test_job[start : test_job.index("\n      - name:", start + 1)]

    assert "--fail-under=100" in step
    for module in (
        "fast_fold_engine",
        "winamax_ax_seats",
        "winamax_live_log_reader",
        "winamax_pool_games",
        "hud_window_registry",
        "hud_diagnostics",
        "OSXTables",
        "interlocks",
    ):
        assert f"fpdb_3_legacy/{module}.py" in step, f"{module} is no longer held at 100% on Linux"
    assert "tools/find_hud_windows.py" in step
    assert test_job.index("Check FastHUD coverage has not dropped (Linux)") < test_job.index("appending coverage")
