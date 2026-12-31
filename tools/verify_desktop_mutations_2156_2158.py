"""Run focused, in-memory mutations against the cumulative desktop candidate."""

import importlib
import inspect
import os
import re
import subprocess  # nosec B404 - fixed local test commands
import sys
import textwrap
from pathlib import Path

GUI = "fpdb_3_legacy.GuiVersionInfo"
VERSION = "fpdb_3_legacy.version_info"
DETECT = "fpdb_3_legacy.DetectInstalledSites"
PREFS = "fpdb_3_legacy.ModernSitePreferences"
SETUP = "fpdb_3_legacy.first_run_setup"
QT = "tests/qt/test_gui_version_info.py::"
ROOMS = "tests/test_detect_installed_sites.py::test_ipoker_listing_states_do_not_claim_imports"
MUTATIONS = [
    (
        "inline_probe",
        GUI,
        "GuiVersionInfo._start_probe",
        [("threading.Thread(", "threading.Thread(")],
        QT + "test_blocked_probe_does_not_block_paint_or_interaction",
    ),
    (
        "stale_probe",
        GUI,
        "GuiVersionInfo._start_probe",
        [("queue.SimpleQueue()", "_mutation_queue")],
        QT + "test_closed_probe_cannot_replace_reopened_report",
    ),
    (
        "git_failure_clean",
        VERSION,
        "git_checkout",
        [("None if status is None else bool(status)", "bool(status)")],
        "tests/test_version_info.py::test_git_status_distinguishes_empty_modified_and_failure",
    ),
    (
        "premature_copy",
        GUI,
        "GuiVersionInfo.__init__",
        [("self.copy_button.setEnabled(False)", "self.copy_button.setEnabled(True)")],
        QT + "test_blocked_probe_does_not_block_paint_or_interaction",
    ),
    (
        "font_alias",
        GUI,
        "GuiVersionInfo._build_html",
        [('"<div>"', "'<div style=\"font-family: -apple-system, BlinkMacSystemFont;\">'")],
        QT + "test_report_inherits_the_application_font_and_keeps_links",
    ),
    (
        "lost_link",
        GUI,
        "GuiVersionInfo._build_html",
        [("version_info.REPOSITORY_URL", '"https://example.invalid"')],
        QT + "test_report_inherits_the_application_font_and_keeps_links",
    ),
    (
        "denied_empty",
        DETECT,
        "iPokerDetector._player_folder_result",
        [('result["listing_status"] = "access_required"', 'result["listing_status"] = "empty"')],
        ROOMS,
    ),
    (
        "file_is_hand",
        DETECT,
        "iPokerDetector._player_folder_result",
        [
            (
                'result["has_files"] = bool(os.listdir(hhpath))',
                'result["has_files"] = bool(os.listdir(hhpath))\n        result["has_hands"] = result["has_files"]',
            )
        ],
        ROOMS,
    ),
    (
        "private_path",
        DETECT,
        "iPokerDetector._found",
        [("self._warn_access(skin)", 'self._warn_access(skin + " " + result["heroname"] + " " + result["hhpath"])')],
        ROOMS,
    ),
    (
        "wrong_skin",
        PREFS,
        "ModernSiteCard.detect_clicked",
        [
            (
                "self.show_detection_failure()\n        return",
                "self.apply_detection_results(all_ipoker_skins[0])\n        return",
            )
        ],
        "tests/qt/test_modern_site_preferences.py::test_detection_never_applies_another_ipoker_skin",
    ),
    (
        "lost_access_state",
        SETUP,
        "find_rooms",
        [('listing_denied=bool(result.get("listing_denied"))', "listing_denied=False")],
        "tests/qt/test_first_run_access_2158.py::test_detection_keeps_exact_skin_and_access_state",
    ),
    (
        "skip_validation",
        SETUP,
        "validate_rooms",
        [("with os.scandir(folder):\n                pass", "pass")],
        "tests/qt/test_first_run_access_2158.py::test_denial_retry_and_revocation_are_validated",
    ),
]


def patch(module_name, target, replacements, extra=False):
    module = importlib.import_module(module_name)
    owner = module
    parts = target.split(".")
    for part in parts[:-1]:
        owner = getattr(owner, part)
    source = textwrap.dedent(inspect.getsource(getattr(owner, parts[-1])))
    original = source
    for old, new in replacements:
        if old not in source:
            raise RuntimeError(f"Mutation anchor missing: {target}: {old}")
        source = source.replace(old, new)
    if extra:
        # Replace thread creation with a direct call on the GUI thread.
        start = source.index("        threading.Thread(")
        end = source.index("        self._poll.start()", start)
        source = (
            source[:start]
            + (
                "        _collect_in_background(self.version, self._config_file, self._database, "
                "self._results, self._cancelled)\n"
            )
            + source[end:]
        )
    if source == original:
        raise RuntimeError(f"Mutation did not change {target}")
    if module_name == GUI:
        # Recompiled methods have no implicit __class__ closure for super().
        source = source.replace("super().showEvent(event)", "QWidget.showEvent(self, event)")
        source = source.replace("super().__init__(parent)", "QWidget.__init__(self, parent)")
    namespace = {}
    import queue

    vars(module)["_mutation_queue"] = queue.SimpleQueue()
    # Execute a mutation of a local method in this test-only process.
    # nosemgrep
    exec(source, vars(module), namespace)  # nosec B102  # pylint: disable=exec-used
    setattr(owner, parts[-1], namespace[parts[-1]])
    if target == "GuiVersionInfo._start_probe" and not extra:
        # Model reuse of a shared result channel without cancelling the old worker.
        cancel = textwrap.dedent(inspect.getsource(owner._cancel_probe)).replace("self._cancelled.set()", "pass")
        # nosemgrep
        exec(cancel, vars(module), namespace)  # nosec B102  # pylint: disable=exec-used
        owner._cancel_probe = namespace["_cancel_probe"]


if os.environ.get("FPDB_DESKTOP_MUTATION"):
    name = os.environ["FPDB_DESKTOP_MUTATION"]
    _, module, target, replacements, _ = next(m for m in MUTATIONS if m[0] == name)
    patch(module, target, replacements, extra=name == "inline_probe")


def main():
    failed = False
    for name, module, _target, _replacements, test in MUTATIONS:
        if module == SETUP and not Path(test.split("::", 1)[0]).is_file():
            print(f"{name}: first-run proposal not present")
            continue
        env = dict(
            os.environ,
            FPDB_DESKTOP_MUTATION=name,
            QT_QPA_PLATFORM="offscreen",
            PYTHONPATH=os.getcwd(),
            PYTHONDONTWRITEBYTECODE="1",
        )
        # nosemgrep: python.lang.security.audit.dangerous-subprocess-use-audit.dangerous-subprocess-use-audit
        run = subprocess.run(  # noqa: S603  # nosec B603 - fixed pytest command
            [
                sys.executable,
                "-m",
                "pytest",
                "-p",
                "tools.verify_desktop_mutations_2156_2158",
                "-p",
                "no:cacheprovider",
                "-o",
                "addopts=",
                "-q",
                "--tb=short",
                test,
            ],
            env=env,
            text=True,
            capture_output=True,
            check=False,
        )
        output = run.stdout + run.stderr
        killed = run.returncode == 1 and bool(re.search(r"^E\s+(?:assert |AssertionError)", output, re.MULTILINE))
        print(f"{name}: {'killed' if killed else 'INVALID or survived'}", flush=True)
        if not killed:
            print(output[-2500:], flush=True)
            failed = True
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
