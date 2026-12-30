"""Post-session shared-history viewer for Research."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from .i18n import gettext as _
from .research_shared_history import (
    SHARED_FILTERS,
    SharedContext,
    SharedHand,
    SharedHistoryScope,
    SharedRate,
    hero_history,
    shared_context,
    shared_hand_page,
    shared_history,
)


def shared_view_filters(filters: Mapping[str, Any]) -> dict[str, Any]:
    """Keep the active public filters and refuse incompatible selections."""
    result = {}
    for key, value in filters.items():
        if value is None:
            continue
        if key in SHARED_FILTERS:
            result[key] = value
        elif key in {"game", "limit"}:
            expected = "holdem" if key == "game" else "nl"
            values = value if isinstance(value, (list, tuple, set)) else [value]
            if values and set(values) != {expected}:
                raise ValueError(_("Shared history requires cash NLHE filters."))
        elif key == "tournament" and value is False:
            continue
        else:
            raise ValueError(_("Remove the unsupported Research filter before opening shared history: {name}")
                             .format(name=key))
    return result


class SharedHistoryDialog(QDialog):  # pylint: disable=too-many-instance-attributes
    """Resolve a hand's seats, then read a selected pair on a worker."""

    def __init__(self, parent: Any, db: Any, filters: Mapping[str, Any], worker_factory: Callable[..., Any],  # noqa: PLR0915
                 retire_worker: Callable[[Any], None],
                 open_decision: Callable[[int, str, int, str | None], bool]) -> None:
        super().__init__(parent)
        self.setWindowTitle(_("Shared history · Reverse HUD"))
        self.resize(760, 510)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self._db = db
        self._filters = shared_view_filters(filters)
        self._worker_factory = worker_factory
        self._retire = retire_worker
        self._open_decision = open_decision
        self._worker: Any = None
        self._serial = 0
        self._context: SharedContext | None = None
        self._rows: tuple[SharedHand, ...] = ()
        self._scope: SharedHistoryScope | None = None
        self._after: tuple[Any, int] | None = None
        layout = QVBoxLayout(self)
        intro = QLabel(_("Local post-session estimate for cash NLHE. Choose a stored hand to set the cutoff and room. "
                         "The opponent's actual HUD and filters are unknown."))
        intro.setWordWrap(True)
        layout.addWidget(intro)
        if self._filters:
            applied = QLabel(_("Research filters: {filters}").format(filters=self._filters))
            applied.setWordWrap(True)
            layout.addWidget(applied)
        hand_row = QHBoxLayout()
        self.hand_edit = QLineEdit()
        self.hand_edit.setPlaceholderText(_("Database hand ID"))
        hand_row.addWidget(self.hand_edit)
        self.load_button = QPushButton(_("Load seats"))
        hand_row.addWidget(self.load_button)
        layout.addLayout(hand_row)
        form = QFormLayout()
        self.hero = QComboBox()
        self.opponent = QComboBox()
        self.sample_window = QComboBox()
        for label, count in ((_("All earlier shared hands"), None), (_("Last 100"), 100),
                             (_("Last 500"), 500), (_("Last 1,000"), 1000)):
            self.sample_window.addItem(label, count)
        form.addRow(_("Hero"), self.hero)
        form.addRow(_("Opponent"), self.opponent)
        form.addRow(_("Sample"), self.sample_window)
        layout.addLayout(form)
        self.verified = QCheckBox(_("I have verified these room identities are unambiguous"))
        layout.addWidget(self.verified)
        self.run_button = QPushButton(_("Show shared history"))
        layout.addWidget(self.run_button)
        self.summary = QLabel(_("No shared history loaded."))
        self.summary.setWordWrap(True)
        layout.addWidget(self.summary)
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels([_("Hand"), _("VPIP"), _("PFR"), _("First action")])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        layout.addWidget(self.table, 1)
        nav = QHBoxLayout()
        self.first = QPushButton(_("First page"))
        self.next = QPushButton(_("Next page"))
        self.open_button = QPushButton(_("Open selected action"))
        for button in (self.first, self.next, self.open_button):
            nav.addWidget(button)
        layout.addLayout(nav)
        self.load_button.clicked.connect(self._load)
        self.run_button.clicked.connect(self._run)
        self.first.clicked.connect(lambda: self._page(None))
        self.next.clicked.connect(self._next_page)
        self.open_button.clicked.connect(self._open)
        self.table.itemDoubleClicked.connect(lambda _item: self._open())
        self.table.itemSelectionChanged.connect(self._selection_changed)
        self.hand_edit.textChanged.connect(self._clear_context)
        for control in (self.hero, self.opponent, self.sample_window):
            control.currentIndexChanged.connect(self._clear_result)
        self.verified.toggled.connect(self._clear_result)
        self._controls()

    def _controls(self) -> None:
        busy = self._worker is not None
        self.load_button.setEnabled(not busy)
        self.hand_edit.setEnabled(not busy)
        for control in (self.hero, self.opponent, self.sample_window, self.verified):
            control.setEnabled(not busy and self._context is not None)
        valid = (self._context is not None and self.verified.isChecked()
                 and self.hero.currentData() != self.opponent.currentData())
        self.run_button.setEnabled(not busy and valid)
        self.first.setEnabled(not busy and self._scope is not None and self._after is not None)
        self.next.setEnabled(not busy and len(self._rows) == 100)
        self._selection_changed()

    def _selection_changed(self) -> None:
        row = self.table.currentRow()
        self.open_button.setEnabled(self._worker is None and 0 <= row < len(self._rows)
                                    and self._rows[row].first_action_no is not None)

    def _clear_result(self, *_args: Any) -> None:
        self._scope = None
        self._rows = ()
        self._after = None
        self.table.setRowCount(0)
        self.summary.setText(_("No shared history loaded."))
        self._controls()

    def _clear_context(self, *_args: Any) -> None:
        self._context = None
        self.verified.setChecked(False)
        self._clear_result()

    def _start(self, task: Callable[[Any], Any]) -> None:
        if self._worker is not None:
            return
        self._serial += 1
        # The browser owns the thread until it finishes, even if this dialog closes.
        worker = self._worker_factory(self._db, task, self._serial, self.parent())
        self._worker = worker
        worker.finished_ok.connect(self._done)
        worker.failed.connect(self._failed)
        worker.finished.connect(worker.deleteLater)
        self.summary.setText(_("Loading…"))
        self._controls()
        worker.start()

    def _load(self) -> None:
        try:
            hand_id = int(self.hand_edit.text())
            if hand_id < 1:
                raise ValueError
        except ValueError:
            self.summary.setText(_("Enter a positive database hand ID."))
            return
        self._clear_context()
        self._start(lambda db: ("context", shared_context(db, hand_id)))

    def _run(self) -> None:
        context = self._context
        if context is None or not self.verified.isChecked():
            return
        try:
            scope = SharedHistoryScope(self.hero.currentData(), self.opponent.currentData(), context.site_id,
                                       context.hand_id, context.cutoff, True, self.sample_window.currentData())
        except ValueError as exc:
            self.summary.setText(str(exc))
            return
        filters = self._filters
        self._start(lambda db: ("result", scope, shared_history(db, scope, filters), hero_history(db, scope, filters),
                                shared_hand_page(db, scope, filters)))

    def _page(self, after: tuple[Any, int] | None) -> None:
        scope, filters = self._scope, self._filters
        if scope is not None:
            self._start(lambda db: ("page", after, shared_hand_page(db, scope, filters, after=after)))

    def _next_page(self) -> None:
        if self._rows:
            last = self._rows[-1]
            self._page((last.start_time, last.hand_id))

    def _done(self, result: Any, serial: int) -> None:
        if serial != self._serial:
            return
        self._worker = None
        kind = result[0]
        if kind == "context":
            self._context = result[1]
            for combo in (self.hero, self.opponent):
                combo.blockSignals(True)
                combo.clear()
                for seat in self._context.seats:
                    combo.addItem(seat.name, seat.player_id)
                combo.blockSignals(False)
            if self.opponent.count() > 1:
                self.opponent.setCurrentIndex(1)
            self.summary.setText(_("{site} · cutoff {time}").format(site=self._context.site_name,
                                 time=self._context.cutoff.isoformat(sep=" ")))
        elif kind == "result":
            _kind, self._scope, stats, hero_stats, rows = result
            def rate(value: SharedRate) -> str:
                return (f"{100 * value.rate:.1f}% ({value.events}/{value.opportunities})"
                        if value.rate is not None else _("Unavailable"))
            warning = _(" · Small sample") if stats.shared_hands < 20 else ""
            self.summary.setText(_("{hands} shared hands · VPIP {vpip} · PFR {pfr} · Unknown {v}/{p}{warning}")
                                 .format(hands=stats.shared_hands, vpip=rate(stats.vpip), pfr=rate(stats.pfr),
                                         v=stats.vpip_unknown, p=stats.pfr_unknown, warning=warning))
            self.summary.setText(self.summary.text() + "\n" +
                                 _("Hero room sample, same filters and own window ({hands} hands) · VPIP {vpip} · PFR {pfr}").format(
                                     hands=hero_stats.shared_hands, vpip=rate(hero_stats.vpip),
                                     pfr=rate(hero_stats.pfr)))
            self._fill(rows, None)
        else:
            _kind, after, rows = result
            self._fill(rows, after)
        self._controls()

    def _fill(self, rows: tuple[SharedHand, ...], after: tuple[Any, int] | None) -> None:
        self._rows, self._after = rows, after
        self.table.setRowCount(len(rows))
        for index, row in enumerate(rows):
            def label(chance: bool | None, event: bool | None) -> str:
                return _("Unknown") if chance is None or (chance and event is None) else (
                    _("Yes") if chance and event else _("No") if chance else _("No opportunity"))
            values = (row.hand_id, label(row.vpip_opportunity, row.vpip),
                      label(row.pfr_opportunity, row.pfr), row.first_action_no or "—")
            for column, value in enumerate(values):
                self.table.setItem(index, column, QTableWidgetItem(str(value)))
        self.table.resizeColumnsToContents()

    def _failed(self, message: str, serial: int) -> None:
        if serial == self._serial:
            self._worker = None
            self.summary.setText(message)
            self._controls()

    def _open(self) -> None:
        index = self.table.currentRow()
        if self._scope and 0 <= index < len(self._rows):
            row = self._rows[index]
            if row.first_action_no is not None:
                name = self.hero.currentText()
                if not self._open_decision(row.hand_id, name, row.first_action_no, row.first_action_type):
                    self.summary.setText(_("The saved action could not be verified. Reload the report."))

    def done(self, result: int) -> None:
        self._serial += 1
        if self._worker is not None:
            self._retire(self._worker)
            self._worker = None
        super().done(result)
