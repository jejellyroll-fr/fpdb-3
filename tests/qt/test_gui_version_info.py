"""The Version tab renders every collected fact, and can hand it to the user.

Issue #226: the point of the tab is that a user can read their build's identity
off one screen and paste it into an issue. These tests hold that end of it --
the rows actually reach the view, arbitrary paths cannot break the HTML, and the
copy button produces text worth pasting.
"""

from __future__ import annotations

import pytest

from fpdb_3_legacy import version_info

pytest.importorskip("PySide6.QtWidgets")

from fpdb_3_legacy import GuiVersionInfo  # noqa: E402 - after the Qt availability probe


class _Config:
    def __init__(self, file="/tmp/HUD_config.xml") -> None:
        self.file = file


class _Db:
    def get_backend_name(self):
        return "SQLite"

    def is_connected(self):
        return True


@pytest.fixture
def version_tab(qtbot):
    widget = GuiVersionInfo.GuiVersionInfo(config=_Config(), db=_Db(), version="3.6.4")
    qtbot.addWidget(widget)
    widget.show()
    qtbot.waitUntil(widget.copy_button.isEnabled, timeout=25000)
    return widget


@pytest.mark.qt
def test_the_tab_shows_the_version_packaging_and_environment(version_tab) -> None:
    rendered = version_tab.browser.toPlainText()

    assert "3.6.4" in rendered
    for label in ("FPDB version", "Packaging", "Python", "PySide6", "SQLite", "Configuration file", "Database"):
        assert label in rendered, f"missing row: {label}"


@pytest.mark.qt
def test_the_tab_links_to_the_repository_and_the_issue_tracker(version_tab) -> None:
    html = version_tab.browser.toHtml()

    assert version_info.REPOSITORY_URL in html
    assert version_info.ISSUES_URL in html


@pytest.mark.qt
def test_links_open_in_a_browser_instead_of_blanking_the_view(version_tab) -> None:
    """A QTextBrowser navigates internally by default, which would replace the
    report with a failed page load."""
    assert version_tab.browser.openExternalLinks()


@pytest.mark.qt
def test_the_tab_shows_the_active_configuration_file_and_database(version_tab) -> None:
    rendered = version_tab.browser.toPlainText()

    assert "/tmp/HUD_config.xml" in rendered
    assert "SQLite" in rendered


@pytest.mark.qt
def test_a_config_path_with_markup_characters_is_not_swallowed_by_the_html(qtbot) -> None:
    """Windows paths and profile names carry & and <; unescaped they would eat
    the rest of the line the reader needs."""
    widget = GuiVersionInfo.GuiVersionInfo(config=_Config(file="C:/A&B/<hero>/HUD_config.xml"), version="3.6.4")
    qtbot.addWidget(widget)
    widget.show()
    qtbot.waitUntil(widget.copy_button.isEnabled, timeout=25000)

    assert "C:/A&B/<hero>/HUD_config.xml" in widget.browser.toPlainText()


@pytest.mark.qt
def test_copying_the_report_puts_the_same_facts_on_the_clipboard(version_tab) -> None:
    from PySide6.QtGui import QGuiApplication

    version_tab.copy_report()
    copied = QGuiApplication.clipboard().text()

    assert "3.6.4" in copied
    assert "Python" in copied
    assert version_tab.status_label.text()


@pytest.mark.qt
def test_the_tab_opens_before_a_database_exists(qtbot) -> None:
    """The Help menu is reachable at startup, before load_profile builds a Database."""
    widget = GuiVersionInfo.GuiVersionInfo(config=_Config(), db=None, version="3.6.4")
    qtbot.addWidget(widget)
    widget.show()
    qtbot.waitUntil(widget.copy_button.isEnabled, timeout=25000)

    assert "not connected" in widget.browser.toPlainText()


def test_the_plain_text_report_is_fenced_for_pasting_into_an_issue() -> None:
    report = version_info.collect_report(version="3.6.4", config_file="/tmp/HUD_config.xml")

    text = GuiVersionInfo.report_as_text(report)

    assert text.startswith("```")
    assert text.rstrip().endswith("```")
    assert "3.6.4" in text


def test_the_rendered_rows_and_the_copied_text_come_from_the_same_source() -> None:
    """Two renderings of the same facts must not be able to disagree."""
    report = version_info.collect_report(version="3.6.4")

    text = GuiVersionInfo.report_as_text(report)

    for label, value in GuiVersionInfo.report_rows(report):
        assert label in text
        assert str(value) in text


def test_a_packaged_build_says_so_instead_of_showing_an_empty_git_row() -> None:
    report = version_info.VersionReport(
        version="3.6.4",
        packaging="PyInstaller",
        git=version_info.GitCheckout(is_repository=False),
    )

    rows = dict(GuiVersionInfo.report_rows(report))

    assert "Git checkout" in rows
    assert "Git commit" not in rows


def test_a_packaged_build_shows_the_provenance_its_packaging_embedded() -> None:
    """The tab agrees with the title: same describe string, same build (#1146)."""
    report = version_info.VersionReport(
        version="3.11.1",
        packaging="PyInstaller",
        git=version_info.GitCheckout(is_repository=False),
        provenance={
            "describe": "v3.11.1-4-g574e7de",
            "commit": "574e7de",
            "packaging": "PyInstaller",
            "built_at": "2026-12-18T00:00:00Z",
        },
    )

    rows = dict(GuiVersionInfo.report_rows(report))

    assert rows["Built from"] == "v3.11.1-4-g574e7de"
    assert rows["Built by"] == "PyInstaller"
    assert rows["Built at"] == "2026-12-18T00:00:00Z"
    # Still not a checkout, and the tab says so rather than claiming a branch.
    assert "Git checkout" in rows


def test_a_source_checkout_shows_no_embedded_provenance_rows() -> None:
    """A source tree asks git; there is nothing embedded to show."""
    report = version_info.VersionReport(version="3.11.1", packaging="Source", git=version_info.GitCheckout(False))

    labels = [label for label, _value in GuiVersionInfo.report_rows(report)]

    assert "Built from" not in labels
    assert "Built by" not in labels


@pytest.mark.qt
def test_blocked_probe_does_not_block_paint_or_interaction(qtbot, monkeypatch):
    import threading

    from PySide6.QtCore import QTimer

    entered, release, completed = threading.Event(), threading.Event(), threading.Event()
    real = version_info.collect_report_from_snapshot

    def blocked(*args):
        entered.set()
        release.wait(5)
        completed.set()
        return real(*args)

    class Painted(GuiVersionInfo.GuiVersionInfo):
        painted = False

        def paintEvent(self, event):
            self.painted = True
            super().paintEvent(event)

    monkeypatch.setattr(version_info, "collect_report_from_snapshot", blocked)
    widget = Painted(config=_Config(), db=_Db(), version="test-build")
    qtbot.addWidget(widget)
    action = []
    try:
        widget.show()
        QTimer.singleShot(0, lambda: action.append(True))
        qtbot.waitUntil(lambda: entered.is_set() and widget.painted and bool(action), timeout=3000)
        assert not completed.is_set()
        assert not widget.copy_button.isEnabled()
        assert "test-build" in widget.browser.toPlainText()
        widget.copy_report()
        assert not widget.status_label.text().startswith("Report copied")
    finally:
        release.set()
    qtbot.waitUntil(widget.copy_button.isEnabled, timeout=25000)
    assert "SQLite" in widget.browser.toPlainText()


@pytest.mark.qt
def test_report_inherits_the_application_font_and_keeps_links(version_tab):
    html = version_tab._build_html()
    assert "-apple-system" not in html
    assert "BlinkMacSystemFont" not in html
    assert "font-family" not in html
    assert "3.6.4" in version_tab.browser.toPlainText()
    assert f'href="{version_info.REPOSITORY_URL}"' in html
    assert f'href="{version_info.REPOSITORY_URL}"' in version_tab.browser.toHtml()
    assert version_tab.browser.openExternalLinks()


def test_unknown_git_status_is_not_rendered_clean():
    report = version_info.VersionReport("test", "Source", version_info.GitCheckout(True, "abc", "dev", None))
    assert dict(GuiVersionInfo.report_rows(report))["Working tree"] == "unknown"
    assert "unknown" in GuiVersionInfo.report_as_text(report)


@pytest.mark.qt
def test_closed_probe_cannot_replace_reopened_report(qtbot, monkeypatch):
    import threading
    from dataclasses import replace

    entered, release, finished = threading.Event(), threading.Event(), threading.Event()
    second_entered, second_release = threading.Event(), threading.Event()
    calls = []

    def real(*args):
        return version_info.VersionReport(args[0], "Source", version_info.GitCheckout(False))

    def probe(*args):
        calls.append(True)
        if len(calls) == 1:
            entered.set()
            release.wait(5)
            finished.set()
            return replace(real(*args), version="stale")
        second_entered.set()
        second_release.wait(5)
        return replace(real(*args), version="current")

    monkeypatch.setattr(version_info, "collect_report_from_snapshot", probe)
    widget = GuiVersionInfo.GuiVersionInfo(version="initial")
    qtbot.addWidget(widget)
    try:
        widget.show()
        qtbot.waitUntil(entered.is_set)
        widget.close()
        widget.show()
        qtbot.waitUntil(second_entered.is_set)
        release.set()
        qtbot.waitUntil(finished.is_set)
        qtbot.wait(150)
        assert not widget.copy_button.isEnabled()
        second_release.set()
        qtbot.waitUntil(widget.copy_button.isEnabled, timeout=25000)
        assert widget.report.version == "current"
    finally:
        release.set()
        second_release.set()
    qtbot.waitUntil(finished.is_set)
    widget._receive_report()
    assert widget.report.version == "current"


@pytest.mark.qt
@pytest.mark.parametrize("timeout", [False, True])
def test_probe_failure_or_timeout_finishes_without_blocking(qtbot, monkeypatch, timeout):
    import threading

    release = threading.Event()

    def probe(*args):
        if timeout:
            release.wait(5)
        raise RuntimeError("unavailable")

    monkeypatch.setattr(version_info, "collect_report_from_snapshot", probe)
    monkeypatch.setattr(GuiVersionInfo, "_PROBE_TIMEOUT_SECONDS", 0.1)
    widget = GuiVersionInfo.GuiVersionInfo(version="test")
    qtbot.addWidget(widget)
    try:
        widget.show()
        qtbot.waitUntil(widget.copy_button.isEnabled, timeout=3000)
        assert widget.status_label.text()
        assert widget.report.version == "test"
        assert dict(GuiVersionInfo.report_rows(widget.report))["Git checkout"] == "unknown"
    finally:
        release.set()
