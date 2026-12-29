"""Copy or save a hand in a readable, shareable form.

The Hand Viewer and the Replayer both offer the same share actions; this
module holds them so the two screens cannot drift apart. The rendering itself
lives in :mod:`fpdb_3_legacy.hand_share` and has no Qt dependency.

#1118 adds the decision export to the same dialog: the selected step (passed
explicitly by the Replayer's ``share_clicked``, chosen from a combo where
there is no active slider, as in the Hand Viewer) is exported through the
#1113 prefix, the #1111 allowlist view, the #1119 forum copy and the #1117
anonymous PNG -- always from the sanitized scene, never from the raw hand.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any

from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap, QStandardItemModel
from PySide6.QtWidgets import (
    QApplication,
    QBoxLayout,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QProgressDialog,
    QPushButton,
    QScrollArea,
    QStyle,
    QStyleOptionComboBox,
    QStylePainter,
    QVBoxLayout,
    QWidget,
)

from fpdb_3_legacy.hand_share import ShareOptions, big_blind, render_hand, supports_bb_amounts
from fpdb_3_legacy.i18n import N_
from fpdb_3_legacy.i18n import gettext as _
from fpdb_3_legacy.loggingFpdb import get_logger
from fpdb_3_legacy.replay_context import ReplayContexts
from fpdb_3_legacy.replay_forum import ForumRefused, forum_copy
from fpdb_3_legacy.replay_labels import street_label
from fpdb_3_legacy.replay_prefix import PrefixRefused, decision_cutoff, prefix_view
from fpdb_3_legacy.replay_share import ExportOptions, ExportRefused

# replay_render and replay_png import GuiReplayer, which imports this module:
# importing them here would be circular, so they are imported lazily inside the
# methods that use them (the GuiReplayer._build_replay_model precedent). The
# TYPE_CHECKING import only feeds the annotations.
if TYPE_CHECKING:
    from fpdb_3_legacy.replay_png import SpotPng

log = get_logger("hand_share_dialog")

_FORMAT_CHOICES = (
    ("text", N_("Plain text")),
    ("markdown", N_("Markdown")),
    ("bbcode", N_("Forum (BBCode)")),
)
_ANONYMIZE_CHOICES = (
    ("all", N_("Hide every name (Hero, Villain 1 ...)")),
    ("opponents", N_("Keep my name, hide opponents")),
    ("none", N_("Keep every name")),
)
_AMOUNT_CHOICES = (
    ("native", N_("Money / chips")),
    ("bb", N_("Big blinds")),
)
_EXTENSIONS = {"text": "txt", "markdown": "md", "bbcode": "txt"}
_METADATA = (
    ("site", N_("Site")),
    ("table", N_("Table name")),
    ("hand_id", N_("Hand number")),
    ("timestamp", N_("Date and time")),
    ("stacks", N_("Stacks")),
    ("results", N_("Showdown and results")),
    ("rake", N_("Rake")),
    ("cashout", N_("EV cashout")),
)

#: The compact decision preview: logical size of the rendered spot image and
#: the box the preview label scales it into (logical pixels, HiDPI-crisp via
#: the device pixel ratio).
_PREVIEW_BOX_WIDTH = 320
_PREVIEW_BOX_HEIGHT = 200


class _ElidedComboBox(QComboBox):
    """Keep long selected labels readable in a narrow dialog."""

    def __init__(self) -> None:
        super().__init__()
        self.currentTextChanged.connect(self.setToolTip)

    def paintEvent(self, _event) -> None:  # noqa: N802  # pylint: disable=invalid-name
        option = QStyleOptionComboBox()
        self.initStyleOption(option)
        field = self.style().subControlRect(
            QStyle.ComplexControl.CC_ComboBox, option, QStyle.SubControl.SC_ComboBoxEditField, self
        )
        option.currentText = self.fontMetrics().elidedText(
            option.currentText, Qt.TextElideMode.ElideRight, max(0, field.width() - 4)
        )
        painter = QStylePainter(self)
        painter.drawComplexControl(QStyle.ComplexControl.CC_ComboBox, option)
        painter.drawControl(QStyle.ControlElement.CE_ComboBoxLabel, option)
        painter.end()


def copy_rendered(hand: Any, parent: QWidget | None = None, **options: Any) -> bool:
    """Render *hand* and put it on the clipboard; report failures to the user."""
    try:
        text = render_hand(hand, **options)
    except Exception as exc:  # noqa: BLE001 - any failure is shown, never swallowed by the Qt slot.
        log.exception("Could not render hand for sharing")
        QMessageBox.warning(parent, _("Share hand"), _("This hand could not be rendered:\n%s") % exc)
        return False
    QApplication.clipboard().setText(text)
    return True


def add_share_actions(menu: QMenu, hand: Any, parent: QWidget | None = None) -> None:
    """Append the quick copy entries and the share dialog to *menu*."""
    menu.addAction(_("Copy as text")).triggered.connect(lambda: copy_rendered(hand, parent, format="text"))
    menu.addAction(_("Copy as Markdown")).triggered.connect(lambda: copy_rendered(hand, parent, format="markdown"))
    bb_action = menu.addAction(_("Copy as Markdown in BB"))
    bb_action.triggered.connect(lambda: copy_rendered(hand, parent, format="markdown", amounts="bb"))
    bb_action.setEnabled(supports_bb_amounts(hand))
    menu.addAction(_("Share...")).triggered.connect(lambda: HandShareDialog(hand, parent).exec())


class HandShareDialog(QDialog):  # pylint: disable=too-many-instance-attributes  # Qt dialog: one attribute per widget
    """Pick a format, what to hide, and copy or save the result.

    #1118 adds the decision export below the whole-hand preview: the selected
    step (passed explicitly by the Replayer, chosen from the combo where no
    slider exists) renders as a compact anonymous PNG preview plus a forum
    copy, each clearly labelled as included or unavailable with its reason.
    """

    def __init__(
        self,
        hand: Any,
        parent: QWidget | None = None,
        hero: str | None = None,
        *,
        model: Any = None,
        frame_index: int | None = None,
    ) -> None:
        super().__init__(parent)
        self.hand = hand
        self.hero = hero
        self.setWindowTitle(_("Share hand"))
        self.resize(720, 640)

        self.format_combo = self._combo(_FORMAT_CHOICES)
        self.anonymize_combo = self._combo(_ANONYMIZE_CHOICES)
        self.amounts_combo = self._combo(_AMOUNT_CHOICES)
        if not supports_bb_amounts(hand):
            combo_model = self.amounts_combo.model()
            if isinstance(combo_model, QStandardItemModel):
                combo_model.item(1).setEnabled(False)
            self.amounts_combo.setToolTip(_("This game has no big blind to count in."))

        form = QFormLayout()
        form.addRow(_("Format"), self.format_combo)
        form.addRow(_("Names"), self.anonymize_combo)
        form.addRow(_("Amounts"), self.amounts_combo)

        defaults = ShareOptions()
        self.checks: dict[str, QCheckBox] = {}
        details = QGroupBox(_("Include"))
        grid = self._details_grid = QGridLayout(details)
        self._details_single_column = False
        for index, (key, label) in enumerate(_METADATA):
            check = QCheckBox(_(label))
            check.setChecked(bool(getattr(defaults, key)))
            check.toggled.connect(self.refresh)
            self.checks[key] = check
            grid.addWidget(check, index // 2, index % 2)

        self.preview = QPlainTextEdit()
        self.preview.setReadOnly(True)
        self.preview.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.preview.setMaximumHeight(140)
        self.preview.setAccessibleName(_("Export preview"))

        # -- the decision export (#1118) ------------------------------------------------------
        self._build_decision_ui(model)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.button(QDialogButtonBox.StandardButton.Close).setText(_("Close"))
        copy_button = buttons.addButton(_("Copy"), QDialogButtonBox.ButtonRole.ActionRole)
        save_button = buttons.addButton(_("Save..."), QDialogButtonBox.ButtonRole.ActionRole)
        copy_button.clicked.connect(self.copy)
        save_button.clicked.connect(self.save)
        buttons.rejected.connect(self.reject)
        self._tab_widgets = [
            self.format_combo,
            self.anonymize_combo,
            self.amounts_combo,
            *self.checks.values(),
            self.preview,
            self.step_combo,
            self.hero_cards_check,
            self.copy_decision_button,
            self.save_png_button,
            self.save_gif_button,
            copy_button,
            save_button,
            buttons.button(QDialogButtonBox.StandardButton.Close),
        ]

        self._top_layout = QHBoxLayout()
        self._top_layout.addLayout(form)
        self._top_layout.addWidget(details)
        self._build_scrollable_content(buttons)
        self._update_compact_layout(self.width())

        for combo in (self.format_combo, self.anonymize_combo, self.amounts_combo):
            combo.currentIndexChanged.connect(self.refresh)
        self.refresh()
        self._populate_steps(frame_index)
        self._refresh_decision()

    def _build_scrollable_content(self, buttons: QDialogButtonBox) -> None:
        """Keep all controls reachable when the dialog is shorter than its contents."""
        self.preview.setTabChangesFocus(True)
        content = QWidget()
        content_layout = QVBoxLayout(content)
        content_layout.setContentsMargins(0, 0, 0, 0)
        content_layout.addLayout(self._top_layout)
        content_layout.addWidget(self.preview, 1)
        content_layout.addWidget(self.decision_group)
        self._scroll = QScrollArea()
        self._scroll.setWidgetResizable(True)
        self._scroll.setWidget(content)
        app = QApplication.instance()
        if isinstance(app, QApplication):
            app.focusChanged.connect(self._reveal_focus)
        layout = QVBoxLayout(self)
        layout.addWidget(self._scroll, 1)
        layout.addWidget(buttons)

    def _reveal_focus(self, _previous: QWidget | None, current: QWidget | None) -> None:
        """Scroll focused controls into view during keyboard navigation."""
        content = self._scroll.widget()
        if current is not None and content is not None and content.isAncestorOf(current):
            self._scroll.ensureWidgetVisible(current, 12, 12)

    def focusNextPrevChild(self, forward: bool) -> bool:  # noqa: N802  # pylint: disable=invalid-name
        """Include dialog controls even when macOS limits the default Tab chain."""
        if not hasattr(self, "_tab_widgets"):
            return super().focusNextPrevChild(forward)
        widgets = [widget for widget in self._tab_widgets if widget.isEnabled() and widget.isVisibleTo(self)]
        if not widgets:
            return super().focusNextPrevChild(forward)
        current = self.focusWidget()
        index = widgets.index(current) if current in widgets else (-1 if forward else 0)
        target = widgets[(index + (1 if forward else -1)) % len(widgets)]
        reason = Qt.FocusReason.TabFocusReason if forward else Qt.FocusReason.BacktabFocusReason
        target.setFocus(reason)
        return True

    @staticmethod
    def _combo(choices: tuple[tuple[str, str], ...]) -> QComboBox:
        combo = _ElidedComboBox()
        combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        combo.setMinimumContentsLength(12)
        for value, label in choices:
            combo.addItem(_(label), value)
        return combo

    def _update_compact_layout(self, width: int) -> None:
        """Stack the controls on narrow screens while keeping the preview reachable."""
        direction = QBoxLayout.Direction.TopToBottom if width < 720 else QBoxLayout.Direction.LeftToRight
        self._top_layout.setDirection(direction)
        self._decision_body.setDirection(direction)
        single_column = width < 400
        if single_column != self._details_single_column:
            for index, (key, _label) in enumerate(_METADATA):
                check = self.checks[key]
                self._details_grid.removeWidget(check)
                self._details_grid.addWidget(
                    check, index if single_column else index // 2, 0 if single_column else index % 2
                )
            self._details_single_column = single_column
        preview_width = min(_PREVIEW_BOX_WIDTH, max(160, width - 80))
        preview_height = round(preview_width * _PREVIEW_BOX_HEIGHT / _PREVIEW_BOX_WIDTH)
        if self.image_label.width() != preview_width:
            self.image_label.setFixedSize(preview_width, preview_height)
            if self._png is not None:
                self._set_preview_image(self._png)

    def resizeEvent(self, event) -> None:  # noqa: N802  # pylint: disable=invalid-name
        super().resizeEvent(event)
        if hasattr(self, "_decision_body") and hasattr(self, "_top_layout"):
            self._update_compact_layout(event.size().width())

    # -- the decision export (#1118) -----------------------------------------------------------

    def _build_decision_ui(self, model: Any) -> None:
        """Build the decision-export section and wire its signals.

        Kept out of ``__init__`` so the constructor stays under the statement
        limit: the section is one cohesive widget tree built in one place.
        """
        self._model_error = ""
        self._model = model if model is not None else self._build_model()
        self._contexts: ReplayContexts | None = None
        self._forum: Any = None
        self._png: SpotPng | None = None
        self.decision_group = QGroupBox(_("Decision export"))
        self.step_combo = _ElidedComboBox()
        self.hero_cards_check = QCheckBox(_("Show my cards"))
        self.hero_cards_check.setChecked(True)
        self.image_label = QLabel()
        self.image_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.image_label.setFixedSize(_PREVIEW_BOX_WIDTH, _PREVIEW_BOX_HEIGHT)
        self.decision_status = QLabel()
        self.decision_status.setWordWrap(True)
        self.copy_decision_button = QPushButton(_("Copy decision"))
        self.save_png_button = QPushButton(_("Save PNG..."))
        self.save_gif_button = QPushButton(_("Save GIF..."))

        step_row = QHBoxLayout()
        step_row.addWidget(QLabel(_("Step")))
        step_row.addWidget(self.step_combo, 1)
        decision_buttons = QVBoxLayout()
        decision_buttons.addWidget(self.decision_status, 1)
        decision_buttons.addWidget(self.copy_decision_button)
        decision_buttons.addWidget(self.save_png_button)
        decision_buttons.addWidget(self.save_gif_button)
        self._decision_body = QHBoxLayout()
        self._decision_body.addWidget(self.image_label)
        self._decision_body.addLayout(decision_buttons, 1)
        decision_layout = QVBoxLayout(self.decision_group)
        decision_layout.addLayout(step_row)
        decision_layout.addWidget(self.hero_cards_check)
        decision_layout.addLayout(self._decision_body)

        self.format_combo.currentIndexChanged.connect(self._refresh_decision)
        self.amounts_combo.currentIndexChanged.connect(self._refresh_decision)
        self.step_combo.currentIndexChanged.connect(self._refresh_decision)
        self.hero_cards_check.toggled.connect(self._refresh_decision)
        self.copy_decision_button.clicked.connect(self.copy_decision)
        self.save_png_button.clicked.connect(self.save_png)
        self.save_gif_button.clicked.connect(self.save_gif)

    def _build_model(self) -> Any:
        """The replay model for the step combo when the caller did not pass one.

        The Hand Viewer has no active slider, so the dialog builds the model
        itself (the same Qt-free preparation the Replayer delegates to).
        Imported lazily: replay_render imports GuiReplayer, which imports this
        module -- a top-level import would be circular.
        """
        from fpdb_3_legacy.replay_render import build_replay_model

        try:
            return build_replay_model(self.hand, info="")
        except Exception as exc:  # noqa: BLE001 - the decision section reports the failure
            log.exception("Could not build the replay model for the decision export")
            self._model_error = str(exc)
            return None

    def _contexts_once(self) -> ReplayContexts | None:
        if self._contexts is not None or self._model is None:
            return self._contexts
        try:
            self._contexts = ReplayContexts(self.hand, self._model.states, self._model.steps)
        except Exception as exc:  # noqa: BLE001 - reported in the status label
            log.exception("Could not build the replay contexts for the decision export")
            self._model_error = str(exc)
        return self._contexts

    def _populate_steps(self, frame_index: int | None) -> None:
        """Fill the step combo with every frame, mirroring the Replayer's slider."""
        self.step_combo.blockSignals(True)
        self.step_combo.clear()
        contexts = self._contexts_once()
        total = len(self._model.states) if self._model is not None else 0
        if contexts is not None:
            step_label = _("Step").lower()
            for context in contexts.all():
                # A transition frame can still show the previous street while
                # the next decision belongs to the newly dealt street.
                street = (context.next_action.street if context.next_action is not None else context.street) or "START"
                title = street_label(street)
                self.step_combo.addItem(
                    f"{title} · {step_label} {context.frame_index + 1}/{total}", context.frame_index
                )
        self.step_combo.blockSignals(False)
        if self.step_combo.count() == 0:
            return
        selected = 0
        if frame_index is not None:
            index = self.step_combo.findData(frame_index)
            if index >= 0:
                selected = index
        self.step_combo.setCurrentIndex(selected)

    def _selected_frame(self) -> int | None:
        data = self.step_combo.currentData()
        return int(data) if data is not None else None

    def _refresh_decision(self) -> None:
        """Re-render the decision export for the selected step and label it."""
        # Lazy imports: replay_png and replay_render import GuiReplayer, which
        # imports this module -- a top-level import would be circular.
        from fpdb_3_legacy.replay_png import PngOptions, PngRefused, render_spot_png
        from fpdb_3_legacy.replay_render import RenderError

        self._forum = None
        self._png = None
        self.image_label.clear()
        frame_index = self._selected_frame()
        contexts = self._contexts_once()
        if self._model is None or contexts is None:
            reason = self._model_error or "replay model unavailable"
            self._decision_unavailable(_("Decision export not included: %s") % reason)
            return
        if frame_index is None:
            self._decision_unavailable(_("This hand has no replay steps to export."))
            return
        context = contexts.at(frame_index)
        if context is None or context.next_action is None:
            self._decision_unavailable(_("This step waits for no action: there is no decision to export."))
            return
        export_options = ExportOptions(hero_cards=self.hero_cards_check.isChecked())
        try:
            cutoff = decision_cutoff(self.hand, self._model.states, self._model.steps, frame_index)
            # The Replayer resolves the hero from the configuration for legacy
            # hands whose hand.hero is empty; both decision renderers must see
            # that resolved hero, exactly like the whole-hand preview does.
            view = prefix_view(self.hand, cutoff, export_options, hero=self.hero)
            self._forum = forum_copy(view)
            self._png = render_spot_png(
                self.hand,
                cutoff,
                # Render once at export resolution. The preview scales this
                # same image down, while Save PNG keeps all of its pixels.
                PngOptions(amounts=str(self.amounts_combo.currentData())),
                export_options,
                hero=self.hero,
            )
        except (PrefixRefused, ExportRefused, PngRefused, RenderError, ForumRefused) as exc:
            log.info("Decision export refused for frame %s: %s", frame_index, exc)
            reasons = getattr(exc, "reasons", None) or [str(exc)]
            self._decision_unavailable(_("Decision export not included: %s") % "; ".join(str(r) for r in reasons))
            return
        except Exception as exc:  # noqa: BLE001 - the status label shows it, never a blank panel
            log.exception("Could not render the decision export")
            self._decision_unavailable(_("Decision export not included: %s") % exc)
            return
        self._show_decision(self._png)

    def _decision_unavailable(self, message: str) -> None:
        """Label why the decision result is NOT included and disable its actions."""
        self.decision_status.setText(message)
        self.copy_decision_button.setEnabled(False)
        self.save_png_button.setEnabled(False)
        self.save_gif_button.setEnabled(False)

    def _show_decision(self, png: SpotPng) -> None:
        """Show the rendered decision image and label exactly what is included."""
        self._set_preview_image(png)
        self.decision_status.setText(
            _("Decision export included: anonymous PNG %d×%d, forum copy in %s.")
            % (png.image.width(), png.image.height(), self.format_combo.currentText())
        )
        self.copy_decision_button.setEnabled(True)
        self.save_png_button.setEnabled(True)
        gif_message = self._gif_unavailable_message()
        self.save_gif_button.setEnabled(not gif_message)
        self.save_gif_button.setToolTip(gif_message)
        if gif_message:
            self.decision_status.setText(f"{self.decision_status.text()} {gif_message}")

    @staticmethod
    def _gif_unavailable_message() -> str:
        # Import lazily because replay_gif imports the shared replay renderer.
        from fpdb_3_legacy.replay_gif import GifEncoderUnavailable, _load_pillow

        try:
            _load_pillow()
        except GifEncoderUnavailable as exc:
            log.debug("GIF encoder unavailable (%s)", exc.kind, exc_info=True)
            if exc.kind == "missing":
                return _("GIF export requires Pillow. From a source checkout, install the replay-gif extra. "
                         "For a packaged app, reinstall the matching distribution.")
            if exc.kind == "plugin":
                return _("The Pillow GIF plugin could not be loaded. Reinstall Pillow or the packaged app.")
            return _("The Pillow native image module could not be loaded. Reinstall Pillow or the packaged app.")
        return ""

    def _set_preview_image(self, png: SpotPng) -> None:
        """Fit the same export pixels to the available preview space."""
        # Scale in the label's own device pixels (capped like the render DPR) so
        # the preview stays crisp and box-sized on HiDPI screens; QLabel resets a
        # pixmap's ratio to the label's own, so the two must agree.
        label_dpr = min(2.0, max(1.0, float(self.image_label.devicePixelRatioF()) or 1.0))
        pixmap = QPixmap.fromImage(png.image)
        scaled = pixmap.scaled(
            int(self.image_label.width() * label_dpr),
            int(self.image_label.height() * label_dpr),
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        scaled.setDevicePixelRatio(label_dpr)
        self.image_label.setPixmap(scaled)

    def copy_decision(self) -> None:
        """Copy the forum copy of the selected step, in the chosen format."""
        if self._forum is None:
            return
        QApplication.clipboard().setText(self._forum.for_format(self.format_combo.currentData()))

    def save_png(self) -> None:
        """Save the anonymous decision image where the user chooses."""
        if self._png is None:
            return
        path, _selected = QFileDialog.getSaveFileName(
            self,
            _("Save decision image"),
            self._png.filename,
            "*.png",
        )
        if not path:
            return
        # Imported lazily: replay_png imports GuiReplayer, which imports this
        # module -- a top-level import would be circular.
        from fpdb_3_legacy.replay_png import PngRefused

        try:
            written = self._png.save_to(path)
        except (PngRefused, OSError) as exc:
            QMessageBox.warning(self, _("Share hand"), _("Could not save the image:\n%s") % exc)
            return
        self.decision_status.setText(_("Saved the decision image to %s") % written)

    def save_gif(self) -> None:  # noqa: C901 - includes export preflight and cancellation handling
        """Export the selected decision's public prefix as a bounded GIF."""
        frame_index = self._selected_frame()
        if self._model is None or frame_index is None:
            return
        gif_message = self._gif_unavailable_message()
        if gif_message:
            QMessageBox.warning(self, _("Share hand"), gif_message)
            return
        path, _selected = QFileDialog.getSaveFileName(
            self,
            _("Save decision animation"),
            "replay.gif",
            "*.gif",
        )
        if not path:
            return
        target = Path(path)
        if target.suffix.lower() != ".gif":
            target = target.with_suffix(".gif")

        # Build a fresh anonymous hand from the same cutoff as the preview.
        # The GIF renderer can only see actions up to this decision, so future
        # actions, hole cards and private identifiers never enter the frames.
        from fpdb_3_legacy.replay_gif import GifCancelled, GifExportError, GifOptions, export_gif
        from fpdb_3_legacy.replay_png import PngRefused, build_spot_hand

        try:
            cutoff = decision_cutoff(self.hand, self._model.states, self._model.steps, frame_index)
            safe_hand = build_spot_hand(
                self.hand,
                cutoff,
                ExportOptions(hero_cards=self.hero_cards_check.isChecked()),
                hero=self.hero,
            )
        except (PrefixRefused, ExportRefused, PngRefused) as exc:
            self._decision_unavailable(_("Decision export not included: %s") % exc)
            return

        progress = QProgressDialog(_("Rendering decision animation..."), _("Cancel"), 0, 0, self)
        progress.setWindowModality(Qt.WindowModality.WindowModal)
        progress.setAutoClose(False)
        progress.setAutoReset(False)
        progress.setMinimumDuration(0)
        progress.show()

        def update_progress(completed: int, total: int) -> None:
            progress.setMaximum(total)
            progress.setValue(completed)
            QApplication.processEvents()

        def cancelled() -> bool:
            QApplication.processEvents()
            return progress.wasCanceled()

        try:
            result = export_gif(
                safe_hand,
                GifOptions(
                    hero_name=str(safe_hand.hero),
                    hero_cards_visible=self.hero_cards_check.isChecked(),
                    open_streets=(cutoff.street,),
                    header_info=self._png.header.split(" · ", 1)[0] if self._png is not None else None,
                    final_header_info=self._png.header if self._png is not None else None,
                    big_blind=big_blind(safe_hand)
                    if self.amounts_combo.currentData() == "bb" and supports_bb_amounts(safe_hand)
                    else None,
                    sample_to_fit=True,
                ),
                directory=target.parent,
                filename=target.name,
                progress=update_progress,
                cancel=cancelled,
            )
        except GifCancelled:
            self.decision_status.setText(_("GIF export cancelled."))
            return
        except (GifExportError, OSError) as exc:
            QMessageBox.warning(self, _("Share hand"), _("Could not save the animation:\n%s") % exc)
            return
        finally:
            progress.close()
        if result.frame_count < result.source_frame_count:
            self.decision_status.setText(
                _("Saved %d of %d animation frames to %s")
                % (result.frame_count, result.source_frame_count, result.path)
            )
        else:
            self.decision_status.setText(_("Saved the decision animation to %s") % result.path)

    # -- the whole-hand share (#400), unchanged ------------------------------------------------

    def options(self) -> ShareOptions:
        return ShareOptions(
            format=self.format_combo.currentData(),
            anonymize=self.anonymize_combo.currentData(),
            amounts=self.amounts_combo.currentData(),
            hero=self.hero,
            **{key: check.isChecked() for key, check in self.checks.items()},
        )

    def rendered(self) -> str:
        return render_hand(self.hand, self.options())

    def refresh(self) -> None:
        try:
            self.preview.setPlainText(self.rendered())
        except Exception as exc:  # noqa: BLE001 - the preview says what went wrong instead of going blank.
            log.exception("Could not render hand preview")
            self.preview.setPlainText(_("This hand could not be rendered:\n%s") % exc)

    def copy(self) -> None:
        QApplication.clipboard().setText(self.preview.toPlainText())

    def save(self) -> None:
        extension = _EXTENSIONS[self.options().format]
        path, _selected = QFileDialog.getSaveFileName(
            self,
            _("Save hand"),
            f"hand.{extension}",
            f"*.{extension}",
        )
        if not path:
            return
        try:
            Path(path).write_text(self.preview.toPlainText(), encoding="utf-8")
        except OSError as exc:
            QMessageBox.warning(self, _("Share hand"), _("Could not save the hand:\n%s") % exc)
