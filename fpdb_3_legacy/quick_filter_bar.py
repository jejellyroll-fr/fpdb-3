"""Compact report controls backed by the existing Filters widgets.

Edits remain pending until Refresh, just as in the full filter panel. The
controls resolve their targets again after imports rebuild the panel.
"""

from __future__ import annotations

from PySide6.QtCore import QSignalBlocker, QSize, QTimer
from PySide6.QtWidgets import QComboBox, QGridLayout, QLabel, QMenu, QPushButton, QSizePolicy, QWidget

from fpdb_3_legacy.i18n import gettext as _


class QuickFilterBar(QWidget):
    def __init__(self, filters, collapse, parent=None):
        super().__init__(parent)
        self.filters = filters
        self.collapse = collapse
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self._before_collapsed = None
        self._columns = 0
        self.grid = QGridLayout(self)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.player = QComboBox()
        self.player.setAccessibleName(_("Player"))
        self.player.setMinimumContentsLength(10)
        self.player.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.period = QComboBox()
        self.period.setAccessibleName(_("Period"))
        self.period.setMinimumContentsLength(8)
        self.period.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.player.currentIndexChanged.connect(lambda index: self._choose_combo("heroList", index))
        self.period.currentIndexChanged.connect(lambda index: self._choose_combo("date_preset", index))
        self.rooms = self._menu_button(_("Room"), "cbSites")
        self.games = self._menu_button(
            _("Variant"), "cbGames" if filters.display.get("UseType") == "ring" else "cbTourneyCat"
        )
        self.stakes = self._menu_button(
            _("Stakes") if filters.display.get("UseType") == "ring" else _("Buy-in"),
            "cbLimits" if filters.display.get("UseType") == "ring" else "cbTourneyBuyin",
        )
        self.more = QPushButton(_("More filters"))
        self.more.clicked.connect(collapse.toggle)
        collapse.collapsedChanged.connect(
            lambda collapsed: self.more.setText(_("More filters") if collapsed else _("Hide filters"))
        )
        self.refresh = QPushButton(_("Refresh"))
        self.refresh.clicked.connect(self._apply)
        self.controls = [
            self._labeled(_("Player"), self.player),
            self.rooms,
            self.games,
            self.stakes,
            self._labeled(_("Period"), self.period),
            self.more,
            self.refresh,
        ]
        self._arrange(3)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._sync)
        filters.controlsRebuilt.connect(self._bind)
        self._bind()
        getter = getattr(filters.conf, "get_navigation_layout", lambda: "classic")
        self.set_modern(getter() == "sidebar")

    @staticmethod
    def _labeled(label, control):
        from PySide6.QtWidgets import QHBoxLayout

        box = QWidget()
        row = QHBoxLayout(box)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(QLabel(label))
        row.addWidget(control, 1)
        return box

    def _menu_button(self, label, attribute):
        button = QPushButton(label)
        button.setProperty("criterion", attribute)
        button.setProperty("label", label)
        menu = QMenu(button)
        button.setMenu(menu)
        menu.aboutToShow.connect(lambda: self._populate(menu, attribute))
        return button

    def _populate(self, menu, attribute):
        menu.clear()
        boxes = getattr(self.filters, attribute, {})
        for key, box in boxes.items():
            action = menu.addAction(box.text())
            action.setCheckable(True)
            action.setChecked(box.isChecked())
            action.setEnabled(box.isEnabled())
            action.toggled.connect(lambda checked, key=key: self._check(attribute, key, checked))

    def _check(self, attribute, key, checked):
        box = getattr(self.filters, attribute, {}).get(key)
        if box is not None and box.isEnabled():
            box.setChecked(checked)
            self._timer.start(0)

    def _choose_combo(self, name, index):
        combo = getattr(self.filters, name, None)
        if combo is not None and 0 <= index < combo.count():
            combo.setCurrentIndex(index)

    def _bind(self):
        for name in ("heroList", "date_preset"):
            combo = getattr(self.filters, name, None)
            if combo is not None:
                combo.currentIndexChanged.connect(lambda _index: self._timer.start(0))
        for name in ("cbSites", "cbGames", "cbLimits", "cbTourneyCat", "cbTourneyBuyin"):
            for box in getattr(self.filters, name, {}).values():
                box.toggled.connect(lambda _checked: self._timer.start(0))
        self._sync()

    def _sync(self):
        for control, name in ((self.player, "heroList"), (self.period, "date_preset")):
            source = getattr(self.filters, name, None)
            with QSignalBlocker(control):
                control.clear()
                if source is not None:
                    for index in range(source.count()):
                        control.addItem(source.itemIcon(index), source.itemText(index), source.itemData(index))
                    control.setCurrentIndex(source.currentIndex())
            control.setEnabled(source is not None and source.count() > 0)
        for button in (self.rooms, self.games, self.stakes):
            boxes = getattr(self.filters, button.property("criterion"), {})
            selected = sum(box.isChecked() for box in boxes.values())
            button.setText(f"{button.property('label')} · {selected}/{len(boxes)}")
            button.setEnabled(bool(boxes))

    def _apply(self):
        button = getattr(self.filters, f"Button{self.filters.apply_button}", None)
        if button is not None and button.isEnabled():
            button.click()

    def set_modern(self, modern):
        if modern and self._before_collapsed is None:
            self._before_collapsed = self.collapse.collapsed
            self.collapse.set_collapsed(True, remember=False)
        elif not modern and self._before_collapsed is not None:
            self.collapse.set_collapsed(self._before_collapsed, remember=False)
            self._before_collapsed = None
        self.setVisible(modern)

    def _arrange(self, columns):
        if columns == self._columns:
            return
        self._columns = columns
        for index, control in enumerate(self.controls):
            self.grid.removeWidget(control)
            self.grid.addWidget(control, index // columns, index % columns)
        for index in range(7):
            self.grid.setColumnStretch(index, int(index < columns))

    def resizeEvent(self, event):  # noqa: N802
        super().resizeEvent(event)
        width = event.size().width()
        self._arrange(7 if width >= 1250 else 4 if width >= 850 else 3 if width >= 540 else 2)

    def minimumSizeHint(self):  # noqa: N802
        return QSize(0, super().minimumSizeHint().height())
