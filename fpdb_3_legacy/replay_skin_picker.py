"""The dialog that chooses the replayer's table skin (#1114).

Like ``DeckPickerDialog``, it does not know where a choice is kept: it is given the
saved value, shows each skin on the hand being replayed, and emits the one accepted.
The caller saves it, and draws the previews, so that what is shown here is drawn by
the code that draws the table.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import (
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from fpdb_3_legacy import replay_skin_preferences as preferences
from fpdb_3_legacy.i18n import gettext as _
from fpdb_3_legacy.replay_skin_renderer import ReplaySkinRenderer, load_skin_renderer

#: The preview's size, in logical pixels. The image keeps the table's own proportions.
PREVIEW_WIDTH = 560
PREVIEW_HEIGHT = 340

#: Draws the replayer's table with a skin, or with the built-in painting for None.
PreviewPainter = Callable[[ReplaySkinRenderer | None], QImage | None]


def _pack_label(name: str) -> str:
    return name.replace("-", " ").replace("_", " ").strip().title()


class ReplaySkinDialog(QDialog):  # pylint: disable=too-many-instance-attributes  # the widgets it fills
    """Choose the built-in table, a skin shipped with fpdb, or a folder.

    OK emits ``applied`` with the value to save (None for the built-in table); Cancel
    emits nothing. Reset selects the built-in table, and OK is still what applies it.
    """

    applied = Signal(object)  # str | None

    def __init__(
        self,
        graphics_path: str | None,
        saved: str | None,
        paint_preview: PreviewPainter,
        *,
        overridden: bool = False,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(_("Table skin"))
        self.setModal(True)
        self._graphics_path = graphics_path
        self._paint_preview = paint_preview

        self.override_label = QLabel(
            _("{variable} is set: it is used until fpdb is started without it.").format(variable=preferences.SKIN_ENV)
        )
        self.override_label.setWordWrap(True)
        self.override_label.setVisible(overridden)

        self.skin_list = QListWidget()
        self.skin_list.setAccessibleName(_("Table skin"))
        self.skin_list.setFixedWidth(200)  # beside the fixed preview, a small screen would squeeze it to nothing
        self._add_item(_("Built-in table"), None)
        for name in preferences.bundled_packs(graphics_path):
            self._add_item(_pack_label(name), f"{preferences.PACK_PREFIX}{name}")

        self.preview = QLabel()
        self.preview.setAccessibleName(_("Preview"))
        self.preview.setFixedSize(PREVIEW_WIDTH, PREVIEW_HEIGHT)
        self.preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.status_label = QLabel()
        self.status_label.setWordWrap(True)

        self.folder_button = QPushButton(_("Choose a folder…"))
        self.reset_button = QPushButton(_("Reset"))
        self.cancel_button = QPushButton(_("Cancel"))
        self.ok_button = QPushButton(_("OK"))
        self.ok_button.setDefault(True)

        right = QVBoxLayout()
        right.addWidget(self.preview)
        right.addWidget(self.status_label)
        body = QHBoxLayout()
        body.addWidget(self.skin_list)
        body.addLayout(right)
        buttons = QHBoxLayout()
        buttons.addWidget(self.folder_button)
        buttons.addWidget(self.reset_button)
        buttons.addStretch(1)
        buttons.addWidget(self.cancel_button)
        buttons.addWidget(self.ok_button)
        layout = QVBoxLayout(self)
        layout.addWidget(self.override_label)
        layout.addLayout(body)
        layout.addLayout(buttons)

        self.skin_list.currentItemChanged.connect(lambda *_args: self._show_choice())
        self.folder_button.clicked.connect(self._choose_folder)
        self.reset_button.clicked.connect(lambda: self.select(None))
        self.cancel_button.clicked.connect(self.reject)
        self.ok_button.clicked.connect(self._on_ok)
        self.select(saved)

    # -- the choice --------------------------------------------------------------------------------------------------

    def _add_item(self, label: str, value: str | None) -> QListWidgetItem:
        item = QListWidgetItem(label)
        item.setData(Qt.ItemDataRole.UserRole, value)
        if value is not None and not value.startswith(preferences.PACK_PREFIX):
            item.setToolTip(value)
        self.skin_list.addItem(item)
        return item

    def choice(self) -> str | None:
        """The value the selected line stands for."""
        item = self.skin_list.currentItem()
        return None if item is None else item.data(Qt.ItemDataRole.UserRole)

    def select(self, value: str | None) -> None:
        """Select a value, adding a line for a folder or for a pack that is gone."""
        for row in range(self.skin_list.count()):
            item = self.skin_list.item(row)
            if item.data(Qt.ItemDataRole.UserRole) == value:
                break
        else:
            name = (value or "").removeprefix(preferences.PACK_PREFIX)
            item = self._add_item(Path(name).name or name, value)
        self.skin_list.setCurrentItem(item)

    def _choose_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, _("Choose the folder of a skin"))
        if folder:
            self.select(str(Path(folder)))

    # -- what is shown -----------------------------------------------------------------------------------------------

    def _show_choice(self) -> None:
        """Preview the selected skin, and say what it draws or why it draws nothing."""
        value = self.choice()
        folder = preferences.skin_folder(value, self._graphics_path)
        skin = load_skin_renderer(folder) if folder is not None and folder.is_dir() else None
        if value is None:
            status = _("The table fpdb draws itself.")
        elif folder is None or not folder.is_dir():
            status = _("This folder is not there any more: the built-in table is used.")
        elif skin is None:
            status = _("This folder has no usable skin file: the built-in table is used.")
        else:
            status = _("Drawn by this skin: {layers}. The rest is the built-in table.").format(
                layers=", ".join(_layer_names()[name] for name in skin.skin.layers)
            )
        self.status_label.setText(status)
        self._show_image(self._paint_preview(skin))

    def _show_image(self, image: QImage | None) -> None:
        if image is None or image.isNull():
            self.preview.clear()
            self.preview.setText(_("Open a hand to see a preview."))
            return
        ratio = self.devicePixelRatioF()
        pixmap = QPixmap.fromImage(image).scaled(
            round(PREVIEW_WIDTH * ratio),
            round(PREVIEW_HEIGHT * ratio),
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        pixmap.setDevicePixelRatio(ratio)
        self.preview.setPixmap(pixmap)

    def _on_ok(self) -> None:
        self.applied.emit(self.choice())
        self.accept()


def _layer_names() -> dict[str, str]:
    """What each layer is called in front of a user."""
    return {
        "background": _("background"),
        "table_felt": _("felt"),
        "table_frame": _("table edge"),
        "player_frame": _("seats"),
        "player_active_frame": _("active seat"),
        "tournament_header": _("tournament header"),
    }
