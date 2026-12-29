"""Reading zoom and independent diagram inspection for the offline help reader (#1290)."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QPoint, QSize, Qt, QUrl, Signal
from PySide6.QtGui import (
    QFontInfo,
    QImage,
    QImageReader,
    QKeySequence,
    QPixmap,
    QShortcut,
    QTextCursor,
    QTextDocument,
    QTextFormat,
    QTextFragment,
)
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QDialog,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from fpdb_3_legacy.help_reader_style import diagram_backing
from fpdb_3_legacy.i18n import gettext as _

MIN_ZOOM = 75
MAX_ZOOM = 200
ZOOM_STEP = 25
DEFAULT_ZOOM = 100
# Bound SVG rasterization even for unusually large documentation assets.
MAX_RENDER_SIDE = 8192
MAX_RENDER_PIXELS = 16_000_000


@dataclass(frozen=True)
class _Diagram:
    position: int
    path: Path
    width: float
    height: float


def _source_size(path: Path) -> QSize:
    """Get the original dimensions without rescaling a raster source."""
    if path.suffix.lower() == ".svg":
        return QSvgRenderer(str(path)).defaultSize()
    return QImageReader(str(path)).size()


def _svg_image(path: Path, size: QSize) -> QImage:
    """Rasterize the vector at the requested size, within a bounded allocation."""
    width, height = size.width(), size.height()
    if width <= 0 or height <= 0 or max(width, height) > MAX_RENDER_SIDE or width * height > MAX_RENDER_PIXELS:
        return QImage()
    renderer = QSvgRenderer(str(path))
    if not renderer.isValid():
        return QImage()
    from PySide6.QtGui import QPainter

    image = QImage(size, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    renderer.render(painter)
    painter.end()
    return diagram_backing(image)


def _scaled_size(width: float, height: float, percent: int) -> QSize:
    return QSize(max(1, round(width * percent / 100)), max(1, round(height * percent / 100)))


def _button(text: str, tip: str, name: str, action) -> QPushButton:
    button = QPushButton(text)
    # Keep the new controls legible with both application theme palettes.
    button.setStyleSheet("""
        QPushButton {
            color: #ffffff;
            background-color: #34566b;
            border: 1px solid #7693a5;
            border-radius: 4px;
            padding: 4px 10px;
        }
        QPushButton:hover { background-color: #264355; }
        QPushButton:focus { border: 2px solid #ffd36b; }
        QPushButton:disabled { color: #c4cbd0; background-color: #38434b; }
    """)
    button.setObjectName(name)
    button.setToolTip(tip)
    button.setAccessibleName(tip)
    button.clicked.connect(action)
    return button


class DiagramViewer(QDialog):  # pylint: disable=too-many-instance-attributes  # Qt viewer controls
    """Inspect one diagram in a scrollable window without resizing the guide."""

    def __init__(self, path: Path, description: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.path = path
        self.description = description
        self.zoom_percent = DEFAULT_ZOOM
        self._original_size = _source_size(path)
        self.setWindowTitle(_("Enlarge diagram"))
        self.setAccessibleName(description or _("Enlarge diagram"))
        self.resize(720, 520)
        layout = QVBoxLayout(self)
        controls = QHBoxLayout()
        self.zoom_out_button = _button("−", _("Zoom out (-25%)"), "diagramZoomOut", self.zoom_out)
        self.zoom_reset_button = _button("100%", _("Reset zoom"), "diagramZoomReset", self.reset_zoom)
        self.zoom_in_button = _button("+", _("Zoom in (+25%)"), "diagramZoomIn", self.zoom_in)
        for button in (self.zoom_out_button, self.zoom_reset_button, self.zoom_in_button):
            controls.addWidget(button)
        controls.addStretch(1)
        layout.addLayout(controls)
        self.scroll_area = QScrollArea(self)
        self.scroll_area.setWidgetResizable(False)
        self.scroll_area.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.scroll_area.setAccessibleName(description or _("Enlarge diagram"))
        self.image_label = QLabel()
        self.image_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.image_label.setAccessibleName(description or _("Enlarge diagram"))
        self.image_label.setToolTip(description)
        self.scroll_area.setWidget(self.image_label)
        layout.addWidget(self.scroll_area, 1)
        if description:
            caption = QLabel(description, self)
            caption.setWordWrap(True)
            caption.setTextFormat(Qt.TextFormat.PlainText)
            layout.addWidget(caption)
        for key, action in (
            (QKeySequence.StandardKey.ZoomIn, self.zoom_in),
            (QKeySequence.StandardKey.ZoomOut, self.zoom_out),
            (QKeySequence("Ctrl+0"), self.reset_zoom),
            (QKeySequence("+"), self.zoom_in),
            (QKeySequence("-"), self.zoom_out),
        ):
            shortcut = QShortcut(QKeySequence(key), self)
            shortcut.activated.connect(action)
        self._render_image()

    def zoom_in(self) -> None:
        self.set_zoom(self.zoom_percent + ZOOM_STEP)

    def zoom_out(self) -> None:
        self.set_zoom(self.zoom_percent - ZOOM_STEP)

    def reset_zoom(self) -> None:
        self.set_zoom(DEFAULT_ZOOM)

    def set_zoom(self, percent: int) -> None:
        self.zoom_percent = max(MIN_ZOOM, min(MAX_ZOOM, int(percent)))
        self._render_image()

    def _render_image(self) -> None:
        size = _scaled_size(self._original_size.width(), self._original_size.height(), self.zoom_percent)
        if self.path.suffix.lower() == ".svg":
            image = _svg_image(self.path, size)
        else:
            image = QImage(str(self.path))
            if not image.isNull():
                # Keep the actual source available at 100%; pixel enlargement
                # makes individual pixels inspectable without inventing detail.
                mode = (
                    Qt.TransformationMode.FastTransformation
                    if self.zoom_percent > 100
                    else Qt.TransformationMode.SmoothTransformation
                )
                image = image.scaled(size, Qt.AspectRatioMode.KeepAspectRatio, mode)
        self.image_label.setPixmap(QPixmap.fromImage(diagram_backing(image)))
        self.image_label.adjustSize()
        self.zoom_reset_button.setText(f"{self.zoom_percent}%")
        self.zoom_out_button.setEnabled(self.zoom_percent > MIN_ZOOM)
        self.zoom_in_button.setEnabled(self.zoom_percent < MAX_ZOOM)


class ZoomTextBrowser(QTextBrowser):
    """Zoom a QTextBrowser document while retaining a logical reading anchor."""

    diagrams_changed = Signal()

    def _permitted_path(self, url: QUrl) -> Path | None:
        """Resolve an allowed document resource in the concrete reader."""
        raise NotImplementedError(f"No resource resolver for {url.toDisplayString()}")

    def _init_reading_zoom(self) -> None:
        self.reading_zoom = DEFAULT_ZOOM
        font = self.document().defaultFont()
        self._base_point_size = font.pointSizeF() if font.pointSizeF() > 0 else QFontInfo(font).pointSizeF()
        self._diagrams: list[_Diagram] = []
        self.diagram_viewer: DiagramViewer | None = None

    def _prepare_reading_zoom(self) -> None:
        """Collect original image sizes after a new Markdown document is loaded."""
        self._diagrams = []
        document = self.document()
        block = document.begin()
        while block.isValid():
            iterator = block.begin()
            while not iterator.atEnd():
                diagram = self._diagram_from_fragment(iterator.fragment(), document)
                if diagram is not None:
                    self._diagrams.append(diagram)
                iterator += 1
            block = block.next()
        self._apply_reading_zoom()
        self.diagrams_changed.emit()

    def _diagram_from_fragment(self, fragment: QTextFragment, document: QTextDocument) -> _Diagram | None:
        """Resolve an image fragment and retain its original display dimensions."""
        fmt = fragment.charFormat()
        if not fmt.isImageFormat():
            return None
        image_format = fmt.toImageFormat()
        url = document.baseUrl().resolved(QUrl(image_format.name()))
        path = self._permitted_path(url)
        if path is None:
            return None
        original = _source_size(path)
        if original.width() <= 0 or original.height() <= 0:
            return None
        width, height = image_format.width(), image_format.height()
        if width <= 0 and height <= 0:
            width, height = original.width(), original.height()
        elif width <= 0:
            width = height * original.width() / original.height()
        elif height <= 0:
            height = width * original.height() / original.width()
        return _Diagram(fragment.position(), path, width, height)

    def set_reading_zoom(self, percent: int) -> None:
        """Set the percentage, preserving the visible text position and selection."""
        percent = max(MIN_ZOOM, min(MAX_ZOOM, int(percent)))
        if percent == self.reading_zoom:
            return
        anchor = self.cursorForPosition(QPoint(2, 1))
        anchor_y = self.cursorRect(anchor).top()
        self.reading_zoom = percent
        self._apply_reading_zoom()
        self.document().documentLayout().documentSize()
        scrollbar = self.verticalScrollBar()
        scrollbar.setValue(scrollbar.value() + self.cursorRect(anchor).top() - anchor_y)

    def _apply_reading_zoom(self) -> None:
        document = self.document()
        font = document.defaultFont()
        font.setPointSizeF(self._base_point_size * self.reading_zoom / 100)
        document.setDefaultFont(font)
        for diagram in self._diagrams:
            cursor = QTextCursor(document)
            cursor.setPosition(diagram.position)
            cursor.movePosition(QTextCursor.MoveOperation.NextCharacter, QTextCursor.MoveMode.KeepAnchor)
            fmt = cursor.charFormat().toImageFormat()
            size = _scaled_size(diagram.width, diagram.height, self.reading_zoom)
            fmt.setWidth(size.width())
            fmt.setHeight(size.height())
            if diagram.path.suffix.lower() == ".svg":
                url = QUrl.fromLocalFile(str(diagram.path))
                url.setQuery(f"fpdb-zoom={self.reading_zoom}")
                image = _svg_image(diagram.path, size * self.devicePixelRatioF())
                if not image.isNull():
                    document.addResource(QTextDocument.ResourceType.ImageResource, url, image)
                    fmt.setName(url.toString())
            cursor.setCharFormat(fmt)

    def _diagram_at(self, point: QPoint) -> _Diagram | None:
        cursor = self.cursorForPosition(point)
        for position in (cursor.position(), cursor.position() - 1):
            diagram = next((item for item in self._diagrams if item.position == position), None)
            if diagram is not None:
                return diagram
        return None

    def _diagram_description(self, diagram: _Diagram) -> str:
        cursor = QTextCursor(self.document())
        cursor.setPosition(diagram.position)
        cursor.movePosition(QTextCursor.MoveOperation.NextCharacter, QTextCursor.MoveMode.KeepAnchor)
        return str(cursor.charFormat().property(QTextFormat.Property.ImageAltText) or "")

    def diagram_labels(self) -> list[str]:
        """Names for the keyboard-accessible diagram picker, in reading order."""
        return [
            f"{index + 1}. {self._diagram_description(diagram) or diagram.path.name}"
            for index, diagram in enumerate(self._diagrams)
        ]

    def open_diagram(self, index: int) -> bool:
        """Open a diagram by its document-order index."""
        if not 0 <= index < len(self._diagrams):
            return False
        diagram = self._diagrams[index]
        description = self._diagram_description(diagram)
        previous_focus = QApplication.focusWidget()
        if self.diagram_viewer is not None:
            self.diagram_viewer.close()
            self.diagram_viewer.deleteLater()
        self.diagram_viewer = DiagramViewer(diagram.path, description, self)
        if previous_focus is not None:
            self.diagram_viewer.finished.connect(lambda: _restore_focus(previous_focus))
        self.diagram_viewer.show()
        self.diagram_viewer.activateWindow()
        self.diagram_viewer.zoom_in_button.setFocus(Qt.FocusReason.OtherFocusReason)
        return True

    def open_diagram_at(self, point: QPoint) -> bool:
        """Open an allowed source image at the given viewport position."""
        diagram = self._diagram_at(point)
        return self.open_diagram(self._diagrams.index(diagram)) if diagram is not None else False

    def contextMenuEvent(self, event) -> None:  # noqa: N802  # pylint: disable=invalid-name
        point = event.pos()
        if self._diagram_at(point) is None:
            super().contextMenuEvent(event)
            return
        menu = self.createStandardContextMenu()
        menu.addSeparator()
        action = menu.addAction(_("Enlarge diagram"))
        action.triggered.connect(lambda: self.open_diagram_at(point))
        menu.exec(event.globalPos())
        menu.deleteLater()

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: N802  # pylint: disable=invalid-name
        if self.open_diagram_at(event.position().toPoint()):
            event.accept()
            return
        super().mouseDoubleClickEvent(event)


def _restore_focus(widget: QWidget) -> None:
    """Return focus to the control that opened a diagram, if it still exists."""
    try:
        if widget.isVisible():
            widget.window().activateWindow()
            widget.setFocus(Qt.FocusReason.OtherFocusReason)
    except RuntimeError:
        pass  # The reader closed while the viewer was open.


class DiagramNavigator(QWidget):
    """Select and inspect any diagram using the keyboard."""

    def __init__(self, browser: ZoomTextBrowser, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.browser = browser
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        label = QLabel(_("Diagrams"), self)
        self.picker = QComboBox(self)
        self.picker.setObjectName("helpReaderDiagramPicker")
        self.picker.setAccessibleName(_("Diagrams"))
        self.picker.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.picker.setMinimumContentsLength(12)
        self.picker.setMaximumWidth(260)
        label.setBuddy(self.picker)
        self.open_button = _button(
            _("Enlarge diagram"), _("Enlarge diagram"), "helpReaderOpenDiagram", self.open_selected
        )
        layout.addWidget(label)
        layout.addWidget(self.picker)
        layout.addWidget(self.open_button)
        layout.addStretch(1)
        browser.diagrams_changed.connect(self.refresh)
        self.refresh()

    def refresh(self) -> None:
        """Replace the choices when the document changes."""
        labels = self.browser.diagram_labels()
        self.picker.clear()
        self.picker.addItems(labels)
        self.setVisible(bool(labels))

    def open_selected(self) -> None:
        self.browser.open_diagram(self.picker.currentIndex())


class ZoomReaderWidget(QWidget):
    """Zoom controls shared by the reader's toolbar and keyboard routes."""

    browser: ZoomTextBrowser

    def _build_zoom_toolbar(self) -> QWidget:
        toolbar = QWidget(self)
        layout = QVBoxLayout(toolbar)
        layout.setContentsMargins(8, 2, 8, 2)
        layout.setSpacing(2)
        zoom_row = QHBoxLayout()
        zoom_row.addStretch(1)
        self.zoom_out_button = _button("−", _("Zoom out (-25%)"), "helpReaderZoomOut", self.zoom_out)
        self.zoom_reset_button = _button("100%", _("Reset zoom"), "helpReaderZoomReset", self.reset_zoom)
        self.zoom_in_button = _button("+", _("Zoom in (+25%)"), "helpReaderZoomIn", self.zoom_in)
        for button in (self.zoom_out_button, self.zoom_reset_button, self.zoom_in_button):
            zoom_row.addWidget(button)
        layout.addLayout(zoom_row)
        self.diagram_navigator = DiagramNavigator(self.browser, toolbar)
        layout.addWidget(self.diagram_navigator)
        self._sync_zoom_buttons()
        for key, action in (
            (QKeySequence.StandardKey.ZoomIn, self.zoom_in),
            (QKeySequence.StandardKey.ZoomOut, self.zoom_out),
            (QKeySequence("Ctrl+0"), self.reset_zoom),
        ):
            shortcut = QShortcut(QKeySequence(key), self)
            shortcut.activated.connect(action)
        return toolbar

    def _sync_zoom_buttons(self) -> None:
        percent = self.browser.reading_zoom
        self.zoom_reset_button.setText(f"{percent}%")
        self.zoom_out_button.setEnabled(percent > MIN_ZOOM)
        self.zoom_in_button.setEnabled(percent < MAX_ZOOM)

    def zoom_in(self) -> None:
        self.browser.set_reading_zoom(self.browser.reading_zoom + ZOOM_STEP)
        self._sync_zoom_buttons()

    def zoom_out(self) -> None:
        self.browser.set_reading_zoom(self.browser.reading_zoom - ZOOM_STEP)
        self._sync_zoom_buttons()

    def reset_zoom(self) -> None:
        self.browser.set_reading_zoom(DEFAULT_ZOOM)
        self._sync_zoom_buttons()
