"""Tools > Anonymize Hand Histories (#1630, #1631): the window over a double of the batch service.

Offscreen; the file dialogs are the static ``QFileDialog`` calls, patched, and
the worker is a double that stages real files in ``tmp_path``.
"""

# pylint: disable=protected-access,redefined-outer-name  # the window's own parts; pytest fixtures

from __future__ import annotations

import ast
import shutil
import threading
import time
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QFileDialog, QMainWindow, QMenu, QScrollArea

from fpdb_3_legacy import i18n_compile, menu_layout
from fpdb_3_legacy.hh_batch.contracts import (
    BatchError,
    BatchReport,
    FileResult,
    FileState,
    Finding,
    HandEntry,
    InputStatus,
    PackageResult,
    PreviewResult,
    Profile,
    Progress,
    Severity,
    SourceItem,
)
from fpdb_3_legacy.hh_batch_dialog import (
    STEP_EXPORT,
    STEP_REVIEW,
    STEP_SETTINGS,
    STEP_SOURCES,
    BatchServices,
    HandHistoryAnonymizerDialog,
    destination_problem,
    fresh_folder,
)

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows]

ROOT = Path(__file__).resolve().parents[2]
ORIGINAL = "PokerStars Hand #1: Ferdinand raises\nDealt to Ferdinand [As Kd]\n"
MASKED = "PokerStars Hand #900: Hero raises\nDealt to Hero [As Kd]\n"
CAPABILITIES = {
    "PokerStars": {"contributor": {"supported": True}, "developer_fixture": {"supported": True}},
    "Unibet": {"contributor": {"supported": False}, "developer_fixture": {"supported": True}},
}


class FakeJob:  # pylint: disable=too-many-instance-attributes
    """What :class:`client.BatchJob` promises, finishing after ``polls`` polls."""

    def __init__(self, result: Any = None, *, polls: int = 1, staging: Path | None = None) -> None:
        self.outcome = result
        self.polls = polls
        self.staging = staging
        self.polled = 0
        self.cancelled = False
        self.closed = False
        self.saved: list[Path] = []
        self.save_errors: list[Exception] = []
        self.save_release: threading.Event | None = None
        self.save_thread: threading.Thread | None = None

    def poll(self) -> list[Progress]:
        self.polled += 1
        return [Progress("transform", min(self.polled, self.polls), self.polls, 1)]

    def done(self) -> bool:
        return self.cancelled or self.polled >= self.polls

    def result(self) -> Any:
        if isinstance(self.outcome, Exception):
            raise self.outcome
        return self.outcome

    def cancel(self) -> None:
        self.cancelled = True

    def close(self) -> None:
        self.closed = True
        if self.staging is not None:
            shutil.rmtree(self.staging, ignore_errors=True)

    def save(self, destination: Path) -> BatchReport:
        self.save_thread = threading.current_thread()
        if self.save_release is not None:
            assert self.save_release.wait(10)
        if self.save_errors:
            raise self.save_errors.pop(0)
        destination.mkdir()
        (destination / "hands-001.txt").write_text(MASKED, encoding="utf-8")
        self.saved.append(destination)
        return self.outcome.report


class FakeServices(BatchServices):  # pylint: disable=too-many-instance-attributes
    """The batch anonymizer, replaced: one item per selected file."""

    def __init__(self, staging_root: Path) -> None:
        self.staging_root = staging_root
        self.room = "PokerStars"
        self.blockers: tuple[Finding, ...] = ()
        self.polls = 1
        self.preview_error: Exception | None = None
        self.scan_delay = 0.0
        self.jobs: list[FakeJob] = []
        self.packages: list[tuple[Any, Path]] = []
        self.package_findings: tuple[Finding, ...] = ()
        self.descriptors: list[Any] = []

    def package_choices(self):
        return {"S01", "M02"}, {"room": ("PokerStars",), "format": ("tournament", "cash")}

    def collect_inputs(self, paths):
        time.sleep(self.scan_delay)
        items = []
        for ordinal, path in enumerate(paths, start=1):
            if path.suffix == ".bin":
                items.append(SourceItem(ordinal, path, InputStatus.UNSUPPORTED, "inventory.unknown_format"))
            else:
                items.append(SourceItem(ordinal, path, InputStatus.SUPPORTED, room=self.room))
        return items

    def room_capabilities(self):
        return CAPABILITIES

    def start_preview(self, paths, options) -> FakeJob:
        staging = self.staging_root / f"staging-{len(self.jobs)}"
        (staging / "out").mkdir(parents=True)
        (staging / "out" / "hands-001.txt").write_text(MASKED, encoding="utf-8")
        files = (
            FileResult(1, FileState.VALIDATED, "hands-001.txt", 3, room=self.room, kind="transcript", games=("razz",)),
        )
        report = BatchReport(options.profile, files, self.blockers, masked={"player_name": 4}, retained=("cards",))
        preview = PreviewResult(
            report,
            items=tuple(self.collect_inputs(paths)),
            staging_dir=staging,
            options=options,
            hero="Ferdinand",
            hands=tuple(HandEntry(1, hand, "razz") for hand in (1, 2, 3)),
        )
        job = FakeJob(self.preview_error or preview, polls=self.polls, staging=staging)
        self.jobs.append(job)
        return job

    def start_package(self, preview, selections, destination_zip, *, descriptors=None) -> FakeJob:
        self.packages.append((selections, destination_zip))
        self.descriptors.append(descriptors)
        result = PackageResult(
            destination_zip,
            ("hands/hands-001.txt", "manifest.json"),
            self.package_findings,
            offer_text="Case S01: razz",
        )
        job = FakeJob(result, polls=self.polls)
        self.jobs.append(job)
        return job

    def privacy_report(self, report, selections=()):
        return "# Privacy report"


@pytest.fixture
def services(tmp_path) -> FakeServices:
    return FakeServices(tmp_path / "private")


def _open(qtbot, services) -> HandHistoryAnonymizerDialog:
    window = HandHistoryAnonymizerDialog(services=services)
    window.timer.setInterval(5)
    qtbot.addWidget(window)
    window.show()
    return window


@pytest.fixture
def dialog(qtbot, services) -> HandHistoryAnonymizerDialog:
    return _open(qtbot, services)


@pytest.fixture
def source(tmp_path) -> Path:
    folder = tmp_path / "histories"
    folder.mkdir()
    path = folder / "session.txt"
    path.write_text(ORIGINAL, encoding="utf-8")
    return path


def _idle(qtbot, dialog) -> None:
    qtbot.waitUntil(lambda: dialog._scan is None and not dialog.busy, timeout=10_000)


def _add(qtbot, dialog, *paths: Path) -> None:
    dialog.add_sources(paths)
    _idle(qtbot, dialog)


def _ready_to_preview(qtbot, dialog, source: Path, tmp_path: Path) -> Path:
    _add(qtbot, dialog, source)
    destination = tmp_path / "copies"
    dialog.tabs.setCurrentIndex(STEP_SETTINGS)
    dialog.destination_edit.setText(str(destination))
    return destination


def _previewed(qtbot, dialog, source: Path, tmp_path: Path) -> Path:
    destination = _ready_to_preview(qtbot, dialog, source, tmp_path)
    dialog.preview_button.click()
    _idle(qtbot, dialog)
    return destination


def _approved(qtbot, dialog, source: Path, tmp_path: Path) -> Path:
    destination = _previewed(qtbot, dialog, source, tmp_path)
    dialog.approve_check.click()
    dialog.tabs.setCurrentIndex(STEP_EXPORT)
    return destination


def _findings(dialog) -> str:
    return "\n".join(dialog.findings_list.item(row).text() for row in range(dialog.findings_list.count()))


def _choose(dialog, profile: Profile) -> None:
    dialog.profile_combo.setCurrentIndex(dialog.profile_combo.findData(profile.value))


# -------------------------------------------------------------------- sources


def test_the_window_opens_with_only_the_first_step(dialog) -> None:
    assert dialog.tabs.currentIndex() == STEP_SOURCES
    assert [dialog.tabs.isTabEnabled(step) for step in range(4)] == [True, False, False, False]
    assert not dialog.next_button.isEnabled()


def test_the_driven_widgets_have_stable_object_names(dialog) -> None:
    for name in (
        "add_files_button",
        "add_folder_button",
        "remove_button",
        "destination_button",
        "preview_button",
        "cancel_button",
        "save_button",
        "profile_combo",
        "hero_edit",
        "progress_bar",
        "reveal_check",
    ):
        assert dialog.findChild(object, name) is getattr(dialog, name), name


def test_files_and_folders_come_from_the_file_dialogs(qtbot, dialog, source, monkeypatch) -> None:
    monkeypatch.setattr(QFileDialog, "getOpenFileNames", lambda *a, **k: ([str(source)], ""))
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *a, **k: str(source.parent))

    dialog.add_files_button.click()
    dialog.add_folder_button.click()
    _idle(qtbot, dialog)
    dialog.add_sources([source])  # a second time changes nothing

    assert dialog.sources == [source, source.parent]
    assert dialog.source_list.count() == 2

    dialog.source_list.item(1).setSelected(True)
    dialog.remove_button.click()
    _idle(qtbot, dialog)
    assert dialog.sources == [source]

    dialog.clear_button.click()
    assert dialog.sources == []
    assert dialog.inventory_table.rowCount() == 0


def test_the_inventory_shows_room_status_and_why_an_input_is_skipped(qtbot, dialog, source, tmp_path) -> None:
    unknown = tmp_path / "notes.bin"
    unknown.write_bytes(b"\0")

    _add(qtbot, dialog, source, unknown)

    cells = [[dialog.inventory_table.item(row, column).text() for column in range(5)] for row in range(2)]
    assert cells[0] == ["1", "session.txt", "PokerStars", "Supported: contributor", ""]
    assert cells[1][3] == "Not supported"
    assert "inventory.unknown_format" in cells[1][4]
    assert "Supported: 1. Skipped: 1" in dialog.inventory_label.text()
    assert dialog.profile is Profile.CONTRIBUTOR

    dialog.inventory_table.setCurrentCell(1, 0)
    assert str(unknown) in dialog.inventory_detail.text()
    assert "What to do:" in dialog.inventory_detail.text()


def test_the_profile_is_never_downgraded_on_its_own(qtbot, dialog, source, services, tmp_path) -> None:
    services.room = "Unibet"

    _ready_to_preview(qtbot, dialog, source, tmp_path)

    assert dialog.profile is None
    assert not dialog.profile_combo.model().item(0).isEnabled()
    assert not dialog.preview_button.isEnabled()
    assert dialog.settings_problem_label.text() == "Choose a profile."
    assert dialog.inventory_table.item(0, 3).text() == "Supported: developer fixture only"

    _choose(dialog, Profile.DEVELOPER_FIXTURE)

    assert dialog.preview_button.isEnabled()
    assert dialog.options().profile is Profile.DEVELOPER_FIXTURE
    assert dialog.options().room == "Unibet"
    assert "are kept" in dialog.metadata_label.text()


def test_a_scan_does_not_block_the_window(qtbot, dialog, source, services) -> None:
    services.scan_delay = 0.4
    ticks: list[int] = []
    clock = QTimer()
    clock.timeout.connect(lambda: ticks.append(1))
    clock.start(10)

    started = time.monotonic()
    dialog.add_sources([source])

    assert time.monotonic() - started < 0.3
    _idle(qtbot, dialog)
    clock.stop()
    assert len(ticks) > 5
    assert dialog.inventory_table.rowCount() == 1


# ------------------------------------------------------------------- settings


def test_a_destination_must_be_a_new_folder_outside_the_sources(tmp_path) -> None:
    sources = [tmp_path / "histories"]
    sources[0].mkdir()
    (tmp_path / "used").mkdir()

    assert destination_problem("", sources)
    assert destination_problem("relative/folder", sources)
    assert destination_problem(str(sources[0] / "out"), sources)
    assert destination_problem(str(tmp_path / "used"), sources), "an existing folder, even empty"
    assert destination_problem(str(tmp_path / "missing" / "out"), sources)
    assert destination_problem(str(tmp_path / "new"), sources) == ""
    assert fresh_folder(tmp_path, "used") == tmp_path / "used-2"


def test_choosing_a_destination_proposes_a_new_sub_folder(dialog, tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *a, **k: str(tmp_path))

    dialog.choose_destination()

    assert dialog.destination_edit.text() == str(tmp_path / "anonymized-hands")


def test_the_private_mapping_is_optional_and_kept_out_of_the_destination(qtbot, dialog, source, tmp_path) -> None:
    destination = _ready_to_preview(qtbot, dialog, source, tmp_path)
    assert dialog.options().mapping_path is None

    dialog.mapping_check.click()
    assert not dialog.preview_button.isEnabled()
    dialog.mapping_edit.setText(str(destination / "map.json"))
    assert not dialog.preview_button.isEnabled()
    dialog.mapping_edit.setText(str(tmp_path / "map.json"))

    assert dialog.preview_button.isEnabled()
    assert dialog.options().mapping_path == tmp_path / "map.json"


def test_the_hero_override_reaches_the_options_and_enter_presses_nothing(qtbot, dialog, source, tmp_path) -> None:
    _ready_to_preview(qtbot, dialog, source, tmp_path)

    qtbot.keyClicks(dialog.hero_edit, "Ferdinand")
    qtbot.keyClick(dialog.hero_edit, Qt.Key.Key_Return)

    assert dialog.options().hero == "Ferdinand"
    assert dialog.isVisible()
    assert not dialog.busy


# --------------------------------------------------------------------- review


def test_the_preview_shows_the_masked_copy_and_no_original(qtbot, dialog, source, tmp_path) -> None:
    _previewed(qtbot, dialog, source, tmp_path)

    assert dialog.tabs.currentIndex() == STEP_REVIEW
    assert dialog.masked_view.toPlainText() == MASKED
    assert dialog.original_view.toPlainText() == ""
    assert not dialog.original_pane.isVisible()
    assert dialog.hero_result_label.text() == "Your Hero appears as “Hero” in the copies."
    assert dialog.review_file_combo.currentText() == "File 1 — Validated, hands: 3 · PokerStars · Razz"
    assert "player_name: 4" in dialog.categories_label.text()
    assert "cards" in dialog.categories_label.text()
    assert "Residual risk" in dialog.risks_label.text()
    assert _findings(dialog) == "No findings."


def test_the_original_is_shown_on_request_and_dropped_when_leaving(qtbot, dialog, source, tmp_path) -> None:
    _previewed(qtbot, dialog, source, tmp_path)

    dialog.reveal_check.click()
    assert dialog.original_view.toPlainText() == ORIGINAL
    assert dialog.original_pane.isVisible()
    assert "Ferdinand" in dialog.hero_result_label.text()

    for width in (980, 640, 980):  # side by side, stacked, side by side again
        dialog.resize(width, 700)
        qtbot.wait(20)
        before, after = dialog.compare_splitter.sizes()
        assert min(before, after) >= max(before, after) // 2, f"a sliver at {width}"

    dialog.tabs.setCurrentIndex(STEP_SETTINGS)

    assert not dialog.reveal_check.isChecked()
    assert dialog.original_view.toPlainText() == ""
    assert "Ferdinand" not in dialog.hero_result_label.text()

    dialog.tabs.setCurrentIndex(STEP_REVIEW)
    dialog.reveal_check.click()
    dialog.hide()
    assert dialog.original_view.toPlainText() == ""


def test_nothing_is_exported_before_the_review_is_approved(qtbot, dialog, source, tmp_path) -> None:
    destination = _previewed(qtbot, dialog, source, tmp_path)

    assert not dialog.tabs.isTabEnabled(STEP_EXPORT)
    assert not dialog.save_button.isEnabled()
    dialog.save_copies()
    assert not destination.exists()

    dialog.approve_check.click()

    assert dialog.tabs.isTabEnabled(STEP_EXPORT)
    assert dialog.next_button.isEnabled()


def test_a_blocker_keeps_export_disabled_and_says_what_to_do(qtbot, dialog, source, services, tmp_path) -> None:
    services.blockers = (Finding("identity.alias_conflict", Severity.BLOCKER, 1, 2, {"players": 2}),)

    _previewed(qtbot, dialog, source, tmp_path)

    assert not dialog.approve_check.isEnabled()
    assert not dialog.tabs.isTabEnabled(STEP_EXPORT)
    assert "cannot be exported" in dialog.review_summary.text()
    text = _findings(dialog)
    assert "Blocking — File 1, hand 2" in text
    assert "identity.alias_conflict, players: 2" in text
    assert "What to do:" in text
    assert str(source) not in text


def test_an_unknown_code_gets_a_generic_message(qtbot, dialog, source, services, tmp_path) -> None:
    services.blockers = (Finding("surprise.new_reason", Severity.BLOCKER),)

    _previewed(qtbot, dialog, source, tmp_path)

    assert "The batch reported a problem. [surprise.new_reason]" in _findings(dialog)


@pytest.mark.parametrize("change", ["source", "profile", "hero", "mapping"])
def test_a_changed_input_throws_the_preview_away(qtbot, dialog, source, services, tmp_path, change) -> None:
    _approved(qtbot, dialog, source, tmp_path)
    job = services.jobs[0]
    assert job.staging.exists()

    if change == "source":
        other = source.with_name("other.txt")
        other.write_text(ORIGINAL, encoding="utf-8")
        _add(qtbot, dialog, other)
    elif change == "profile":
        _choose(dialog, Profile.DEVELOPER_FIXTURE)
    elif change == "hero":
        dialog.hero_edit.setText("x")
    else:
        dialog.mapping_check.click()

    assert dialog.preview is None
    assert job.closed
    assert not job.staging.exists()
    assert not dialog.approve_check.isChecked()
    assert not dialog.save_button.isEnabled()
    assert not dialog.tabs.isTabEnabled(STEP_REVIEW)
    assert not dialog.tabs.isTabEnabled(STEP_EXPORT)
    assert dialog.masked_view.toPlainText() == ""
    assert dialog.hand_tree.topLevelItemCount() == 0


def test_a_changed_destination_withdraws_the_approval(qtbot, dialog, source, tmp_path) -> None:
    _approved(qtbot, dialog, source, tmp_path)

    dialog.destination_edit.setText(str(tmp_path / "elsewhere"))

    assert dialog.preview is not None
    assert not dialog.approve_check.isChecked()
    assert not dialog.save_button.isEnabled()
    assert not dialog.tabs.isTabEnabled(STEP_EXPORT)


# ------------------------------------------------------- processing and close


def test_a_preview_cannot_be_started_twice(qtbot, dialog, source, services, tmp_path) -> None:
    services.polls = 10_000
    _ready_to_preview(qtbot, dialog, source, tmp_path)

    dialog.preview_button.click()
    dialog.preview_button.click()
    dialog.start_preview()

    assert len(services.jobs) == 1
    assert not dialog.preview_button.isEnabled()
    assert not dialog.hero_edit.isEnabled()
    assert not dialog.add_files_button.isEnabled()
    dialog.close()


def test_a_long_preview_shows_progress_and_leaves_the_window_responsive(
    qtbot, dialog, source, services, tmp_path
) -> None:
    services.polls = 40
    _ready_to_preview(qtbot, dialog, source, tmp_path)
    seen: list[str] = []
    clock = QTimer()
    clock.timeout.connect(lambda: seen.append(dialog.status_label.text()))
    clock.start(5)

    dialog.preview_button.click()
    qtbot.waitUntil(lambda: dialog.progress_bar.maximum() == 40, timeout=5_000)
    assert dialog.progress_bar.isVisible()
    assert dialog.cancel_button.isVisible()
    _idle(qtbot, dialog)
    clock.stop()

    assert any(text.startswith("Masking, file 1:") for text in seen)
    assert not dialog.progress_bar.isVisible()
    assert not dialog.cancel_button.isVisible()


def test_cancel_removes_the_staged_copies_and_offers_a_retry(qtbot, dialog, source, services, tmp_path) -> None:
    services.polls = 10_000
    _ready_to_preview(qtbot, dialog, source, tmp_path)
    dialog.preview_button.click()

    dialog.cancel_button.click()
    _idle(qtbot, dialog)

    job = services.jobs[0]
    assert job.cancelled
    assert job.closed
    assert not job.staging.exists()
    assert dialog.preview is None
    assert dialog.status_label.text() == "Cancelled. Nothing was exported."
    assert dialog.retry_button.isVisible()

    services.polls = 1
    dialog.retry_button.click()
    _idle(qtbot, dialog)
    assert dialog.preview is not None


@pytest.mark.parametrize("way", ["close", "escape", "quit"])
def test_leaving_during_processing_cancels_and_cleans_up(qtbot, dialog, source, services, tmp_path, way) -> None:
    services.polls = 10_000
    _ready_to_preview(qtbot, dialog, source, tmp_path)
    dialog.preview_button.click()

    if way == "close":
        dialog.close()
    elif way == "escape":
        qtbot.keyClick(dialog, Qt.Key.Key_Escape)
    else:
        dialog.shutdown()

    job = services.jobs[0]
    assert job.cancelled
    assert job.closed
    assert not job.staging.exists()
    assert not dialog.busy
    assert not dialog.timer.isActive()


def test_closing_after_a_preview_removes_the_staged_copies(qtbot, dialog, source, services, tmp_path) -> None:
    _previewed(qtbot, dialog, source, tmp_path)

    dialog.close()

    assert services.jobs[0].closed
    assert not services.jobs[0].staging.exists()


@pytest.mark.parametrize(
    ("error", "code"),
    [(BatchError("worker.crashed"), "worker.crashed"), (RuntimeError("/secret/Ferdinand.txt"), "worker.failed")],
)
def test_a_failed_preview_shows_a_code_and_no_detail(qtbot, dialog, source, services, tmp_path, error, code) -> None:
    services.preview_error = error

    _previewed(qtbot, dialog, source, tmp_path)

    assert code in dialog.status_label.text()
    assert "Ferdinand" not in dialog.status_label.text()
    assert dialog.preview is None
    assert services.jobs[0].closed
    assert dialog.retry_button.isVisible()


# ----------------------------------------------------------------------- save


def test_save_runs_off_the_gui_thread_and_reports(qtbot, dialog, source, services, tmp_path) -> None:
    destination = _approved(qtbot, dialog, source, tmp_path)

    dialog.save_button.click()
    dialog.save_button.click()
    _idle(qtbot, dialog)

    job = services.jobs[0]
    assert job.saved == [destination]
    assert job.save_thread is not threading.main_thread()
    assert (destination / "hands-001.txt").read_text(encoding="utf-8") == MASKED
    assert str(destination) in dialog.save_result_label.text()
    assert "Saved files: 1" in dialog.save_result_label.text()
    assert dialog.report_view.toPlainText() == "# Privacy report"
    assert not dialog.save_button.isEnabled()
    assert not dialog.package_button.isEnabled(), "nothing is selected for a package yet"


def test_a_disk_failure_is_reported_and_can_be_retried(qtbot, dialog, source, services, tmp_path) -> None:
    destination = _approved(qtbot, dialog, source, tmp_path)
    services.jobs[0].save_errors = [OSError("No space left on /private/place")]

    dialog.save_button.click()
    _idle(qtbot, dialog)

    assert "save.failed" in dialog.status_label.text()
    assert "/private/place" not in dialog.status_label.text()
    assert not destination.exists()
    assert not dialog.report_view.isVisible()

    dialog.retry_button.click()
    _idle(qtbot, dialog)
    assert destination.is_dir()


def test_closing_during_a_save_waits_for_it(qtbot, dialog, source, services, tmp_path) -> None:
    destination = _approved(qtbot, dialog, source, tmp_path)
    job = services.jobs[0]
    job.save_release = threading.Event()

    dialog.save_button.click()
    dialog.close()

    assert dialog.isVisible()
    assert not job.closed
    job.save_release.set()
    qtbot.waitUntil(lambda: not dialog.isVisible(), timeout=10_000)
    assert destination.is_dir()
    assert job.closed


# -------------------------------------------------------------------- package


def test_a_package_takes_whole_files_or_chosen_hands(qtbot, dialog, source, services, tmp_path, monkeypatch) -> None:
    _approved(qtbot, dialog, source, tmp_path)
    archive = tmp_path / "contribution.zip"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a, **k: (str(archive), ""))
    assert not dialog.package_button.isEnabled()
    node = dialog.hand_tree.topLevelItem(0)

    node.setCheckState(0, Qt.CheckState.Checked)
    assert [(s.file_ordinal, s.hand_ordinals) for s in dialog.selections()] == [(1, None)]

    node.setExpanded(True)
    assert node.child(0).text(0) == "Hand 1 — Razz"
    node.child(1).setCheckState(0, Qt.CheckState.Unchecked)
    assert [dialog.code_combo.itemData(row) for row in range(dialog.code_combo.count())] == ["", "M02", "S01"]
    dialog.code_combo.setCurrentIndex(dialog.code_combo.findData("S01"))

    dialog.package_button.click()
    _idle(qtbot, dialog)

    selections, destination = services.packages[0]
    assert destination == archive
    assert [(s.file_ordinal, s.hand_ordinals, s.code) for s in selections] == [(1, (1, 3), "S01")]
    assert "hands/hands-001.txt, manifest.json" in dialog.package_result_label.text()
    assert dialog.offer_view.toPlainText() == "Case S01: razz"
    assert dialog.offer_view.isVisible()
    assert services.descriptors == [None], "no offer text unless the user asks for one"
    assert not services.jobs[0].closed, "the staged copies stay until the window closes"


def test_the_offer_text_is_opt_in_and_chosen_from_closed_lists(
    qtbot, dialog, source, services, tmp_path, monkeypatch
) -> None:
    _approved(qtbot, dialog, source, tmp_path)
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a, **k: (str(tmp_path / "offer"), ""))
    dialog.hand_tree.topLevelItem(0).setCheckState(0, Qt.CheckState.Checked)
    assert not dialog.descriptor_combos["format"].isVisible()
    dialog.offer_check.click()
    assert dialog.descriptor_combos["format"].isVisible()
    assert dialog.descriptors() is None, "an offer needs a collection code"
    dialog.code_combo.setCurrentIndex(dialog.code_combo.findData("S01"))
    combo = dialog.descriptor_combos["format"]
    combo.setCurrentIndex(combo.findData("cash"))
    assert combo.currentText() == "cash game"

    dialog.package_button.click()
    _idle(qtbot, dialog)

    assert services.descriptors == [{"format": "cash"}]
    assert services.packages[0][1] == tmp_path / "offer.zip"


def test_a_package_never_overwrites_a_file(qtbot, dialog, source, services, tmp_path, monkeypatch) -> None:
    _approved(qtbot, dialog, source, tmp_path)
    existing = tmp_path / "old.zip"
    existing.write_bytes(b"old")
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a, **k: (str(existing), ""))
    dialog.hand_tree.topLevelItem(0).setCheckState(0, Qt.CheckState.Checked)

    dialog.package_button.click()

    assert not services.packages
    assert "already exists" in dialog.status_label.text()
    assert existing.read_bytes() == b"old"


def test_a_developer_fixture_offers_no_community_package(qtbot, dialog, source, tmp_path) -> None:
    _ready_to_preview(qtbot, dialog, source, tmp_path)
    _choose(dialog, Profile.DEVELOPER_FIXTURE)
    dialog.preview_button.click()
    _idle(qtbot, dialog)
    dialog.approve_check.click()
    dialog.tabs.setCurrentIndex(STEP_EXPORT)

    assert not dialog.package_box.isVisible()
    assert "contributor profile only" in dialog.package_note.text()
    assert "Do not publish" in dialog.risks_label.text()


def test_a_refused_package_shows_no_offer(qtbot, dialog, source, services, tmp_path, monkeypatch) -> None:
    services.package_findings = (Finding("package.incomplete_hand", Severity.BLOCKER, 1, 2),)
    _approved(qtbot, dialog, source, tmp_path)
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *a, **k: (str(tmp_path / "c.zip"), ""))
    dialog.hand_tree.topLevelItem(0).setCheckState(0, Qt.CheckState.Checked)

    dialog.package_button.click()
    _idle(qtbot, dialog)

    assert "The package was refused." in dialog.package_result_label.text()
    assert "package.incomplete_hand" in dialog.package_result_label.text()
    assert not dialog.offer_view.isVisible()


# ------------------------------------------------------- language and keyboard


def test_the_french_window_fits_a_narrow_screen(qtbot, services, source, tmp_path, monkeypatch) -> None:
    messages = i18n_compile.parse_po(ROOT / "locale" / "fpdb-fr_FR.po")
    monkeypatch.setattr("builtins._", lambda text: messages.get(text, text), raising=False)
    window = _open(qtbot, services)
    _approved(qtbot, window, source, tmp_path)

    assert window.windowTitle() == "Anonymiser des historiques de mains"
    assert window.next_button.text() == "Suiv."
    for step in range(4):
        window.tabs.setCurrentIndex(step)
        window.resize(640, 480)
        qtbot.wait(10)
        assert window.minimumSizeHint().width() <= 640, step
        page = window.tabs.widget(step)
        area = page if isinstance(page, QScrollArea) else page.findChild(QScrollArea)
        assert area.widget().minimumSizeHint().width() <= area.viewport().width(), step


def test_tab_reaches_the_controls_of_the_privacy_step(qtbot, dialog, source, tmp_path) -> None:
    _ready_to_preview(qtbot, dialog, source, tmp_path)
    dialog.activateWindow()
    dialog.profile_combo.setFocus()
    reached = {dialog.focusWidget()}
    for _step in range(20):
        qtbot.keyClick(dialog.focusWidget(), Qt.Key.Key_Tab)
        reached.add(dialog.focusWidget())

    assert {dialog.hero_edit, dialog.mapping_check, dialog.destination_edit, dialog.preview_button} <= reached


# ----------------------------------------------------------------------- menu


def test_the_tools_menu_opens_one_anonymizer(qtbot) -> None:
    """The real menu entry and the real handler of ``fpdb.pyw``, on a bare main window."""
    tree = ast.parse((ROOT / "fpdb_3_legacy" / "fpdb.pyw").read_text(encoding="utf-8"))
    source_class = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == "fpdb")
    source_class.bases = [ast.Name("QMainWindow", ast.Load())]
    source_class.body = [
        node for node in source_class.body if isinstance(node, ast.FunctionDef) and node.name == "dia_anonymize_hands"
    ]
    namespace: dict[str, Any] = {"QMainWindow": QMainWindow}
    module = ast.fix_missing_locations(ast.Module(body=[source_class], type_ignores=[]))
    exec(compile(module, "fpdb.pyw", "exec"), namespace)  # noqa: S102 - one method of the application's own source  # pylint: disable=exec-used  # nosemgrep
    window = namespace["fpdb"]()
    qtbot.addWidget(window)
    tools = next(menu for menu in menu_layout.menu_layout() if menu.title == "Tools")
    item = next(item for item in tools.items if item.handler == "dia_anonymize_hands")
    menu = QMenu(window)
    action = menu.addAction(item.label)
    action.triggered.connect(getattr(window, item.handler))

    action.trigger()
    first = window.hh_anonymizer
    action.trigger()

    assert item.label == "Anonymize Hand Histories…"
    assert isinstance(first, HandHistoryAnonymizerDialog)
    assert first.isVisible()
    assert not first.isModal()
    assert window.hh_anonymizer is first
    first.close()
