"""table_view.py

Contient l'onglet 'Tableaux de Statistiques' qui regroupe la table récapitulative
des limites de jeu et la table détaillée du breakdown des mains.
"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QLabel, QSplitter, QTableView, QVBoxLayout, QWidget

from fpdb_3_legacy.cell_colors import install_cell_colors
from fpdb_3_legacy.i18n import N_
from fpdb_3_legacy.i18n import gettext as _
from fpdb_3_legacy.ring_stats.styles import get_theme_palette
from fpdb_3_legacy.table_columns import ColumnLayout
from fpdb_3_legacy.table_export import install_table_export

ALL_COLUMNS = "all"

#: The column presets of the stats tables: a stable key, and the label shown
#: (marked with ``N_`` here, translated when the combo box is filled).
COLUMN_PRESETS: tuple[tuple[str, str], ...] = (
    ("essential", N_("Essentials")),
    ("preflop", N_("Preflop detail")),
    ("postflop", N_("Postflop detail")),
    ("showdown", N_("Showdown and winnings")),
    (ALL_COLUMNS, N_("Show all")),
)


class StatsTableView(QWidget):  # pylint: disable=too-many-instance-attributes  # two tables and their layouts
    """Onglet regroupant les tableaux détaillés réorganisés dans un QSplitter."""

    def __init__(self, parent=None, config=None) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 12)

        # Sélecteur de groupe de statistiques (Presets)
        preset_layout = QHBoxLayout()
        preset_layout.setContentsMargins(0, 0, 0, 4)
        self.preset_label = QLabel(_("Statistics group:"))
        c = get_theme_palette()
        muted = c.get("muted_text", "#a0aec0")
        self.preset_label.setStyleSheet(
            f"font-weight: bold; color: {muted}; font-size: 11px; text-transform: uppercase; letter-spacing: 0.5px;"
        )
        preset_layout.addWidget(self.preset_label)

        self.preset_combo = QComboBox()
        # The column set is chosen by key, never by the shown (translated) label.
        for key, label in COLUMN_PRESETS:
            self.preset_combo.addItem(_(label), key)
        self.preset_combo.currentIndexChanged.connect(self.apply_preset)
        self.preset_combo.setMinimumWidth(180)
        preset_layout.addWidget(self.preset_combo)
        preset_layout.addStretch()
        layout.addLayout(preset_layout)

        # Splitter vertical pour héberger les deux tableaux
        self.splitter = QSplitter(Qt.Orientation.Vertical)
        layout.addWidget(self.splitter)

        # 1. Tableau du haut (Niveaux / Limites de jeu)
        self.summary_table = QTableView()
        install_table_export(self.summary_table)
        install_cell_colors(self.summary_table)
        self.summary_table.setSortingEnabled(True)
        self.summary_table.verticalHeader().hide()
        self.splitter.addWidget(self.summary_table)

        # 2. Séparateur avec titre pour le breakdown des mains
        self.separator_widget = QWidget()
        sep_layout = QVBoxLayout(self.separator_widget)
        sep_layout.setContentsMargins(0, 8, 0, 8)
        self.separator_label = QLabel(_("Hand Breakdown"))
        self.separator_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.separator_label.setStyleSheet(
            f"font-weight: bold; text-transform: uppercase; color: {muted}; font-size: 11px;"
        )
        sep_layout.addWidget(self.separator_label)
        self.splitter.addWidget(self.separator_widget)

        # 3. Tableau du bas (Détail par main de départ)
        self.hand_table = QTableView()
        install_table_export(self.hand_table)
        install_cell_colors(self.hand_table)
        self.hand_table.setSortingEnabled(True)
        self.hand_table.verticalHeader().hide()
        self.splitter.addWidget(self.hand_table)

        # Dragged and resized columns survive a refresh and a restart (#944),
        # keyed by stat alias: the model is replaced on every refresh.
        self.summary_columns = ColumnLayout(
            self.summary_table,
            "ring_stats_summary",
            config,
            key_for=lambda logical: self._alias(self.summary_table, logical),
        )
        self.hand_columns = ColumnLayout(
            self.hand_table, "ring_stats_hands", config, key_for=lambda logical: self._alias(self.hand_table, logical)
        )
        for columns in (self.summary_columns, self.hand_columns):
            columns.install_header_menu()

        # Ajustement des proportions du splitter
        self.splitter.setStretchFactor(0, 3)
        self.splitter.setStretchFactor(1, 0)
        self.splitter.setStretchFactor(2, 4)

    @staticmethod
    def _alias(table: QTableView, logical: int) -> str | None:
        model = table.model()
        item = (
            model.horizontalHeaderItem(logical)
            if model is not None and hasattr(model, "horizontalHeaderItem")
            else None
        )
        alias = item.data(Qt.ItemDataRole.UserRole + 10) if item is not None else None
        return str(alias) if alias else None

    def set_summary_model(self, model) -> None:
        """Assigne le modèle de données du tableau récapitulatif des limites."""
        self.summary_table.setModel(model)
        self._polish_table(self.summary_table)
        self.summary_columns.restore()
        self.apply_preset()

    def set_hand_model(self, model) -> None:
        """Assigne le modèle de données du tableau de breakdown des mains."""
        self.hand_table.setModel(model)
        self._polish_table(self.hand_table)
        self.hand_columns.restore()
        self.apply_preset()

    def clear(self) -> None:
        """Remove the rows of both tables; their columns stay as they are."""
        self._remove_rows(self.summary_table)
        self.clear_hand_table()

    def clear_hand_table(self) -> None:
        """Remove the rows of the Hand Breakdown table only."""
        self._remove_rows(self.hand_table)

    @staticmethod
    def _remove_rows(table: QTableView) -> None:
        model = table.model()
        if model is not None:
            model.setRowCount(0)

    def apply_preset(self) -> None:
        """Filtre les colonnes à afficher en fonction du preset sélectionné."""
        preset_name = self.preset_combo.currentData() or ALL_COLUMNS

        presets = {
            "essential": {
                "game",
                "hand",
                "plposition",
                "pname",
                "n",
                "vpip",
                "pfr",
                "pf3",
                "net",
                "bbper100",
                "evnet",
                "evbbper100",
                "luck",
                "evhands",
                "allinhands",
                "evcoverage",
            },
            "preflop": {
                "game",
                "hand",
                "plposition",
                "pname",
                "n",
                "vpip",
                "pfr",
                "rfi",
                "steals",
                "raisetosteal",
                "foldsbtosteal",
                "foldbbtosteal",
                "pf3",
                "pf4",
                "pff3",
                "pff4",
                "car0",
            },
            "postflop": {
                "game",
                "hand",
                "plposition",
                "pname",
                "n",
                "conbet",
                "aggfac",
                "aggfrq",
                "flopen",
                "tnopen",
                "rvopen",
                "flafq",
                "tuafq",
                "rvafq",
                "fl3",
                "tn3",
                "rv3",
            },
            "showdown": {
                "game",
                "hand",
                "plposition",
                "pname",
                "n",
                "saw_f",
                "sawsd",
                "wtsdwsf",
                "wmsf",
                "wmsd",
                "net",
                "bbper100",
                "evnet",
                "evbbper100",
                "luck",
                "evhands",
                "allinhands",
                "evcoverage",
                "rake",
                "variance",
                "stddev",
            },
        }

        preset_cols = presets.get(preset_name, set())

        for table, columns in ((self.summary_table, self.summary_columns), (self.hand_table, self.hand_columns)):
            model = table.model()
            if not model:
                continue

            for col in range(model.columnCount()):
                header_item = model.horizontalHeaderItem(col)
                if not header_item:
                    continue
                alias = header_item.data(Qt.ItemDataRole.UserRole + 10)
                if not alias:
                    continue

                # Every column under "Show all", otherwise only the preset's own.
                if preset_name == ALL_COLUMNS or alias in preset_cols:
                    table.setColumnHidden(col, False)
                else:
                    table.setColumnHidden(col, True)

            # Recalculer les largeurs après masquage, sauf celles choisies (#944)
            with columns.programmatic():
                table.resizeColumnsToContents()
                table.resizeColumnToContents(0)
            columns.apply_saved_widths()
            table.resizeRowsToContents()

    def _polish_table(self, table: QTableView) -> None:
        """Applique des finitions esthétiques de dimensions de colonnes sur le tableau."""
        table.setAlternatingRowColors(True)
        table.setShowGrid(False)

    def refresh_theme(self, colors=None, theme_colors=None) -> None:  # pylint: disable=unused-argument  # shared signature
        """Force la mise à jour des couleurs et bordures lors d'un changement de thème."""
        c = get_theme_palette()
        muted = c.get("muted_text", "#a0aec0")
        self.preset_label.setStyleSheet(
            f"font-weight: bold; color: {muted}; font-size: 11px; text-transform: uppercase; letter-spacing: 0.5px;"
        )
        self.separator_label.setStyleSheet(
            f"font-weight: bold; text-transform: uppercase; color: {muted}; font-size: 11px;"
        )
        self.summary_table.update()
        self.hand_table.update()
