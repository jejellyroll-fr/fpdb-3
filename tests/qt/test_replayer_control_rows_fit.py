"""No control in the Replayer's control rows is ever squeezed below its text (#1176).

The rows are centred QHBoxLayouts, so when the window is narrower than a row Qt
shrinks every control below the width its text needs. At the 900x620 minimum that
was not a theoretical risk: measured with Qt's own sizeHint, **five** visible
buttons were narrower than their own hint in English ('Odds for all players' had
71 px for a hint of 149) and **eight** in French ('Cotes de tous les joueurs' had
69 px for 183), and the rightmost control overflowed the window by 14-16 px. The
certification that found it (#1174) ran in French, which is why the issue reads as
a translation problem; the baseline shows English clips too, so shortening labels
would only have moved the defect to the next locale.

The fix puts each row in a horizontal scroll area that honours the content's size
hint instead of squeezing it, so a control keeps the width its text needs and the
view scrolls sideways when the window is narrower -- the rule the Hand Viewer
already uses. What is pinned here is the invariant, measured the way Qt measures
it, which makes it portable across platforms and fonts:

* at the window minimum, no visible button is narrower than its own sizeHint;
* the same holds when the real French labels are applied, read from the committed
  ``locale/fpdb-fr_FR.po`` (the .po is committed, the compiled .mo is not, so the
  test does not depend on a catalogue being built first);
* the rows are inside scroll areas that ask for a horizontal bar only when needed,
  which is the mechanism that makes the invariant hold instead of clipping.

Both locale cases fail on the unfixed tree (5 and 8 squeezed buttons) and pass
with the fix.
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

import pytest
from PySide6.QtCore import QEvent, QPoint
from PySide6.QtGui import QFontMetrics, QHelpEvent
from PySide6.QtWidgets import QAbstractButton, QScrollArea

from fpdb_3_legacy import i18n_compile
from fpdb_3_legacy.GuiReplayer import REPLAYER_COMPACT_CONTROLS_WIDTH, REPLAYER_COMPACT_WIDTH, GuiReplayer

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows]

REPO_ROOT = Path(__file__).resolve().parents[2]
FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "hands" / "pokerstars"
CASH_HAND = "holdem/cash_nl_6max.txt"
FRENCH_PO = REPO_ROOT / "locale" / "fpdb-fr_FR.po"

#: The rows this issue is about, by the objectName their scroll area carries.
SCROLLING_ROWS = ("replayerPlaybackScroll", "replayerOptionsScroll")


def _french_labels() -> dict[str, str]:
    """The committed French wording, keyed by the English message id."""
    return {
        entry.msgid: entry.msgstr
        for entry in i18n_compile.read_entries(FRENCH_PO)
        if entry.msgid and entry.msgstr and not entry.plural
    }


def _apply_french_labels(replayer: GuiReplayer, labels: dict[str, str]) -> int:
    """Give every button and checkbox its French text; return how many changed."""
    applied = 0
    for button in replayer.findChildren(QAbstractButton):
        french = labels.get(button.text())
        if french and french != button.text():
            button.setText(french)
            applied += 1
    # The HUD switch's full name, kept while a half screen shows it as "HUD" (#1820).
    full = getattr(replayer, "_dynamic_hud_full_label", None)
    if full in labels:
        replayer._dynamic_hud_full_label = labels[full]
    return applied


def _squeezed(replayer: GuiReplayer) -> list[str]:
    """The visible buttons narrower or shorter than their own sizeHint, with the numbers."""
    squeezed = []
    for button in replayer.findChildren(QAbstractButton):
        if not button.isVisible() or not button.text():
            continue
        hint = button.sizeHint()
        if button.width() < hint.width() or button.height() < hint.height():
            squeezed.append(
                f"{button.text()!r} has {button.width()}x{button.height()}px, needs {hint.width()}x{hint.height()}px"
            )
    return squeezed


@pytest.fixture
def make_replayer(qtbot, importer, fresh_db, legacy_config, tmp_path):
    """A real offscreen replayer on one imported hand, as the other replay tests build it."""

    def build() -> GuiReplayer:
        source = FIXTURES / CASH_HAND
        copy = tmp_path / "cash_nl_6max.txt"
        copy.write_bytes(source.read_bytes())
        importer.addImportFile(str(copy), "PokerStars")
        importer.runImport()
        cursor = fresh_db.get_cursor()
        cursor.execute("SELECT MAX(id) FROM Hands")
        hand_id = int(cursor.fetchone()[0])
        widget = GuiReplayer(legacy_config, fresh_db.sql, MagicMock(), [hand_id], db=fresh_db)
        qtbot.addWidget(widget)
        widget.play_hand(0)
        return widget

    yield build


def _at_minimum(replayer: GuiReplayer) -> None:
    """Resize to the window minimum and let the layout settle."""
    from PySide6.QtWidgets import QApplication

    replayer.resize(replayer.minimumWidth(), replayer.minimumHeight())
    app = QApplication.instance()
    app.processEvents()
    app.processEvents()


def test_no_control_is_squeezed_at_the_window_minimum(make_replayer) -> None:
    """English baseline: the row must not compress a control below its own hint."""
    replayer = make_replayer()
    _at_minimum(replayer)

    assert not _squeezed(replayer)


def test_half_screen_folds_the_inspector_and_restores_it(make_replayer) -> None:
    from PySide6.QtWidgets import QApplication

    replayer = make_replayer()
    replayer.stateSlider.setValue(min(4, replayer.stateSlider.maximum()))
    state = replayer.stateSlider.value()

    for width in (960, 768, 640):
        replayer.resize(width, 620 if width == 960 else 480)
        QApplication.processEvents()
        assert replayer.width() == width
        assert replayer.inspector.collapsed
        assert replayer.canvas.width() >= 560
        assert replayer.stateSlider.value() == state

    replayer.resize(1200, 1040)
    QApplication.processEvents()
    assert not replayer.inspector.collapsed
    assert replayer.stateSlider.value() == state


def test_long_hand_header_fits_and_keeps_its_full_text_on_the_canvas(make_replayer) -> None:
    from PySide6.QtWidgets import QApplication

    replayer = make_replayer()
    replayer.resize(640, 480)
    QApplication.processEvents()
    replayer.info = "Fixed Limit 7 Card Stud Hi/Lo 1.0USD hand n° 7008 played on PokerStars.COM"

    title, bounds, font, _color = replayer._header_lines(0)[0]

    assert QFontMetrics(font).horizontalAdvance(title) <= bounds.width()
    assert replayer.canvas.toolTip().startswith(replayer.info)
    assert "Player1:" in replayer.canvas.toolTip()
    assert replayer.canvas.accessibleDescription() == replayer.canvas.toolTip()


def test_long_hand_header_tooltip_is_not_swallowed_by_canvas(make_replayer) -> None:
    replayer = make_replayer()
    replayer.canvas.setToolTip("Full hand title and player stacks")
    event = QHelpEvent(QEvent.Type.ToolTip, QPoint(10, 10), QPoint(10, 10))

    assert replayer.canvas.event(event)
    assert event.isAccepted()


def test_no_control_is_squeezed_with_the_french_labels(make_replayer) -> None:
    """The issue's own scenario: the real French wording at the same minimum."""
    replayer = make_replayer()
    applied = _apply_french_labels(replayer, _french_labels())
    assert applied > 0, "no French label was applied -- the catalogue lookup is broken"
    _at_minimum(replayer)

    assert not _squeezed(replayer)


@pytest.mark.parametrize("french", [False, True], ids=["english", "french"])
def test_no_control_is_squeezed_where_the_full_rows_come_back(make_replayer, french: bool) -> None:
    """The narrowest window that shows every control: below it, most of them are in the menu.

    The two tests above no longer see the controls a row can squeeze, all of them
    hidden at the minimum since the rows are compact there.
    """
    from PySide6.QtWidgets import QApplication

    replayer = make_replayer()
    if french:
        assert _apply_french_labels(replayer, _french_labels())
    replayer.resize(REPLAYER_COMPACT_CONTROLS_WIDTH, 700)
    QApplication.processEvents()
    QApplication.processEvents()

    assert replayer.showCards.isVisible() and replayer.history_button.isVisible()
    assert not _squeezed(replayer)


def test_compact_canvas_does_not_cover_playback_controls(make_replayer) -> None:
    from PySide6.QtWidgets import QApplication

    replayer = make_replayer()
    replayer.resize(640, 480)
    QApplication.processEvents()
    QApplication.processEvents()

    canvas_bottom = replayer.canvas.mapTo(replayer, QPoint(0, replayer.canvas.height())).y()
    slider_top = replayer.stateSlider.mapTo(replayer, QPoint(0, 0)).y()
    frame = replayer._frame_from_state(replayer.states[replayer._frame_on_screen()])
    layout = replayer._canvas_layout(frame)

    assert replayer.size().width() == 640
    assert replayer.size().height() == 480
    assert canvas_bottom <= slider_top
    assert layout.table_rect.bottom() <= replayer.canvas.height()
    for row_name in SCROLLING_ROWS:
        row = replayer.findChild(QScrollArea, row_name)
        assert row is not None
        row_bottom = row.mapTo(replayer, QPoint(0, row.height())).y()
        assert row_bottom <= replayer.height()


def test_compact_transport_fits_and_secondary_controls_work_from_overflow(make_replayer) -> None:
    """At half width, transport stays visible while secondary controls move to More."""
    from PySide6.QtWidgets import QApplication

    replayer = make_replayer()
    replayer.resize(640, 480)
    app = QApplication.instance()
    app.processEvents()
    assert replayer.moreOptionsButton.isVisible()
    assert not replayer.inspector.isVisible() or replayer.inspector.collapsed
    replayer.handlist.append(replayer.handlist[0])
    replayer._sync_hand_controls()
    assert replayer.prevHandButton.isVisible()
    assert replayer.nextHandButton.isVisible()
    assert not replayer.autoPlayBox.isVisible()
    for button in (
        replayer.startButton,
        replayer.prevButton,
        replayer.playPauseButton,
        replayer.nextButton,
        replayer.endButton,
    ):
        assert button.isVisible() and button.width() >= button.sizeHint().width(), button.text()
    for name in SCROLLING_ROWS:
        area = replayer.findChild(QScrollArea, name)
        assert area is not None
        assert not area.horizontalScrollBar().isVisible(), f"{name} still needs sideways scrolling"

    # Hidden cards, big blinds and the HUD switch stay on screen (#1820).
    for essential in (replayer.showCards, replayer.bb_amounts_box, replayer.dynamic_hud_box):
        assert essential.isVisible(), essential.text()
    actions = {action.text(): action for action in replayer.moreOptionsMenu.actions() if action.isVisible()}
    assert replayer.showCards.text() not in actions
    actions[replayer.speedButtons[2.0].text()].trigger()
    assert replayer.speed_multiplier == 2.0
    assert replayer._compact_speed_actions[2.0].isChecked()


def test_overflow_profile_menu_follows_a_profile_chosen_by_the_hand(make_replayer) -> None:
    """A profile set without signals, as ``_hud_load`` does, is the one the menu checks.

    In compact mode the selector is hidden, so the overflow menu is the only place
    that names the profile supplying the HUD. Loading a hand changes the selector
    with its signals blocked; the menu must still check that profile, and offer the
    list as it is now rather than as it was when the window was built.
    """
    replayer = make_replayer()
    combo = replayer.hud_profile_combo
    combo.blockSignals(True)
    combo.clear()
    combo.addItems(["Alpha", "Bravo", "Charlie"])
    combo.setCurrentText("Alpha")
    combo.blockSignals(False)
    menu = replayer._hud_profile_menu
    combo.setEnabled(False)
    menu.aboutToShow.emit()
    assert [action.text() for action in menu.actions()] == ["Alpha", "Bravo", "Charlie"]
    assert not any(action.isEnabled() for action in menu.actions()), "the HUD is off: no profile to pick"

    combo.setEnabled(True)

    combo.blockSignals(True)
    combo.setCurrentText("Charlie")
    combo.blockSignals(False)
    menu.aboutToShow.emit()

    checked = [action.text() for action in menu.actions() if action.isChecked()]
    assert checked == ["Charlie"]

    next(action for action in menu.actions() if action.text() == "Bravo").trigger()
    assert combo.currentText() == "Bravo"
    menu.aboutToShow.emit()
    assert [action.text() for action in menu.actions() if action.isChecked()] == ["Bravo"]


# -- #1820: one shortcut for cards and felt, the secondary actions in Options -----------------------------------------

REMOVED_APPEARANCE_WIDGETS = (
    "deckLabel",
    "deckTypeCombo",
    "deckShareAll",
    "deckPreview",
    "deckPrefsButton",
    "skinButton",
)
WIDTHS = (640, 768, 960, REPLAYER_COMPACT_WIDTH, REPLAYER_COMPACT_CONTROLS_WIDTH, 1366)


def test_the_six_appearance_controls_are_replaced_by_one_shortcut(make_replayer) -> None:
    replayer = make_replayer()

    assert not [name for name in REMOVED_APPEARANCE_WIDGETS if hasattr(replayer, name)]
    assert replayer.cardsTableButton.text() == "Cards and table…"
    assert "(C)" in replayer.cardsTableButton.toolTip()


@pytest.mark.parametrize("french", [False, True], ids=["english", "french"])
@pytest.mark.parametrize("hands", [1, 2], ids=["one-hand", "hand-list"])
def test_no_essential_control_needs_sideways_scrolling(make_replayer, french: bool, hands: int) -> None:
    """At 640, 768, 960, 1000, 1100 and 1366 px, in English and French, with and without a hand list."""
    from PySide6.QtWidgets import QApplication

    replayer = make_replayer()
    if hands > 1:
        replayer.handlist.append(replayer.handlist[0])
        replayer._sync_hand_controls()
    if french:
        assert _apply_french_labels(replayer, _french_labels())
    for width in WIDTHS:
        replayer.resize(width, 720)
        QApplication.processEvents()
        QApplication.processEvents()
        for name in SCROLLING_ROWS:
            area = replayer.findChild(QScrollArea, name)
            assert area.widget().sizeHint().width() <= area.viewport().width(), (width, name)
            assert not area.horizontalScrollBar().isVisible(), (width, name)
        for essential in (
            replayer.playPauseButton,
            replayer.prevButton,
            replayer.nextButton,
            replayer.showCards,
            replayer.bb_amounts_box,
            replayer.dynamic_hud_box,
            replayer.moreOptionsButton,
        ):
            assert essential.isVisible(), (width, essential.text())
        assert not _squeezed(replayer), width


def test_the_secondary_actions_are_in_options_at_every_width_and_follow_their_state(make_replayer) -> None:
    from PySide6.QtWidgets import QApplication

    replayer = make_replayer()
    replayer.resize(1366, 800)
    QApplication.processEvents()
    secondary = (
        replayer.all_decisions,
        replayer.detailed_analysis,
        replayer.reviewButton,
        replayer.scenarioButton,
        replayer.payoutsButton,
    )
    assert not any(widget.isVisible() for widget in secondary)
    replayer.scenarioButton.setEnabled(False)
    replayer.payoutsButton.setEnabled(True)
    replayer.moreOptionsMenu.aboutToShow.emit()

    actions = {action.text(): action for action in replayer.moreOptionsMenu.actions() if action.isVisible()}
    for widget in secondary:
        assert widget.text() in actions, widget.text()
    assert not actions[replayer.scenarioButton.text()].isEnabled()
    assert actions[replayer.payoutsButton.text()].isEnabled()
    assert replayer.cardsTableButton.text() not in actions, "on screen at this width: not twice"
    before = replayer.all_decisions.isChecked()
    actions[replayer.all_decisions.text()].trigger()
    assert replayer.all_decisions.isChecked() != before
    assert replayer.hud_profile_combo.isHidden()

    replayer.resize(640, 480)
    QApplication.processEvents()
    replayer.moreOptionsMenu.aboutToShow.emit()
    compact = {action.text() for action in replayer.moreOptionsMenu.actions() if action.isVisible()}
    assert replayer.cardsTableButton.text() in compact
    assert replayer.autoPlayBox.text() not in compact, "one hand: nothing to auto-play to"


def test_the_shortcut_and_the_c_key_open_cards_and_table_and_playback_resumes(make_replayer, monkeypatch) -> None:
    from fpdb_3_legacy import cards_table_dialog

    replayer = make_replayer()
    opened: list[tuple] = []

    def fake_open(config, parent, *, section, paint_preview):
        opened.append((config, parent, section, replayer.playing, paint_preview))

    monkeypatch.setattr(cards_table_dialog, "open_cards_table", fake_open)
    replayer.cardsTableButton.click()
    replayer.play_clicked(False)
    assert replayer.playing
    frame = replayer._frame_on_screen()
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    QTest.keyClick(replayer, Qt.Key.Key_C)

    assert [(entry[0], entry[1], entry[2]) for entry in opened] == [(replayer.conf, replayer, "replayer")] * 2
    assert opened[1][3] is False, "paused while the preferences are open"
    assert replayer.playing, "and playing again afterwards"
    assert replayer._frame_on_screen() >= frame
    assert opened[0][4] == replayer._skin_preview
    replayer.play_clicked(False)
