"""Browse the study registry and choose a starting panel on the desktop."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any

from PySide6.QtCore import QSignalBlocker, Qt, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QGridLayout,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QMessageBox,
    QPushButton,
    QSizePolicy,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from fpdb_3_legacy.GuiStudyExplorerDetail import GuiStudyExplorerDetail
from fpdb_3_legacy.GuiStudyExplorerList import GuiStudyExplorerList
from fpdb_3_legacy.i18n import gettext as _
from fpdb_3_legacy.localized_formats import get_format_locale
from fpdb_3_legacy.mixed_game_studies import study_explorer_registry
from fpdb_3_legacy.research_studies import StudyRegistry, StudySpec
from fpdb_3_legacy.research_study_context import ContextDraft, ContextEditor, ContextError
from fpdb_3_legacy.research_study_explorer import StudyExplorerModel, StudySelection
from fpdb_3_legacy.research_study_layouts import StudyLayoutStore
from fpdb_3_legacy.research_study_preferences import DiscoveryMode, DiscoveryPreferences, StudyDiscoveryPreferences
from fpdb_3_legacy.research_study_shortcuts import (
    StudyShortcutStore,
    create_layout_shortcut,
    create_shortcut,
    layout_shortcut_context,
    resolve_layout_shortcut,
    resolve_shortcut,
)
from fpdb_3_legacy.responsive_layout import (
    CollapsibleSection,
    PaneSwitcher,
    ResponsiveSplitter,
    refresh_theme_inks,
)


class GuiStudyExplorer(QWidget):  # pylint: disable=too-many-instance-attributes
    """Keep the catalog controls visible while browsing studies."""

    study_opened = Signal(object)
    differences_requested = Signal()
    advanced_requested = Signal()
    longitudinal_requested = Signal()

    def __init__(
        self, config: Any = None, querylist: Any = None, mainwin: Any = None, db: Any = None,
        *, registry: StudyRegistry | None = None, state_path: str | Path | None = None,
        discovery_path: str | Path | None = None,
    ) -> None:
        super().__init__()
        self.conf, self.sql, self.main_window, self.db = config, querylist, mainwin, db
        if registry is None:
            registry = study_explorer_registry(get_format_locale())
        self.model = StudyExplorerModel(registry, state_path)
        history_path = self.model.history.path
        self.shortcuts = StudyShortcutStore(history_path.with_suffix(".shortcuts.json"))
        self.layout_store = StudyLayoutStore(self.model.registry)
        preference_path = (Path(discovery_path) if discovery_path is not None
                           else history_path.with_suffix(".discovery.json"))
        games = [game.id for game in self.model.games()]
        formats = [fmt.tournament for fmt in self.model.formats()
                   if self.model.studies_for_scope(tournament=fmt.tournament)]
        self.discovery = StudyDiscoveryPreferences(
            preference_path, games=games, formats=formats,
            guided_available=bool(self.model.registry.guided_questions()),
            game_formats={game: [fmt for fmt in formats if self.model.studies_for_scope(game, fmt)] for game in games},
        )
        self._category_id: str | None = None
        self._collection = "all"
        self._mode: DiscoveryMode = "browse"
        self._question_id: str | None = None
        self._selected: StudySpec | None = None
        names = {
            name.strip().casefold(): name.strip()
            for site in getattr(config, "supported_sites", {}).values()
            if isinstance(name := getattr(site, "screen_name", None), str) and name.strip()
        }
        # A player name is unambiguous only when the configured sites agree.
        self.context_editor = ContextEditor(known_hero_name=next(iter(names.values())) if len(names) == 1 else None)
        self._writing_context = False
        self.opened_selection: StudySelection | None = None
        self._opened_via_shortcut = False
        self._ink_sites: list[tuple[QLabel, str, str, bool]] = []
        self._compact = False
        self._build_ui()
        self._restore_discovery()
        self._refresh_navigation()
        self._refresh_studies()

    def _build_ui(self) -> None:  # noqa: PLR0915 - assemble the page and connect its controls
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 10, 12, 10)
        self.title_label = title = QLabel(_("Research · Study Explorer"))
        title.setStyleSheet("font-size: 20px; font-weight: bold;")
        layout.addWidget(title)
        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText(_("Search studies, e.g. c-bet, 3-bet, BB defend…"))
        self.search_edit.setAccessibleName(_("Search studies"))
        self.game_combo = QComboBox()
        self.game_combo.setAccessibleName(_("Game"))
        self.game_combo.setToolTip(_("Filter the study catalog by game."))
        self.game_combo.addItem(_("Any game"), None)
        for game in self.model.games():
            self.game_combo.addItem(f"{game.label} ({game.study_count})", game.id)
        self.format_combo = QComboBox()
        self.format_combo.setAccessibleName(_("Format"))
        self.format_combo.setToolTip(_("Filter the study catalog by format."))
        self.format_combo.addItem(_("Any format"), None)
        for fmt in self.model.formats():
            self.format_combo.addItem(f"{_(fmt.label)} ({fmt.study_count})", fmt.tournament)
        self.toolbar = QGridLayout()
        self._toolbar_compact: bool | None = None
        self.research_menu_button = QToolButton()
        self.research_menu_button.setText(_("Research"))
        self.research_menu_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.research_menu = QMenu(self.research_menu_button)
        self.research_menu_button.setMenu(self.research_menu)
        self.research_menu_button.hide()
        self.discovery_button = QToolButton()
        self.discovery_button.setText(_("Discovery"))
        self.discovery_button.setAccessibleName(_("Discovery preferences"))
        self.discovery_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.discovery_menu = QMenu(self.discovery_button)
        self.discovery_button.setMenu(self.discovery_menu)
        self.browse_mode_action = self.discovery_menu.addAction(_("Browse studies"))
        self.guided_mode_action = self.discovery_menu.addAction(_("Guided questions"))
        for action in (self.browse_mode_action, self.guided_mode_action):
            action.setCheckable(True)
        self.guided_mode_action.setEnabled(self.discovery.guided_available)
        self.browse_mode_action.triggered.connect(lambda: self._set_mode("browse"))
        self.guided_mode_action.triggered.connect(lambda: self._set_mode("guided"))
        self.discovery_menu.addSeparator()
        self.reset_discovery_action = self.discovery_menu.addAction(_("Reset discovery preferences"))
        self.reset_discovery_action.triggered.connect(self._reset_discovery)
        self.saved_layouts_action = self.discovery_menu.addAction(_("Saved layouts…"))
        self.saved_layouts_action.triggered.connect(self._browse_layouts)
        self.save_shortcut_action = self.discovery_menu.addAction(_("Save study shortcut…"))
        self.save_shortcut_action.triggered.connect(self._save_shortcut)
        self.save_layout_shortcut_action = self.discovery_menu.addAction(_("Save layout shortcut…"))
        self.save_layout_shortcut_action.triggered.connect(self._save_layout_shortcut)
        self.open_shortcut_action = self.discovery_menu.addAction(_("Study shortcuts…"))
        self.open_shortcut_action.triggered.connect(self._open_shortcut)
        layout.addLayout(self.toolbar)
        self.discovery_notice = QLabel()
        self.discovery_notice.setWordWrap(True)
        self.discovery_notice.setAccessibleName(_("Discovery preferences"))
        self.discovery_notice.hide()
        layout.addWidget(self.discovery_notice)
        self.advanced_fields = CollapsibleSection(_("Study filters"), expanded=False)
        filters = QGridLayout(self.advanced_fields.body())
        self.table_combo = QComboBox()
        self.table_combo.addItem(_("Any table size"), None)
        self.table_combo.addItem(_("6-max"), [6, 6])
        for size in (2, 3, 4, 5, 7, 8, 9, 10):
            self.table_combo.addItem(_("{size}-max").format(size=size), [size, size])
        self.subject_combo = QComboBox()
        self.subject_combo.addItem(_("Study default"), None)
        self.subject_combo.addItem(_("Hero"), True)
        self.subject_combo.addItem(_("Field"), False)
        self.player_edit = QLineEdit()
        self.player_edit.setPlaceholderText(_("Any player name"))
        self.stake_min_edit = QLineEdit()
        self.stake_min_edit.setPlaceholderText(_("Min BB"))
        self.stake_max_edit = QLineEdit()
        self.stake_max_edit.setPlaceholderText(_("Max BB"))
        self.date_from_edit = QLineEdit()
        self.date_from_edit.setPlaceholderText(_("From YYYY-MM-DD"))
        self.date_to_edit = QLineEdit()
        self.date_to_edit.setPlaceholderText(_("To YYYY-MM-DD"))
        fields = (
            (_("Table"), self.table_combo), (_("Subject"), self.subject_combo),
            (_("Player"), self.player_edit), (_("Min stake"), self.stake_min_edit),
            (_("Max stake"), self.stake_max_edit), (_("From"), self.date_from_edit),
            (_("To"), self.date_to_edit),
        )
        for index, (label, widget) in enumerate(fields):
            widget.setAccessibleName(label)
            filters.addWidget(QLabel(label), index // 4 * 2, index % 4)
            filters.addWidget(widget, index // 4 * 2 + 1, index % 4)
        self.context_error = QLabel()
        self.context_error.setWordWrap(True)
        self.context_error.setAccessibleName(_("Filter validation"))
        filters.addWidget(self.context_error, 4, 0, 1, 4)
        self.fixed_context = QLabel()
        self.fixed_context.setWordWrap(True)
        filters.addWidget(self.fixed_context, 5, 0, 1, 4)
        filter_actions = QHBoxLayout()
        self.apply_filters_button = QPushButton(_("Apply filters"))
        self.cancel_filters_button = QPushButton(_("Cancel"))
        self.reset_filters_button = QPushButton(_("Reset filters"))
        self.remove_filter_button = QPushButton(_("Remove criterion"))
        self.remove_filter_menu = QMenu(self.remove_filter_button)
        self.remove_filter_button.setMenu(self.remove_filter_menu)
        self.apply_filters_button.clicked.connect(self._apply_filters)
        self.cancel_filters_button.clicked.connect(self._cancel_filters)
        self.reset_filters_button.clicked.connect(self._reset_filters)
        for button in (self.apply_filters_button, self.cancel_filters_button, self.reset_filters_button,
                       self.remove_filter_button):
            filter_actions.addWidget(button)
        filters.addLayout(filter_actions, 6, 0, 1, 4)
        layout.addWidget(self.advanced_fields)
        self.navigation_controls = QWidget()
        navigation_controls_layout = QHBoxLayout(self.navigation_controls)
        navigation_controls_layout.setContentsMargins(0, 0, 0, 0)
        navigation_controls_layout.addWidget(QLabel(_("Browse by spot")))
        self.navigation_combo = QComboBox()
        self.navigation_combo.setAccessibleName(_("Study collection and spot"))
        navigation_controls_layout.addWidget(self.navigation_combo, 1)
        self.clear_spot_button = QPushButton(_("All studies"))
        self.clear_spot_button.setAccessibleName(_("Clear spot or collection"))
        self.clear_spot_button.clicked.connect(lambda: self._choose_navigation(("collection", "all")))
        navigation_controls_layout.addWidget(self.clear_spot_button)
        layout.addWidget(self.navigation_controls)
        self.guided_controls = QWidget()
        guided_layout = QHBoxLayout(self.guided_controls)
        guided_layout.setContentsMargins(0, 0, 0, 0)
        guided_layout.addWidget(QLabel(_("Question")))
        self.question_combo = QComboBox()
        self.question_combo.setAccessibleName(_("Guided question"))
        guided_layout.addWidget(self.question_combo, 1)
        self.clear_question_button = QPushButton(_("Clear question"))
        self.clear_question_button.clicked.connect(self._clear_question)
        guided_layout.addWidget(self.clear_question_button)
        layout.addWidget(self.guided_controls)
        self.splitter = ResponsiveSplitter()
        self.navigation_pane = QWidget()
        navigation_layout = QVBoxLayout(self.navigation_pane)
        navigation_layout.setContentsMargins(0, 0, 0, 0)
        navigation_heading = QLabel(_("Browse by spot"))
        navigation_heading.setStyleSheet("font-weight: bold;")
        navigation_layout.addWidget(navigation_heading)
        self.navigation = QListWidget()
        self.navigation.setAccessibleName(_("Study collection and spot"))
        navigation_layout.addWidget(self.navigation, 1)
        self.navigation_pane.setMinimumWidth(140)
        self.navigation_pane.setMaximumWidth(210)
        self.splitter.addWidget(self.navigation_pane)
        self.list_pane = QWidget()
        list_layout = QVBoxLayout(self.list_pane)
        list_layout.setContentsMargins(4, 4, 4, 4)
        self.list_heading = QLabel()
        self.list_heading.setStyleSheet("font-weight: bold;")
        list_layout.addWidget(self.list_heading)
        self.empty_label = QLabel()
        self.empty_label.setWordWrap(True)
        list_layout.addWidget(self.empty_label)
        self.study_rows = GuiStudyExplorerList()
        self.study_list = self.study_rows.list_widget
        list_layout.addWidget(self.study_rows, 1)
        self.splitter.addWidget(self.list_pane)
        self.detail_pane = QWidget()
        detail_layout = QVBoxLayout(self.detail_pane)
        detail_layout.setContentsMargins(4, 4, 4, 4)
        self.back_button = QPushButton(_("Back to studies"))
        self.back_button.clicked.connect(self._back_to_list)
        detail_layout.addWidget(self.back_button)
        self.detail = GuiStudyExplorerDetail()
        detail_layout.addWidget(self.detail, 1)
        self.open_button = self.detail.open_button
        self.splitter.addWidget(self.detail_pane)
        self.splitter.setSizes([170, 390, 600])
        self.pane_switcher = PaneSwitcher(
            self, self.splitter, [self.list_pane, self.detail_pane],
            (_("Studies"), _("Detail")), sizes=(170, 390, 600),
        )
        layout.addWidget(self.pane_switcher.bar)
        layout.addWidget(self.splitter, 1)
        self.footer_widget = QWidget()
        self.footer_widget.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        footer = QHBoxLayout(self.footer_widget)
        footer.setContentsMargins(0, 0, 0, 0)
        self.advanced_button = QPushButton(_("Custom / Advanced Research"))
        self.differences_button = QPushButton(_("Biggest Differences vs Field"))
        self.longitudinal_button = QPushButton(_("Longitudinal Study"))
        self.advanced_button.clicked.connect(self._open_advanced)
        self.differences_button.clicked.connect(self.differences_requested)
        self.longitudinal_button.clicked.connect(self.longitudinal_requested)
        for button in (self.advanced_button, self.differences_button, self.longitudinal_button):
            footer.addWidget(button)
            self.research_menu.addAction(button.text(), button.click)
        footer.addStretch(1)
        layout.addWidget(self.footer_widget)
        self._back_shortcut = QShortcut(QKeySequence(Qt.Key.Key_Escape), self.detail_pane)
        self._back_shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self._back_shortcut.activated.connect(self._back_to_list)
        self.search_edit.textChanged.connect(self._search_changed)
        self.game_combo.currentIndexChanged.connect(self._scope_changed)
        self.format_combo.currentIndexChanged.connect(self._scope_changed)
        self.navigation.currentItemChanged.connect(self._navigation_changed)
        self.navigation_combo.currentIndexChanged.connect(self._combo_changed)
        self.question_combo.currentIndexChanged.connect(self._question_changed)
        self.study_rows.study_selected.connect(self._select_study)
        self.study_rows.study_activated.connect(self._activate_study)
        self.study_list.itemClicked.connect(lambda _item: self._reveal_detail())
        self.study_rows.favorite_toggled.connect(self._toggle_favorite)
        self.detail.open_requested.connect(self._open_selected)
        for widget in (self.table_combo, self.subject_combo):
            widget.currentIndexChanged.connect(self._draft_changed)
        for widget in (
            self.player_edit, self.stake_min_edit, self.stake_max_edit, self.date_from_edit, self.date_to_edit,
        ):
            widget.textChanged.connect(self._draft_changed)
        self._refresh_advanced_summary()
        self._sync_layout()

    def showEvent(self, event) -> None:  # noqa: ANN001, N802  # pylint: disable=invalid-name
        super().showEvent(event)
        self._sync_layout()

    def resizeEvent(self, event) -> None:  # noqa: ANN001, N802  # pylint: disable=invalid-name
        super().resizeEvent(event)
        if hasattr(self, "pane_switcher"):
            self._sync_layout()

    def _sync_layout(self) -> None:
        # Scale the available widths with the actual desktop font metrics.
        unit = max(1.0, self.fontMetrics().height() / 16)
        short = self.height() < int(500 * unit)
        self._sync_toolbar(self.width() < int(900 * unit) and not short)
        compact = self.width() < int(900 * unit) or self.height() < int(540 * unit)
        wide_navigation = self.width() >= int(1180 * unit) and not compact
        compact_footer = short or self.width() < self.footer_widget.sizeHint().width() + 24
        self.title_label.setVisible(not short)
        self.footer_widget.setVisible(not compact_footer)
        self.research_menu_button.setVisible(compact_footer)
        self.navigation_pane.setVisible(wide_navigation and self._mode == "browse")
        self.navigation_controls.setVisible(not wide_navigation and self._mode == "browse")
        self.guided_controls.setVisible(self._mode == "guided")
        if compact and not self._compact:
            focus = QApplication.focusWidget()
            if focus is None or not self.detail_pane.isAncestorOf(focus):
                self.pane_switcher.set_active(0)
        self._compact = compact
        self._back_shortcut.setEnabled(compact)
        self.back_button.setVisible(compact and not short)
        self.pane_switcher.set_switching(compact)
        if not compact:
            self.back_button.hide()

    def _sync_toolbar(self, compact: bool) -> None:
        if compact == self._toolbar_compact:
            return
        self._toolbar_compact = compact
        widgets = (self.search_edit, self.game_combo, self.format_combo, self.research_menu_button,
                   self.discovery_button)
        for widget in widgets:
            self.toolbar.removeWidget(widget)
        if compact:
            self.toolbar.addWidget(self.search_edit, 0, 0, 1, 4)
            for column, widget in enumerate(widgets[1:]):
                self.toolbar.addWidget(widget, 1, column)
        else:
            for column, widget in enumerate(widgets):
                self.toolbar.addWidget(widget, 0, column)
        self.toolbar.setColumnStretch(0, 1)

    def _game(self) -> str | None:
        return self.game_combo.currentData()

    def _tournament(self) -> bool | None:
        return self.format_combo.currentData()

    def _discovery_message(self, message: str = "") -> None:
        self.discovery_notice.setText(message)
        self.discovery_notice.setVisible(bool(message))

    def _restore_discovery(self) -> None:
        restored = self.discovery.load()
        preferences = restored.preferences
        self._mode = preferences.mode
        self._sync_mode()
        with QSignalBlocker(self.game_combo), QSignalBlocker(self.format_combo):
            self.game_combo.setCurrentIndex(max(0, self.game_combo.findData(preferences.game)))
            self.format_combo.setCurrentIndex(max(0, self.format_combo.findData(preferences.tournament)))
        self._refresh_questions()
        reasons = {
            "game-unavailable": _("The saved game is no longer available."),
            "format-unavailable": _("The saved format is unavailable for this game."),
            "guided-unavailable": _("Guided discovery is unavailable. Browsing was restored."),
            "invalid-file": _("Discovery preferences are invalid and were left unchanged."),
            "future-version": _("Discovery preferences use a newer version and were left unchanged."),
            "unreadable": _("Discovery preferences could not be read."),
        }
        self._discovery_message(" ".join(reasons[reason] for reason in restored.reasons if reason in reasons))

    def _save_discovery(self) -> None:
        preferences = DiscoveryPreferences(self._game(), self._tournament(), self._mode)
        try:
            saved = self.discovery.save(preferences)
        except ValueError:
            self._discovery_message(_("This game and format combination cannot be saved."))
            return
        self._discovery_message("" if saved else _("Discovery preferences could not be saved."))

    def _reset_discovery(self) -> None:
        with QSignalBlocker(self.game_combo), QSignalBlocker(self.format_combo):
            self.game_combo.setCurrentIndex(0)
            self.format_combo.setCurrentIndex(0)
        self._mode = "browse"
        self._question_id = None
        self._sync_mode()
        self._scope_changed(save=False)
        saved = self.discovery.reset()
        self._discovery_message("" if saved else _("Discovery preferences could not be saved."))

    def _scope_changed(self, *_args, save: bool = True) -> None:
        if self._category_id and not self.model.studies_for_category(self._category_id, self._game(), self._tournament()):
            self._category_id = None
        self._refresh_navigation()
        self._refresh_questions()
        self._refresh_studies()
        self._show_results_for_input()
        if save:
            self._save_discovery()

    def _search_changed(self) -> None:
        self._refresh_studies()
        self._show_results_for_input()

    def _sync_mode(self) -> None:
        self.browse_mode_action.setChecked(self._mode == "browse")
        self.guided_mode_action.setChecked(self._mode == "guided")
        self._refresh_questions()
        self._sync_layout()

    def _set_mode(self, mode: DiscoveryMode) -> None:
        if mode == "guided" and not self.discovery.guided_available:
            return
        self._mode = mode
        self._sync_mode()
        self._refresh_studies()
        self._show_results_for_input()
        self._save_discovery()

    def _refresh_questions(self) -> None:
        questions = self.model.registry.guided_questions(game=self._game(), tournament=self._tournament())
        if self._question_id not in {question.id for question in questions}:
            self._question_id = None
        with QSignalBlocker(self.question_combo):
            self.question_combo.clear()
            self.question_combo.addItem(_("All questions"), None)
            for question in questions:
                self.question_combo.addItem(f"{_(question.label)} · {question.count}", question.id)
            self.question_combo.setCurrentIndex(max(0, self.question_combo.findData(self._question_id)))
        self.clear_question_button.setEnabled(self._question_id is not None)

    def _question_changed(self, _index: int) -> None:
        self._question_id = self.question_combo.currentData()
        self.clear_question_button.setEnabled(self._question_id is not None)
        self._refresh_studies()
        self._show_results_for_input()

    def _clear_question(self) -> None:
        self.question_combo.setCurrentIndex(0)
        self.question_combo.setFocus()

    def _show_results_for_input(self) -> None:
        # An explicit catalog edit returns to results without stealing focus
        # from the search or filter control being edited.
        if self._compact:
            self.pane_switcher.set_active(0)

    def _refresh_navigation(self) -> None:
        scope = self.model.studies_for_scope(self._game(), self._tournament())
        entries = [
            (_("All studies"), ("collection", "all"), len(scope)),
            (_("Favorites"), ("collection", "favorites"),
             len(self.model.browse_rows(game=self._game(), tournament=self._tournament(), collection="favorites"))),
            (_("Recent"), ("collection", "recent"),
             len(self.model.browse_rows(game=self._game(), tournament=self._tournament(), collection="recent"))),
        ]
        entries.extend((category.label, ("category", category.id), category.study_count)
                       for category in self.model.categories(self._game(), self._tournament()) if category.study_count)
        active = ("category", self._category_id) if self._category_id else ("collection", self._collection)
        self.clear_spot_button.setEnabled(active != ("collection", "all"))
        self.navigation_combo.setToolTip(_("Counts reflect the selected game and format."))
        self.navigation.setToolTip(_("Counts reflect the selected game and format."))
        scroll = self.navigation.verticalScrollBar().value()
        with QSignalBlocker(self.navigation), QSignalBlocker(self.navigation_combo):
            self.navigation.clear()
            self.navigation_combo.clear()
            for label, key, count in entries:
                text = f"{label}  ·  {count}"
                item = QListWidgetItem(text)
                item.setData(Qt.ItemDataRole.UserRole, key)
                self.navigation.addItem(item)
                self.navigation_combo.addItem(text, key)
                if key == active:
                    self.navigation.setCurrentItem(item)
                    self.navigation_combo.setCurrentIndex(self.navigation.count() - 1)
            self.navigation.verticalScrollBar().setValue(scroll)

    def _navigation_changed(self, current: QListWidgetItem | None, _previous: QListWidgetItem | None) -> None:
        if current:
            self._choose_navigation(current.data(Qt.ItemDataRole.UserRole))

    def _combo_changed(self, index: int) -> None:
        if index >= 0:
            self._choose_navigation(self.navigation_combo.itemData(index))

    def _choose_navigation(self, key: tuple[str, str]) -> None:
        kind, value = key
        self._category_id = value if kind == "category" else None
        self._collection = value if kind == "collection" else "all"
        self._refresh_navigation()
        self._refresh_studies()
        self._show_results_for_input()

    def _refresh_studies(self) -> None:
        previous = self._selected.id if self._selected else None
        rows = self.model.browse_rows(
            self.search_edit.text(), self._category_id if self._mode == "browse" else None,
            self._game(), self._tournament(), self._collection if self._mode == "browse" else "all",
            self._question_id if self._mode == "guided" else None,
        )
        self.study_rows.set_rows(rows, previous)
        self.list_heading.setText(_("Studies · {count}").format(count=len(rows)))
        self.empty_label.setVisible(not rows)
        if not rows:
            if self._mode == "guided":
                self.empty_label.setText(_("No matching studies. Change the search or spot.") + " " + _("Clear question"))
            elif self._collection != "all":
                self.empty_label.setText(_("No studies in this view. Change the search or choose All studies."))
            else:
                self.empty_label.setText(_("No matching studies. Change the search or spot."))
        study_id = self.study_rows.selected_id()
        if study_id != previous or study_id is None:
            self._select_study(study_id)
        else:
            self._refresh_selection()

    def _select_study(self, study_id: str | None) -> None:
        self._selected = self.model.registry.get(study_id) if study_id else None
        self._refresh_selection()

    def _activate_study(self, study_id: str) -> None:
        self._select_study(study_id)
        self._reveal_detail()

    def _reveal_detail(self) -> None:
        if self._compact and self._selected:
            self.pane_switcher.set_active(1)
            self.detail.panels.setFocus()

    def _back_to_list(self) -> None:
        if self._compact and self.pane_switcher.active() == 1:
            self.pane_switcher.set_active(0)
            self.study_list.setFocus()

    def _context_filters(self) -> dict[str, Any]:
        return {"game": self._game(), "tournament": self._tournament(), **self.context_editor.applied.filters()}

    def _draft_changed(self, *_args) -> None:
        if self._writing_context:
            return
        table = self.table_combo.currentData()
        self.context_editor.draft = ContextDraft(
            table_size=table[0] if table else None, hero=self.subject_combo.currentData(),
            player=self.player_edit.text(), stake_min=self.stake_min_edit.text(),
            stake_max=self.stake_max_edit.text(), date_from=self.date_from_edit.text(),
            date_to=self.date_to_edit.text(),
        )
        self.context_error.clear()
        self._update_filter_actions()

    def _update_filter_actions(self) -> None:
        dirty = self.context_editor.dirty
        self.apply_filters_button.setEnabled(dirty)
        self.cancel_filters_button.setEnabled(dirty)
        self.remove_filter_button.setEnabled(bool(self.context_editor.applied.filters()) and not dirty)
        self.detail.set_pending_filters(dirty)
        if dirty:
            self._refresh_advanced_summary()
            summary = self.advanced_fields.summary()
            self.advanced_fields.set_summary(" · ".join(filter(None, (summary, _("Unapplied changes")))))
        else:
            self._refresh_selection()
            self._refresh_advanced_summary()

    def _apply_filters(self) -> None:
        try:
            self.context_editor.apply()
        except ContextError as error:
            reasons = {
                "invalid-number": _("Enter a finite, non-negative number."),
                "ambiguous-number": _("Use an unambiguous decimal number."),
                "invalid-date": _("Enter a valid date in YYYY-MM-DD format."),
                "reversed-range": _("The end of the range must be on or after the start."),
                "incompatible-side": _("The player and subject selection are incompatible."),
                "locked-table": _("This table size is fixed by the study."),
            }
            self.context_error.setText(reasons.get(error.reason, _("Check the selected filter.")))
            fields = {"stake_min": self.stake_min_edit, "stake_max": self.stake_max_edit,
                      "date_from": self.date_from_edit, "date_to": self.date_to_edit,
                      "player": self.player_edit, "table_size": self.table_combo, "hero": self.subject_combo}
            if field := fields.get(error.field):
                field.setFocus()
            return
        self._sync_context_fields()

    def _sync_context_fields(self) -> None:
        draft = self.context_editor.draft
        self._writing_context = True
        try:
            self.table_combo.setCurrentIndex(self.table_combo.findData([draft.table_size, draft.table_size])
                                             if draft.table_size else 0)
            self.subject_combo.setCurrentIndex(self.subject_combo.findData(draft.hero))
            for widget, value in ((self.player_edit, draft.player), (self.stake_min_edit, draft.stake_min),
                                  (self.stake_max_edit, draft.stake_max), (self.date_from_edit, draft.date_from),
                                  (self.date_to_edit, draft.date_to)):
                widget.setText(value)
        finally:
            self._writing_context = False
        self.context_error.clear()
        self._refresh_advanced_summary()
        self._update_filter_actions()

    def _cancel_filters(self) -> None:
        self.context_editor.cancel()
        self._sync_context_fields()

    def _reset_filters(self) -> None:
        self.context_editor.reset()
        self._sync_context_fields()

    def _remove_filter(self, criterion: str) -> None:
        if self.context_editor.dirty:
            return
        self.context_editor.remove(criterion)
        self._sync_context_fields()

    def _refresh_advanced_summary(self) -> None:
        filters = self._context_filters()
        values = []
        if filters.get("max_seats") is not None:
            values.append(_("{size}-max").format(size=filters["max_seats"][0]))
        if filters.get("hero") is not None:
            values.append(_("Hero") if filters["hero"] else _("Field"))
        if filters.get("player"):
            values.append(_("Player: {player}").format(player=filters["player"]))
        if filters.get("stake_bb") is not None:
            low, high = filters["stake_bb"]
            values.append(f"{low if low is not None else '—'}–{high if high is not None else '—'} BB")
        if filters.get("date_from") or filters.get("date_to"):
            applied = self.context_editor.applied
            values.append(f"{applied.date_from or '—'} → {applied.date_to or '—'}")
        self.advanced_fields.set_summary(" · ".join(values))
        self.remove_filter_menu.clear()
        labels = {"max_seats": _("Table"), "hero": _("Subject"), "player": _("Player"),
                  "stake_bb": _("Stake"), "date_from": _("From"), "date_to": _("To")}
        for criterion in self.context_editor.applied.filters():
            action = self.remove_filter_menu.addAction(labels[criterion])
            action.triggered.connect(lambda _checked=False, key=criterion: self._remove_filter(key))
        self.remove_filter_button.setEnabled(bool(self.context_editor.applied.filters()) and not self.context_editor.dirty)

    def _preview_selection(self) -> StudySelection | None:
        if self._selected is None:
            return None
        return self.model.open_study(self._selected.id, context_filters=self._context_filters(), remember=False)

    def _refresh_selection(self) -> None:
        if hasattr(self, "detail"):
            self.detail.set_selection(self._preview_selection(), self.model.breadcrumbs(self._selected) if self._selected else ())
            if self.context_editor.dirty:
                self.open_button.setEnabled(False)
            fixed = self._selected.base_filters.get("max_seats") if self._selected else None
            description = _("Study-defined constraints remain in effect.") if self._selected else ""
            if fixed:
                size = fixed[0] if isinstance(fixed, (list, tuple)) and len(fixed) == 2 and fixed[0] == fixed[1] else fixed
                description += " " + _("Study requires table size: {size}").format(size=size)
            self.fixed_context.setText(description)
            self.fixed_context.setVisible(bool(description))

    def selected_panel_id(self) -> str | None:
        return self.detail.selected_panel_id()

    def opened_panel_id(self) -> str | None:
        """Use the target study's default panel for shortcuts."""
        return None if self._opened_via_shortcut else self.selected_panel_id()

    def _browse_layouts(self) -> None:
        from .GuiStudyLayouts import browse_layouts  # noqa: PLC0415

        browse_layouts(self, self.model.registry, self.conf, self.sql, self.main_window, self.db)

    def _save_shortcut(self) -> None:
        if self._selected is None:
            return
        label, accepted = QInputDialog.getText(self, _("Study shortcut"), _("Shortcut name"))
        if not accepted:
            return
        room, accepted = QInputDialog.getText(self, _("Study shortcut"), _("Room name (optional)"))
        if not accepted:
            return
        fmt = self._tournament()
        try:
            shortcut = create_shortcut(self.model.registry, self._selected.id, label, room=room.strip() or None,
                                       study_format=None if fmt is None else "tournament" if fmt else "cash")
            self.shortcuts.save(shortcut)
        except (ValueError, OSError) as exc:
            QMessageBox.warning(self, _("Study shortcut"), str(exc))

    def _open_shortcut(self) -> None:
        try:
            entries = self.shortcuts.read()
            if not entries:
                QMessageBox.information(self, _("Study shortcuts"), _("No study shortcuts saved."))
                return
            labels = [f"{item.label} [{item.id}]" for item in entries]
            label, accepted = QInputDialog.getItem(self, _("Study shortcuts"), _("Choose a shortcut"), labels, 0, False)
            if not accepted:
                return
            shortcut = entries[labels.index(label)]
            if shortcut.layout_id:
                from .GuiStudyLayouts import show_layout_window  # noqa: PLC0415

                rooms = self._shortcut_rooms() if shortcut.room else ()
                layout = resolve_layout_shortcut(shortcut, self.layout_store, available_rooms=rooms)
                context = layout_shortcut_context(shortcut, layout, self.model.registry, available_rooms=rooms)
                options = {"context_filters": context} if context else {}
                show_layout_window(self, layout, self.model.registry, self.conf, self.sql, self.main_window, self.db,
                                   **options)
                return
            rooms = self._shortcut_rooms() if shortcut.room else ()
            selection = resolve_shortcut(shortcut, self.model, available_rooms=rooms)
        except (ValueError, OSError) as exc:
            QMessageBox.warning(self, _("Study shortcuts"), str(exc))
            return
        self.opened_selection = selection
        self._opened_via_shortcut = True
        self.study_opened.emit(selection)

    def _save_layout_shortcut(self) -> None:
        try:
            names = sorted(self.layout_store.read())
            if not names:
                QMessageBox.information(self, _("Study shortcuts"), _("No local layouts saved."))
                return
            name, accepted = QInputDialog.getItem(self, _("Study shortcut"), _("Choose a layout"), names, 0, False)
            if not accepted:
                return
            layout_id = self.layout_store.id_for_name(name)
            existing = next((item for item in self.shortcuts.read() if item.layout_id == layout_id), None)
            if existing and QMessageBox.question(
                self, _("Replace shortcut?"), _("A shortcut for this layout already exists. Replace it?")
            ) != QMessageBox.StandardButton.Yes:
                return
            label, accepted = QInputDialog.getText(self, _("Study shortcut"), _("Shortcut name"))
            if not accepted:
                return
            room, accepted = QInputDialog.getText(self, _("Study shortcut"), _("Room name (optional)"))
            if not accepted:
                return
            formats = [_("Any format"), _("Cash"), _("Tournament")]
            selected, accepted = QInputDialog.getItem(self, _("Study shortcut"), _("Format"), formats, 0, False)
            if accepted:
                study_format = (None, "cash", "tournament")[formats.index(selected)]
                shortcut = create_layout_shortcut(self.layout_store, layout_id, label,
                                                  room=room.strip() or None, study_format=study_format)
                if existing:
                    shortcut = replace(shortcut, id=existing.id)
                self.shortcuts.save(shortcut, replace_existing=existing is not None)
        except (ValueError, OSError) as exc:
            QMessageBox.warning(self, _("Study shortcuts"), str(exc))

    def _shortcut_rooms(self) -> tuple[str, ...]:
        if self.db is None:
            raise ValueError(_("Room verification requires an open database."))
        try:
            cursor = self.db.get_cursor()
            try:
                cursor.execute("SELECT name FROM Sites")
                return tuple(row[0] for row in cursor.fetchall())
            finally:
                cursor.close()
        except Exception as exc:
            raise ValueError(_("Unable to verify the requested room.")) from exc

    def _open_selected(self) -> None:
        if (self._selected is None or self.selected_panel_id() is None
                or self.context_editor.dirty):
            return
        selection = self.model.open_study(self._selected.id, context_filters=self._context_filters())
        if not selection.available:
            self._refresh_selection()
            return
        self.opened_selection = selection
        self._opened_via_shortcut = False
        self.study_opened.emit(selection)
        self._refresh_navigation()
        if self._collection == "recent":
            self._refresh_studies()
            if self.study_list.currentItem() is not None:
                self.study_list.scrollToItem(self.study_list.currentItem())

    def _toggle_favorite(self, study_id: str) -> None:
        favorite = self.model.toggle_favorite(study_id)
        self.study_rows.set_favorite(study_id, favorite)
        self._refresh_navigation()
        if self._collection == "favorites":
            self._refresh_studies()

    def _open_advanced(self) -> None:
        self.advanced_requested.emit()
        if self.main_window is not None and hasattr(self.main_window, "tab_research_browser"):
            self.main_window.tab_research_browser(None)

    def refresh_theme(self, colors=None, _theme_colors=None) -> None:
        refresh_theme_inks(self._ink_sites, colors)
        self.detail.refresh_theme(colors)


__all__ = ["GuiStudyExplorer"]
