"""The real windows: the replayer with its HUD and inspector, and beside the Tournament Viewer (#1116).

Each picture is what Qt draws of the widget itself, on a size this module asks for. It is
not the desktop: no window manager placed anything, so dragging a window to a screen edge,
keyboard Snap and the native frame stay to be checked by hand on the system concerned.
"""

from __future__ import annotations

import gettext
import importlib.machinery
import importlib.util
import os
import platform
import re
import shutil
import sys
from collections.abc import Callable, Iterator
from pathlib import Path
from time import monotonic, sleep
from typing import Any
from unittest.mock import patch

import numpy as np
from PySide6.QtCore import QRect, QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtWidgets import QAbstractButton, QApplication, QComboBox, QDialog, QMessageBox, QWidget

from fpdb_3_legacy import replay_scene
from fpdb_3_legacy.color_contrast import contrast_ratio
from tools.replayer_certification import workspace
from tools.replayer_certification.hands import LAST_ACTION, MIXED_TOURNAMENT, SCENARIOS
from tools.replayer_certification.scenes import Recorder, covered, cut_texts, geometry_problems, rgb, step_index, things
from tools.replayer_certification.skins import Look

REPO = Path(__file__).resolve().parents[2]
TIMEOUT = 30.0
#: Half of a 1920 x 1080 screen less a 40 px task bar, and the replayer's own smallest size.
HALF_SCREEN = (960, 1040)
SMALLEST = (900, 620)
WIDE = (1440, 900)


def private_copy(root: Path, name: str) -> Path:
    """A workspace of its own for one process: the windows write their widths in the configuration."""
    target = root / "windows" / name
    if target.exists():
        shutil.rmtree(target)
    shutil.copytree(root / "data", target / "data")
    config = target / "data" / "HUD_config.xml"
    text = config.read_text(encoding="utf-8")
    config.write_text(text.replace(str(root / "data"), str(target / "data")), encoding="utf-8")
    return target


def install_language(language: str) -> None:
    """The translations fpdb loads at start; a missing catalogue stops the run rather than showing English."""
    from fpdb_3_legacy.localized_formats import set_format_locale

    set_format_locale(language)
    if language == "en":
        gettext.NullTranslations().install()
        return
    from fpdb_3_legacy.i18n_compile import ensure_compiled

    ensure_compiled(REPO / "locale")
    gettext.translation("fpdb", str(REPO / "locale"), languages=[language]).install()


def no_dialogs() -> None:
    """A dialog would wait for a click nobody gives: fail with its text instead."""

    def unexpected(*arguments: Any, **_named: Any) -> None:
        raise RuntimeError(f"unexpected dialog: {[text for text in arguments if isinstance(text, str)]}")

    for dialog in (QDialog, QMessageBox):
        setattr(dialog, "exec", unexpected)
    for name in ("information", "warning", "question", "critical"):
        setattr(QMessageBox, name, staticmethod(unexpected))


def closed_at_once(dialog: QDialog) -> int:
    """What a user who closes the notice does; its text goes to the output of the run."""
    text = dialog.text() if isinstance(dialog, QMessageBox) else dialog.windowTitle()
    print(f"closed at start: {text}", file=sys.stderr)
    return 0


def wait_until(ready: Callable[[], bool], what: str) -> None:
    limit = monotonic() + TIMEOUT
    while not ready():
        if monotonic() > limit:
            raise RuntimeError(f"waited {TIMEOUT:g} s for {what}")
        QApplication.processEvents()
        sleep(0.01)
    QApplication.processEvents()


def picture(widget: QWidget, size: tuple[int, int]) -> QImage:
    """The widget laid out at ``size``, then drawn."""
    widget.resize(*size)
    widget.show()
    for _ in range(3):
        QApplication.processEvents()
    widget.grab()
    QApplication.processEvents()
    return widget.grab().toImage()


# -- what is measured on a window --------------------------------------------------------------------------------


def unreachable(window: QWidget) -> Iterator[dict[str, Any]]:
    """The controls that are cut, and whether their row scrolls to them."""
    from PySide6.QtWidgets import QScrollArea

    for control in window.findChildren(QWidget):
        if not isinstance(control, (QAbstractButton, QComboBox)) or not control.isVisibleTo(window):
            continue
        shown = control.visibleRegion().boundingRect()
        if shown.width() >= control.width() - 1 and shown.height() >= control.height() - 1:
            continue
        parent = control.parentWidget()
        scrolls = False
        while parent is not None and parent is not window and not scrolls:
            if isinstance(parent, QScrollArea):
                bars = (parent.horizontalScrollBar(), parent.verticalScrollBar())
                scrolls = any(scroll_bar.maximum() > 0 for scroll_bar in bars)
            parent = parent.parentWidget()
        label = control.text() if isinstance(control, QAbstractButton) else control.currentText()
        yield {
            "check": "control cut",
            "what": label or control.objectName() or type(control).__name__,
            "shown": f"{shown.width()}x{shown.height()} of {control.width()}x{control.height()}",
            "reached by scrolling": scrolls,
        }


class Replayers:
    """The real replayer on the invented hands, one configuration of it after the other."""

    def __init__(self, root: Path, theme: str, language: str) -> None:
        from fpdb_3_legacy.ThemeManager import ThemeManager

        no_dialogs()
        self.hands = workspace.Hands(root)
        install_language(language)
        themes = ThemeManager()
        themes.initialize(config=self.hands.config)
        if not themes.set_qt_material_theme(theme, save=False, apply_to_ui=True):
            raise RuntimeError(f"unknown theme {theme}")
        themes.apply_legacy_polish()
        cursor = self.hands.database.get_cursor()
        cursor.execute("SELECT id FROM Hands WHERE siteHandNo > 9999 ORDER BY startTime DESC, id DESC LIMIT 1")
        #: The last demo hand: every player at the table has a past for the HUD to show.
        self.hud_hand = int(cursor.fetchone()[0])

    def open(self, hand: int, look: Look) -> Any:
        from fpdb_3_legacy.GuiReplayer import GuiReplayer

        if look.folder is None:
            os.environ.pop("FPDB_REPLAY_SKIN", None)
        else:
            os.environ["FPDB_REPLAY_SKIN"] = str(look.folder)
        window = GuiReplayer(self.hands.config, self.hands.database.sql, None, [hand], db=self.hands.database)
        window.play_hand(0)
        return window

    def shot(
        self,
        scenario: str,
        look: Look,
        size: tuple[int, int],
        *,
        hud: bool = False,
        inspector: bool = True,
    ) -> tuple[QImage, dict[str, Any]]:
        """Open, set, draw, measure and close one replayer."""
        hand = self.hud_hand if scenario == "hud" else self.hands.ids[int(SCENARIOS[scenario].hand)]  # type: ignore[arg-type]
        window = self.open(hand, look)
        try:
            index = step_index(window.shared_hand, LAST_ACTION)
            window.stateSlider.setValue(index)
            window.inspector.set_collapsed(not inspector)
            # The size first: the HUD is placed around the table as it is then.
            picture(window, size)
            if hud:
                window.dynamic_hud_box.setChecked(True)
                wait_until(
                    lambda: window.hud_layer is not None and window.hud_layer.windows is not None,
                    "the HUD of the replayed hand",
                )
            # A fold slides to the middle for a moment: the picture is taken once it is there.
            wait_until(lambda: not window._fold_timer.isActive(), "the end of the fold animation")
            with patch.object(replay_scene, "ReplayScenePainter", Recorder):
                image = picture(window, size)
            scene = Recorder.last
            subject = SCENARIOS.get(scenario, SCENARIOS["holdem-6max"])
            problems = list(geometry_problems(scene, subject, LAST_ACTION))
            hud_boxes = [QRectF(box) for box in window.hud_layer.occupied()] if hud else []
            for number, box in enumerate(hud_boxes, 1):
                problems += [
                    {"check": "covered by the HUD", "what": name, "block": number, "area": round(covered(box, rect))}
                    for name, rect in things(scene)
                    if covered(box, rect)
                ]
            measured = {
                "hand": window.shared_hand_id,
                "step": f"{index + 1}/{len(window.states)}",
                "window": [window.width(), window.height()],
                "canvas": [window.canvas.width(), window.canvas.height()],
                "hud_blocks": len(hud_boxes),
                "problems": problems,
                "texts": cut_texts(scene),
                "controls": list(unreachable(window)),
            }
            return image, measured
        finally:
            window.close()
            window.deleteLater()
            QApplication.processEvents()

    def close(self) -> None:
        self.hands.close()


# -- the main window and the replayer, side by side --------------------------------------------------------------


def main_window(config: Path, theme: str, language: str) -> Any:
    """fpdb's own main window, on the workspace's configuration."""
    sys.argv = ["fpdb.pyw", "-c", str(config)]
    sys.path.insert(0, str(REPO / "fpdb_3_legacy"))
    text = config.read_text(encoding="utf-8")
    text = re.sub(r'ui_language="[^"]*"', f'ui_language="{language}"', text)
    config.write_text(text, encoding="utf-8")
    # Before fpdb.pyw is read: the labels it builds once at import are translated too.
    install_language(language)
    loader = importlib.machinery.SourceFileLoader("fpdb_app", str(REPO / "fpdb_3_legacy" / "fpdb.pyw"))
    spec = importlib.util.spec_from_loader("fpdb_app", loader)
    if spec is None:
        raise RuntimeError("fpdb.pyw cannot be loaded")
    module = importlib.util.module_from_spec(spec)
    sys.modules["fpdb_app"] = module
    loader.exec_module(module)
    # It would read the language again, from fpdb's own folder instead of this run's copy.
    module.set_locale_translation = lambda: None  # type: ignore[attr-defined]
    # A new folder gets a welcome notice at the first start: read and closed, as a user would.
    from fpdb_3_legacy.Configuration import Config
    from fpdb_3_legacy.ThemeManager import ThemeManager

    themes = ThemeManager()
    themes.initialize(config=Config(file=str(config)))
    themes.set_qt_material_theme(theme, save=True, apply_to_ui=True)
    with patch.object(QDialog, "exec", closed_at_once), patch.object(QMessageBox, "exec", closed_at_once):
        window = module.fpdb()
        QApplication.processEvents()
    no_dialogs()
    window.change_theme(theme)
    QApplication.processEvents()
    return window


def beside(left: QImage, right: QImage) -> QImage:
    """Two windows put next to each other on one picture. Assembled here, not placed by a system."""
    sheet = QImage(left.width() + right.width(), max(left.height(), right.height()), QImage.Format.Format_RGB32)
    sheet.fill(QColor("#000000"))
    painter = QPainter(sheet)
    painter.drawImage(0, 0, left)
    painter.drawImage(left.width(), 0, right)
    painter.end()
    return sheet


class Desk:
    """The Tournament Viewer in the main window, and the replayer it opens."""

    def __init__(self, root: Path, theme: str, language: str) -> None:
        self.ids = workspace.hand_ids(root)
        self.window = main_window(root / "data" / "HUD_config.xml", theme, language)
        self.window.tab_tourney_viewer_stats(None)
        wait_until(lambda: bool(self._viewers()), "the Tournament Viewer")
        self.viewer = self._viewers()[0]
        self.viewer.loadHands(None)
        wait_until(lambda: self.viewer.filterModel.rowCount() > 0, "the tournament hands")
        # The order a session is reviewed in: the hands as they were played.
        column = self.viewer.colnum["SiteHandNo"]
        self.viewer.view.sortByColumn(column, Qt.SortOrder.AscendingOrder)
        QApplication.processEvents()

    def _viewers(self) -> list[Any]:
        from fpdb_3_legacy.GuiTourHandViewer import TourHandViewer

        return self.window.findChildren(TourHandViewer)

    def show_step(self, step: str = LAST_ACTION) -> None:
        self.replayer.stateSlider.setValue(step_index(self.replayer.shared_hand, step))
        wait_until(lambda: not self.replayer._fold_timer.isActive(), "the end of the fold animation")

    def collapse_filters(self, collapsed: bool) -> None:
        self.viewer.filters.sidebar_collapse.set_collapsed(collapsed)
        QApplication.processEvents()

    def open_hand(self, number: int) -> None:
        """Double-click the row of a hand, as the user does."""
        model, column = self.viewer.filterModel, self.viewer.colnum["HandId"]
        wanted = str(self.ids[number])
        row = next(row for row in range(model.rowCount()) if model.index(row, column).data() == wanted)
        self.viewer.view.doubleClicked.emit(model.index(row, 0))
        QApplication.processEvents()
        if self.viewer.replayer is None:
            raise RuntimeError("the viewer opened no replayer")

    @property
    def replayer(self) -> Any:
        return self.viewer.replayer

    def state(self) -> dict[str, Any]:
        """Which hand each window is on, their sizes and what does not fit."""
        view, colnum = self.viewer.view, self.viewer.colnum
        header, room = view.horizontalHeader(), view.viewport().width()
        rows = view.selectionModel().selectedRows(colnum["HandId"])
        hidden = [
            name
            for name in ("Stakes", "Pos", "Street0", "Net", "Game")
            if header.sectionViewportPosition(colnum[name]) + header.sectionSize(colnum[name]) > room
        ]
        numbers = {value: key for key, value in self.ids.items()}
        replayer = self.replayer
        return {
            "selected hand": numbers.get(int(rows[0].data())) if rows else None,
            "replayed hand": numbers.get(replayer.shared_hand_id),
            "game": replayer.shared_hand.gametype["category"],
            "step": f"{replayer.frame_index + 1}/{len(replayer.states)}",
            "rows": self.viewer.filterModel.rowCount(),
            "filters": "collapsed" if self.viewer.filters.sidebar_collapse.collapsed else "visible",
            "main window": [self.window.width(), self.window.height()],
            "replayer": [replayer.width(), replayer.height()],
            "canvas": [replayer.canvas.width(), replayer.canvas.height()],
            "columns past the edge": hidden,
            "selected row contrast": self._selected_contrast(),
            "controls": list(unreachable(replayer)),
        }

    def _selected_contrast(self) -> float | None:
        """The contrast of the selected row's stakes, read on its pixels."""
        view = self.viewer.view
        rows = view.selectionModel().selectedRows(self.viewer.colnum["Stakes"])
        if not rows:
            return None
        box: QRect = view.visualRect(rows[0]).adjusted(4, 3, -4, -3)
        region = rgb(view.viewport().grab(box).toImage()).reshape(-1, 3)
        if region.size == 0:
            return None
        ground = np.median(region, axis=0).astype(int)
        ink = region[np.abs(region.astype(int) - ground).sum(axis=1).argmax()]
        return round(contrast_ratio(*(f"#{r:02x}{g:02x}{b:02x}" for r, g, b in (ground, ink))), 2)

    def pair(self, main: tuple[int, int], replayer: tuple[int, int], *, viewer_left: bool = True) -> QImage:
        shots = [picture(self.window, main), picture(self.replayer, replayer)]
        return beside(*(shots if viewer_left else reversed(shots)))


def environment() -> dict[str, Any]:
    """What these pictures depend on, with nothing about the person who made them."""
    from PySide6.QtCore import qVersion
    from PySide6.QtGui import QFont, QFontInfo

    screen = QApplication.primaryScreen()
    area = screen.availableGeometry()
    return {
        "system": platform.system(),
        "release": platform.release(),
        "python": platform.python_version(),
        "qt": qVersion(),
        "platform plugin": QApplication.platformName(),
        "font asked": "Helvetica",
        "font used": QFontInfo(QFont("Helvetica")).family(),
        "work area": [area.width(), area.height()],
        "scaling": screen.devicePixelRatio(),
        "tournament": MIXED_TOURNAMENT,
    }
