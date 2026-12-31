"""Inline replay using FPDB's existing replay states and scene painter.

The list owns hand identity. The preview never follows an unselected current
index and never opens a database connection or a replayer window to draw.
The interaction follows vroomster PR #2, e8be6220.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from PySide6.QtCore import QEvent, QItemSelectionModel, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QKeyEvent, QPainter
from PySide6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QSizePolicy,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from fpdb_3_legacy import Deck, appearance_settings, deck_preferences, replay_skin_preferences
from fpdb_3_legacy.GuiReplayer import FELT_INSET_X, FELT_INSET_Y, build_replay_layout, order_players_clockwise
from fpdb_3_legacy.hand_bookmarks import REVIEW_UNREVIEWED
from fpdb_3_legacy.i18n import gettext as _
from fpdb_3_legacy.loggingFpdb import get_logger
from fpdb_3_legacy.replay_labels import action_label, named_line, street_label
from fpdb_3_legacy.replay_render import build_replay_model, format_hand_info, frame_from_state
from fpdb_3_legacy.replay_scene import ReplayScenePainter, SceneOptions
from fpdb_3_legacy.replay_skin_renderer import load_skin_renderer
from fpdb_3_legacy.replayer_money import table_money
from fpdb_3_legacy.ThemeManager import ThemeManager

log = get_logger("hand_preview")

#: The board runs of a hand list's board cell, kept so a redraw keeps run-it-twice boards apart (#1820).
CARD_RUNS_ROLE = Qt.ItemDataRole.UserRole + 3


def follow_appearance(viewer: Any, screen: str, change: Any) -> None:
    """Redraw a hand list and its preview once with the cards and felt just saved (#1820).

    The card images are replaced in place, so the preview, which holds the same
    list, draws the new cards too. The cells are redrawn where they are, never
    repopulated: the filters, the sort, the page, the selection, the focus and
    the preview's step stay as they were.
    """
    appearance_settings.follow_change(getattr(viewer, "config", None), change)
    cards = change.cards_changed(screen)
    if cards:
        viewer.deck_instance = Deck.Deck(viewer.config, **deck_preferences.deck_kwargs(viewer.config, screen, 30, 42))
        images = viewer.init_card_images()
        if isinstance(viewer.cardImages, list):
            viewer.cardImages[:] = images
        else:
            viewer.cardImages = images
        viewer.rerender_card_cells()
    pane = getattr(viewer, "hand_list_pane", None)
    if pane is not None and (cards or change.skin_changed):
        pane.preview.refresh_appearance(reload_skin=change.skin_changed)


def preview_net(hand: Any, hero: str) -> Decimal:
    """Include pooled antes and splash money as in vroomster's hand summary.

    The upstream committed amount already excludes returned bets.
    """
    if not getattr(hand, "net_collected", None):
        hand.calculate_net_collected()
    pot = getattr(hand, "pot", None)
    net = Decimal(str(hand.net_collected.get(hero, 0)))
    net -= Decimal(str((getattr(pot, "common", None) or {}).get(hero, 0)))
    if not getattr(pot, "stp", 0):
        net += Decimal(str((getattr(hand, "splashWinnings", None) or {}).get(hero, 0)))
    return net


class ReplayCanvas(QWidget):
    """Paint the same frame and money objects used by the full replayer."""

    def __init__(self, config, cards, parent=None):
        super().__init__(parent)
        self.config = config
        self.cards = cards
        self.model = None
        self.hero = None
        self.index = 0
        self.skin = None
        self.setMinimumSize(320, 180)

    def set_model(self, model, hero=None):
        self.model, self.hero, self.index = model, hero, 0
        self.skin = load_skin_renderer(replay_skin_preferences.resolve_skin(self.config).folder) if model else None
        self.update()

    def set_step(self, index):
        self.index = index
        self.update()

    def refresh_appearance(self, *, reload_skin: bool = False) -> None:
        """Repaint with the current card images, and the saved felt when it changed; the step stays."""
        if reload_skin and self.model is not None:
            self.skin = load_skin_renderer(replay_skin_preferences.resolve_skin(self.config).folder)
        self.update()

    def paintEvent(self, event):  # noqa: N802
        super().paintEvent(event)
        if self.model is None:
            return
        hand = self.model.hand
        state = self.model.states[self.index]
        painter = QPainter(self)
        try:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            # The full scene has a minimum useful geometry. Fit that geometry
            # into the preview so seats and pots cannot be clipped at small sizes.
            scene_width, scene_height = 900, 620
            scale = min(self.width() / scene_width, self.height() / scene_height)
            painter.translate((self.width() - scene_width * scale) / 2, (self.height() - scene_height * scale) / 2)
            painter.scale(scale, scale)
            frame = frame_from_state(hand, state)
            frame.players = order_players_clockwise(frame.players, self.hero)
            layout = build_replay_layout(
                scene_width,
                scene_height,
                [p.name for p in frame.players],
                self.hero,
                hand.gametype.get("category", ""),
                timeline=False,
                felt_shape=self.skin.felt_shape if self.skin else "ellipse",
                skin_felt=bool(self.skin and self.skin.draws_table_felt),
            )
            colors = ThemeManager().get_legacy_palette()
            options = SceneOptions(
                card_images=self.cards,
                card_width=30,
                card_height=42,
                render_card_width=layout.card_width,
                render_card_height=layout.card_height,
                render_card_spacing=layout.card_spacing,
                skin=self.skin,
                background_color=colors["surface"],
                text_color=colors["text"],
                canvas_width=scene_width,
                canvas_height=scene_height,
                canvas_rect=QRectF(0, 0, scene_width, scene_height),
                felt_rect=layout.table_rect.adjusted(FELT_INSET_X, FELT_INSET_Y, -FELT_INSET_X, -FELT_INSET_Y),
                frame_index=self.index,
                frame_count=len(self.model.states),
                is_final_frame=self.index == len(self.model.states) - 1,
                gametype=hand.gametype,
                button_seat=getattr(hand, "buttonpos", 0),
                heroes=self.hero,
                show_cards_checked=True,
                currency_code=hand.gametype.get("currency", ""),
                is_tournament=hand.gametype.get("type") == "tour",
            )
            ReplayScenePainter(options).paint(painter, layout, frame, table_money(state))
        except Exception:
            log.exception("Unable to paint replay preview")
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, _("Table preview unavailable"))
        finally:
            painter.end()


class HandPreview(QWidget):
    replayRequested = Signal()
    reviewRequested = Signal()

    def __init__(self, config, cards, parent=None):
        super().__init__(parent)
        self.hand_id = None
        self.model = None
        self.step = 0
        self.title = QLabel()
        self.title.setWordWrap(True)
        self.title.setTextFormat(Qt.TextFormat.PlainText)
        self.canvas = ReplayCanvas(config, cards, self)
        self.actions = QListWidget()
        self.actions.setMinimumHeight(100)
        self.actions.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Ignored)
        self.actions.currentRowChanged.connect(self._select_step)
        self.previous = QPushButton(_("Previous"))
        self.play = QPushButton(_("Play"))
        self.next = QPushButton(_("Next"))
        self.open = QPushButton(_("Open in replayer"))
        self.review = QPushButton(_("Mark to review"))
        self.previous.clicked.connect(lambda: self._move(-1))
        self.next.clicked.connect(lambda: self._move(1))
        self.play.clicked.connect(self._toggle_play)
        self.open.clicked.connect(self.replayRequested)
        self.review.clicked.connect(self.reviewRequested)
        self.timer = QTimer(self)
        self.timer.setInterval(1000)
        self.timer.timeout.connect(self._tick)
        layout = QVBoxLayout(self)
        layout.addWidget(self.title)
        layout.addWidget(self.canvas, 1)
        controls = QHBoxLayout()
        for button in (self.previous, self.play, self.next):
            controls.addWidget(button)
        layout.addLayout(controls)
        layout.addWidget(self.actions, 1)
        self.action_buttons = QHBoxLayout()
        self.action_buttons.addWidget(self.review)
        self.action_buttons.addWidget(self.open)
        layout.addLayout(self.action_buttons)
        self.clear()

    def resizeEvent(self, event):  # noqa: N802
        super().resizeEvent(event)
        direction = QHBoxLayout.Direction.LeftToRight if event.size().width() >= 400 else QHBoxLayout.Direction.TopToBottom
        self.action_buttons.setDirection(direction)

    def refresh_appearance(self, *, reload_skin: bool = False) -> None:
        """Show the cards and felt just saved without going back to the first step (#1820)."""
        self.canvas.refresh_appearance(reload_skin=reload_skin)

    def clear(self):
        self._stop()
        self.hand_id = self.model = None
        self.step = 0
        self.canvas.set_model(None)
        self.actions.clear()
        self.title.setText(_("Select a hand to preview it."))
        for widget in (self.previous, self.play, self.next, self.open, self.review):
            widget.setEnabled(False)

    def show_hand(self, hand_id, hand):
        self.clear()
        self.hand_id = hand_id
        hero = getattr(hand, "hero", None)
        try:
            model = build_replay_model(hand, info=format_hand_info(hand), hero_name=hero)
            if not model.states:
                raise ValueError("Empty replay")
            self.model = model
            self.canvas.set_model(model, hero)
            for index, step in enumerate(model.steps):
                street = street_label(step.action_street or step.street)
                action = named_line(step.actor, action_label(step.action)) if step.actor else street
                item = QListWidgetItem(f"{street} · {action}" if step.actor else street)
                item.setData(Qt.ItemDataRole.UserRole, index)
                self.actions.addItem(item)
            if self.actions.count():
                self.actions.setCurrentRow(0)
            self.title.setText(self._title(hand, hero))
            for widget in (self.previous, self.play, self.next):
                widget.setEnabled(True)
        except Exception:
            log.exception("Unable to reconstruct hand %s", hand_id)
            self.model = None
            self.canvas.set_model(None)
            self.title.setText(_("Table preview unavailable. Hand history follows."))
            self.actions.clear()
            for street in getattr(hand, "actionStreets", ()):
                for action in (getattr(hand, "actions", {}) or {}).get(street, ()):
                    self.actions.addItem(f"{street_label(street)} · {' '.join(map(str, action))}")
        self.open.setEnabled(True)
        self.review.setEnabled(True)

    @staticmethod
    def _title(hand, hero):
        details = [str(getattr(hand, "tablename", "") or "")]
        if hero:
            net = preview_net(hand, hero)
            currency = hand.gametype.get("currency", "")
            won = (getattr(hand, "collectees", {}) or {}).get(hero)
            details.append(_("Net: {amount} {currency}").format(amount=net, currency=currency))
            if won is not None:
                details.append(_("Collected: {amount} {currency}").format(amount=won, currency=currency))
        return " · ".join(filter(None, details))

    def _select_step(self, row):
        if self.model is None or row < 0:
            return
        index = self.actions.item(row).data(Qt.ItemDataRole.UserRole)
        if 0 <= index < len(self.model.states):
            self.step = index
            self.canvas.set_step(index)

    def _move(self, delta):
        self._stop()
        self._go(self.step + delta)

    def _go(self, step):
        if self.model is not None:
            self.actions.setCurrentRow(max(0, min(step, self.actions.count() - 1)))

    def _stop(self):
        self.timer.stop()
        self.play.setText(_("Play"))

    def _toggle_play(self):
        if self.timer.isActive():
            self._stop()
        elif self.model:
            if self.step >= len(self.model.states) - 1:
                self._go(0)
            self.timer.start()
            self.play.setText(_("Pause"))

    def _tick(self):
        if self.model is None or self.step >= len(self.model.states) - 1:
            self._stop()
        else:
            self._go(self.step + 1)

    def hideEvent(self, event):  # noqa: N802
        self._stop()
        super().hideEvent(event)


class HandListPane(QWidget):
    """Keep the original table and its selection model beside an optional preview."""

    def __init__(self, viewer):
        super().__init__()
        self.viewer = viewer
        self.toggle = QPushButton(_("Show hand preview"))
        self.toggle.setCheckable(True)
        self.preview = HandPreview(viewer.config, viewer.cardImages)
        self.preview.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Ignored)
        self.split = QSplitter(Qt.Orientation.Horizontal)
        self.split.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Ignored)
        self.split.addWidget(viewer.view)
        self.split.addWidget(self.preview)
        self.split.setCollapsible(0, False)
        self.split.setStretchFactor(0, 3)
        self.split.setStretchFactor(1, 2)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.toggle, 0, Qt.AlignmentFlag.AlignRight)
        layout.addWidget(self.split, 1)
        self.toggle.toggled.connect(self._visibility)
        self.preview.replayRequested.connect(self._open)
        self.preview.reviewRequested.connect(self._review)
        viewer.view.selectionModel().selectionChanged.connect(self._selection)
        viewer.view.installEventFilter(self)
        viewer.filterModel.modelAboutToBeReset.connect(self.preview.clear)
        viewer.filterModel.rowsAboutToBeRemoved.connect(lambda *_: self.preview.clear())
        get_layout = getattr(viewer.config, "get_navigation_layout", lambda: "classic")
        self.toggle.setChecked(get_layout() == "sidebar")
        self.preview.setVisible(self.toggle.isChecked())

    def eventFilter(self, watched, event):  # noqa: N802
        """Move the current row with physical Control without changing the selection."""
        if watched is self.viewer.view and isinstance(event, QKeyEvent) and event.type() == QEvent.Type.KeyPress:
            modifier = (Qt.KeyboardModifier.MetaModifier if QApplication.platformName() == "cocoa"
                        else Qt.KeyboardModifier.ControlModifier)
            if event.modifiers() == modifier and event.key() in (Qt.Key.Key_Up, Qt.Key.Key_Down):
                view = self.viewer.view
                selection = view.selectionModel()
                current = selection.currentIndex()
                if current.isValid():
                    delta = -1 if event.key() == Qt.Key.Key_Up else 1
                    row = max(0, min(current.row() + delta, view.model().rowCount() - 1))
                    target = current.sibling(row, current.column())
                    selection.setCurrentIndex(target, QItemSelectionModel.SelectionFlag.NoUpdate)
                    view.scrollTo(target)
                    event.accept()
                    return True
        return super().eventFilter(watched, event)

    def _selected(self):
        """Return selected IDs and their rows, independently of the current index."""
        selection = self.viewer.view.selectionModel()
        if selection is None:
            return {}
        column = self.viewer.colnum["HandId"]
        rows = {}
        for index in sorted(selection.selectedRows(), key=lambda item: item.row()):
            target = index.sibling(index.row(), column)
            try:
                hand_id = int(target.data())
            except (TypeError, ValueError):
                continue
            if self.viewer.hands.get(hand_id) is not None:
                rows[hand_id] = target
        return rows

    def _visibility(self, visible):
        self.toggle.setText(_("Hide hand preview") if visible else _("Show hand preview"))
        self.preview.setVisible(visible)
        if visible:
            self._selection()
        else:
            self.preview.clear()

    def _selection(self, *_args):
        if not self.toggle.isChecked():
            return
        rows = self._selected()
        hand_id = self.preview.hand_id if self.preview.hand_id in rows else next(iter(rows), None)
        if hand_id is None:
            self.preview.clear()
        elif hand_id != self.preview.hand_id:
            self.preview.show_hand(hand_id, self.viewer.hands[hand_id])

    def _target(self):
        hand_id = self.preview.hand_id
        row = self._selected().get(hand_id)
        if row is None:
            self.preview.clear()
            return None, None
        return hand_id, row

    def _open(self):
        _, row = self._target()
        if row is not None:
            # The viewer resolves the ID in the full sorted order, including other pages.
            preview = self.preview
            preview._stop()
            position = (preview.step, preview.model.steps) if preview.model is not None else None
            self.viewer.row_activated(row, preview_position=position)

    def _review(self):
        hand_id, row = self._target()
        if row is None:
            return
        annotations = self.viewer.annotations
        if hand_id not in annotations.bookmarked:
            if not annotations.toggle_favorite(hand_id):
                return
        if self._target()[0] == hand_id:
            annotations.set_reviewed(hand_id, REVIEW_UNREVIEWED, self)

    def resizeEvent(self, event):  # noqa: N802
        super().resizeEvent(event)
        orientation = Qt.Orientation.Vertical if event.size().width() < 800 else Qt.Orientation.Horizontal
        if self.split.orientation() != orientation:
            self.split.setOrientation(orientation)
