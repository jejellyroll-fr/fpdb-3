"""Native, keyboard-selectable flow bands for the Chip Flows report."""

from PySide6.QtCore import QPointF, Qt, Signal
from PySide6.QtGui import QPainter, QPainterPath, QPainterPathStroker, QPen
from PySide6.QtWidgets import QWidget

from .chip_flow_presentation import FlowSelection, selection_key
from .chip_flows import AggregateEdge
from .i18n import gettext as _


class FlowSankey(QWidget):
    selected = Signal(object)

    def __init__(self) -> None:
        super().__init__()
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMinimumSize(260, 240)
        self.items: tuple[AggregateEdge, ...] = ()
        self.names: dict[int, str] = {}
        self.keys: tuple[FlowSelection, ...] = ()
        self.current: FlowSelection | None = None
        self.paths: list[tuple[FlowSelection, QPainterPath]] = []
        self.setAccessibleName(_("Flow diagram"))

    def set_flows(self, unit, mode, items, names, current=None) -> None:
        self.items, self.names = items, names
        self.keys = tuple(selection_key(unit, mode, item) for item in items)
        self.current = current if current in self.keys else None
        self.setAccessibleDescription(self._description(self.current) if self.current else "")
        self.paths.clear()
        self.update()

    def _label(self, player) -> str:
        return _("Pot") if player is None else self.names.get(player, str(player))

    def _description(self, key) -> str:
        item = self.items[self.keys.index(key)]
        amount = float(item.edge.amount) / 100
        return f"{self._label(key.source)} → {self._label(key.target)} · {amount:.2f}"

    def _choose(self, key) -> None:
        self.current = key
        self.setAccessibleDescription(self._description(key))
        self.selected.emit(key)
        self.update()

    # pylint: disable-next=invalid-name
    def paintEvent(self, _event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(self.palette().text().color())
        self.paths.clear()
        nodes = {n for key in self.keys for n in (key.source, key.target)}
        if not self.keys or len(nodes) > 10 or len(self.keys) > 12:
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter,
                             _("Use the table to inspect these flows.") if self.keys else _("No resolved flows"))
            return
        left = [key for key in self.keys if key.source is not None]
        right = [key for key in self.keys if key.source is None]
        maximum = max(item.edge.amount for item in self.items) or 1
        width, height = self.width(), self.height()
        margin = min(110, width * .27)
        center = width / 2
        for key in self.keys:
            item = self.items[self.keys.index(key)]
            outgoing = key in left
            side = left if outgoing else right
            index = side.index(key)
            y = 24 + (height - 48) * (index + .5) / len(side)
            direct = key.kind == "net"
            if direct:
                start, end = QPointF(margin, y), QPointF(width - margin, y)
            elif outgoing:
                start, end = QPointF(margin, y), QPointF(center - 5, y)
            else:
                start, end = QPointF(center + 5, y), QPointF(width - margin, y)
            path = QPainterPath(start)
            mid = (start.x() + end.x()) / 2
            path.cubicTo(mid, y, mid, y, end.x(), y)
            self.paths.append((key, path))
            color = self.palette().highlight().color()
            color.setAlpha(255 if key == self.current else 150)
            painter.setPen(QPen(color, max(1.0, float(18 * item.edge.amount / maximum))))
            painter.drawPath(path)
            painter.setPen(self.palette().text().color())
            player = key.source if outgoing else key.target
            label = self._label(player)
            label = self.fontMetrics().elidedText(label, Qt.TextElideMode.ElideRight, int(margin - 8))
            x = 2 if outgoing else int(width - margin + 6)
            painter.drawText(x, int(y - 10), int(margin - 8), 20,
                             Qt.AlignmentFlag.AlignVCenter, label)
            if direct:
                target = self.fontMetrics().elidedText(
                    self._label(key.target), Qt.TextElideMode.ElideRight, int(margin - 8)
                )
                painter.drawText(int(width - margin + 6), int(y - 10), int(margin - 8), 20,
                                 Qt.AlignmentFlag.AlignVCenter, target)
        if any(key.kind != "net" for key in self.keys):
            painter.drawText(int(center - 24), 2, 48, 20, Qt.AlignmentFlag.AlignCenter, _("Pot"))
        if self.hasFocus() and self.current:
            painter.drawText(self.rect().adjusted(4, 4, -4, -4),
                             Qt.AlignmentFlag.AlignBottom | Qt.AlignmentFlag.AlignHCenter,
                             self._description(self.current))

    # pylint: disable-next=invalid-name
    def mousePressEvent(self, event) -> None:  # noqa: N802
        for key, path in sorted(self.paths, key=lambda pair: pair[0] != self.current):
            stroke = QPainterPathStroker()
            stroke.setWidth(14)
            if stroke.createStroke(path).contains(event.position()):
                self.setFocus()
                self._choose(key)
                return

    # pylint: disable-next=invalid-name
    def keyPressEvent(self, event) -> None:  # noqa: N802
        if self.keys and event.key() in (Qt.Key.Key_Left, Qt.Key.Key_Up, Qt.Key.Key_Right, Qt.Key.Key_Down):
            step = -1 if event.key() in (Qt.Key.Key_Left, Qt.Key.Key_Up) else 1
            index = self.keys.index(self.current) if self.current in self.keys else -1
            self._choose(self.keys[(index + step) % len(self.keys)])
            return
        super().keyPressEvent(event)
