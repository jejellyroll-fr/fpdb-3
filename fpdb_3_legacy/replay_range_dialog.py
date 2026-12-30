"""Nonmodal, read-only replay analysis of an explicitly entered opponent range."""

from __future__ import annotations

from dataclasses import replace
from decimal import Decimal, DecimalException

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QDialog,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QTableWidget,
    QVBoxLayout,
)

from fpdb_3_legacy.equity import WeightedPocket
from fpdb_3_legacy.equity_async import EquitySubmission
from fpdb_3_legacy.i18n import gettext as _
from fpdb_3_legacy.localized_formats import format_number
from fpdb_3_legacy.replay_blockers import BlockerEffects, blocker_effects
from fpdb_3_legacy.replay_weighted_equity import (
    AsyncReplayRange,
    ReplayRangeRequest,
    ReplayRangeResult,
    _board,
    _game_size,
    _validate_context,
)


def parse_range(text: str, pocket_size: int = 2) -> tuple[WeightedPocket, ...]:
    """Read one concrete pocket and its relative weight per line."""
    entries = []
    for line in text.splitlines():
        if not line.strip():
            continue
        parts = line.split()
        if len(parts) != pocket_size + 1:
            raise ValueError("Invalid pocket or weight")
        try:
            weight = Decimal(parts[-1])
        except DecimalException:
            raise ValueError("Invalid pocket or weight") from None
        entries.append(WeightedPocket(tuple(parts[:-1]), weight))
    if not entries:
        raise ValueError("Invalid pocket or weight")
    return tuple(entries)


def _result_message(reason: str) -> str:
    """Translate messages returned by the shared equity engine as well as replay errors."""
    messages = {
        "Range weights must be finite and positive": _("Range weights must be finite and positive"),
        "Weighted range pockets must be concrete": _("Weighted range pockets must be concrete"),
        "holdem requires exactly 2 cards in every range pocket": _("Each range pocket must contain two cards"),
        "A known card cannot occur more than once": _("A known card cannot occur more than once"),
        "pypoker-eval is not installed or its native extension cannot be loaded":
            _("The poker equity engine is unavailable"),
    }
    return messages.get(reason, _(reason))


class ReplayRangeDialog(QDialog):  # pylint: disable=too-many-instance-attributes  # dialog controls and worker
    """Keep assumed pockets separate from the recorded showdown in the Replayer."""

    result_ready = Signal(int, object)

    def __init__(self, request: ReplayRangeRequest, parent=None, *, analysis: AsyncReplayRange | None = None):
        super().__init__(parent)
        self.request = request
        self.analysis = analysis or AsyncReplayRange()
        self._finished = False
        self._blocker_effects: BlockerEffects | None = None
        self.setWindowTitle(_("Weighted range equity"))
        self.resize(540, 520)
        layout = QVBoxLayout(self)
        self.frame_label = QLabel()
        self.frame_label.setWordWrap(True)
        board = " ".join(card for _, cards in request.context.board for card in cards)
        self.frame_label.setText(
            _("Hero: %(hero)s · Board: %(board)s") % {"hero": " ".join(request.hero_cards), "board": board or "—"}
        )
        layout.addWidget(self.frame_label)
        pocket_size = _game_size(request.game)
        self.range_input = self._range_editor(pocket_size)
        layout.addWidget(self.range_input)
        layout.addWidget(QLabel(
            _("Assumed range · two cards and weight per line") if pocket_size == 2
            else _("Assumed range · four cards and weight per line")
        ))
        form = QFormLayout()
        self.rake_input = QLineEdit()
        self.rake_input.setPlaceholderText(_("Unknown"))
        form.addRow(_("Rake in cents"), self.rake_input)
        layout.addLayout(form)
        actions = QHBoxLayout()
        self.calculate_button = QPushButton(_("Calculate equity"))
        self.calculate_button.clicked.connect(self.calculate)
        actions.addWidget(self.calculate_button)
        actions.addStretch()
        layout.addLayout(actions)
        self.summary = QLabel(_("Enter an explicit range to calculate equity."))
        self.summary.setWordWrap(True)
        self.summary.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.summary)
        self.blocker_summary = QLabel()
        self.blocker_summary.setWordWrap(True)
        self.blocker_summary.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.blocker_summary)
        self.combinations = QTableWidget(0, 3)
        self.combinations.setHorizontalHeaderLabels([_("Cards"), _("Status"), _("Weight")])
        self.combinations.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.combinations.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.combinations.horizontalHeader().setStretchLastSection(True)
        layout.addWidget(self.combinations, 1)
        self.close_button = QPushButton(_("Close"))
        self.close_button.clicked.connect(self.reject)
        layout.addWidget(self.close_button)
        self.result_ready.connect(self._display_result)
        self.range_input.textChanged.connect(self._edited)
        self.rake_input.textChanged.connect(self._edited)

    @staticmethod
    def _range_editor(pocket_size: int) -> QPlainTextEdit:
        editor = QPlainTextEdit()
        editor.setPlaceholderText(
            "As Kd 1\nQh Qc 0.5" if pocket_size == 2 else "As Kd Qh Jc 1\n2h 3h 4c 5c 0.5"
        )
        editor.setAccessibleName(_("Assumed opponent range"))
        editor.setMaximumHeight(100)
        return editor

    def _edited(self) -> None:
        self.analysis.invalidate()
        self._blocker_effects = None
        self.combinations.setRowCount(0)
        self.blocker_summary.clear()
        self.summary.setText(_("Enter an explicit range to calculate equity."))

    def calculate(self) -> None:
        self.analysis.invalidate()
        self._blocker_effects = None
        self.combinations.setRowCount(0)
        self.blocker_summary.clear()
        try:
            pockets = parse_range(self.range_input.toPlainText(), _game_size(self.request.game))
            text = self.rake_input.text().strip()
            rake = int(text) if text else None
            if rake is not None and rake < 0:
                raise ValueError
        except ValueError:
            self.summary.setText(
                _("Enter two cards and a nonnegative weight per line. Rake must be a nonnegative integer.")
                if _game_size(self.request.game) == 2
                else _("Enter four cards and a nonnegative weight per line. Rake must be a nonnegative integer.")
            )
            return
        request = replace(self.request, opponent_range=pockets, rake_cents=rake)
        try:
            _validate_context(request)
            effects = blocker_effects(
                pockets, request.hero_cards, _board(request.context), request.public_dead, game=request.game
            )
        except (ValueError, DecimalException):
            self.blocker_summary.setText(_("Card removal could not be calculated from the supplied cards and weights."))
        else:
            self._blocker_effects = effects
            if effects.baseline_weight:
                removed_share = format_number(100 * effects.removed_weight / effects.baseline_weight, 2)
                self.blocker_summary.setText(
                    _("After public and dead cards: %(base)s combinations. Hero removes %(removed)s "
                      "(%(share)s%% of baseline weight). Remaining: %(remaining)s.") % {
                        "base": len(effects.baseline), "removed": len(effects.removed),
                        "share": removed_share, "remaining": len(effects.remaining),
                    }
                )
            else:
                self.blocker_summary.setText(_("No combinations remain after removing public and dead cards."))
        self.summary.setText(_("Calculating…"))
        submission = self.analysis.submit(request, self._publish)
        if submission != EquitySubmission.QUEUED:
            self.summary.setText(_("The equity worker is unavailable. Try again."))

    def _publish(self, generation: int, result: ReplayRangeResult) -> None:
        # The worker may finish while the dialog is being deleted.
        try:
            self.result_ready.emit(generation, result)
        except RuntimeError:
            pass

    def _display_result(self, generation: int, result: ReplayRangeResult) -> None:
        if not self.analysis.is_current(generation):
            return
        if result.reason:
            self.summary.setText(_result_message(result.reason))
        else:
            if result.equity is None or result.pot_cents is None or result.call_cents is None:
                self.summary.setText(_("The pot or big blind is unknown"))
                return
            def percent(value: Decimal) -> str:
                return format_number(value * 100, 2) + "%"

            def bb(value: int | Decimal) -> str:
                return format_number(Decimal(value) / self.request.big_blind_cents, 2) + " BB"

            lines = [
                _("Equity: %(value)s") % {"value": percent(result.equity)},
                _("Eligible pot: %(pot)s · Call: %(call)s") % {"pot": bb(result.pot_cents), "call": bb(result.call_cents)},
                _("Required equity: %(value)s") % {"value": percent(result.required_equity)
                                                     if result.required_equity is not None else _("Unknown")},
                _("Call EV vs fold: %(value)s") % {"value": format_number(result.call_ev_bb, 2) + " BB"}
                if result.call_ev_bb is not None else _(result.ev_unavailable or ""),
                _("Legal: %(legal)s · Blocked: %(blocked)s · Zero weight: %(zero)s") % {
                    "legal": len(result.legal), "blocked": result.blocked_combinations, "zero": len(result.zero_weight),
                },
                _("Model: %(model)s v%(version)s · Samples: %(samples)s · Method: %(method)s") % {
                    "model": result.model, "version": result.model_version, "samples": result.samples,
                    "method": _("Exhaustive") if result.exhaustive else _("Weighted simulation"),
                },
            ]
            self.summary.setText("\n".join(lines))
        rows = [(p, _("Legal (normalized)"), w) for p, w in zip(result.legal, result.normalized_weights, strict=True)]
        removed: dict[tuple[str, ...], tuple[str, ...]] = {r.pocket.cards: r.hero_cards for r in self._blocker_effects.removed} if self._blocker_effects else {}
        for pocket in result.blocked:
            cards = removed.get(pocket.cards)
            status = (_("Blocked by Hero: %(cards)s") % {"cards": " ".join(cards)}
                      if cards else _("Blocked by public/dead card (input weight)"))
            rows.append((pocket, status, pocket.weight))
        rows.extend((p, _("Zero weight (excluded)"), p.weight) for p in result.zero_weight)
        self.combinations.setRowCount(len(rows))
        from PySide6.QtWidgets import QTableWidgetItem

        for index, (pocket, status, weight) in enumerate(rows):
            values = (" ".join(pocket.cards), status, format_number(weight, 4))
            for column, value in enumerate(values):
                self.combinations.setItem(index, column, QTableWidgetItem(value))

    def done(self, result: int) -> None:
        if not self._finished:
            self._finished = True
            self.analysis.close()
        super().done(result)
