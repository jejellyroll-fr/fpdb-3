import json
from dataclasses import replace

import pytest

from fpdb_3_legacy.mixed_game_studies import study_explorer_registry
from fpdb_3_legacy.research_studies import StudyRegistry
from fpdb_3_legacy.research_study_explorer import StudyExplorerModel
from fpdb_3_legacy.research_study_layouts import StudyLayoutStore, encode_layout, layout_from_model, open_layout
from fpdb_3_legacy.research_study_shortcuts import (
    StudyShortcutStore,
    create_layout_shortcut,
    create_shortcut,
    layout_shortcut_context,
    resolve_layout_shortcut,
    resolve_shortcut,
)


def test_local_shortcuts_use_ids_and_refuse_missing_dependencies(tmp_path):
    registry = study_explorer_registry()
    study = next(s for s in registry.studies if s.id == "mtt_preflop_rfi")
    other = next(s for s in registry.studies if s.id != study.id)
    first = create_shortcut(registry, study.id, "Same name", room="PokerStars.COM", study_format="tournament")
    second = create_shortcut(registry, other.id, "Same name", study_format="tournament")
    store = StudyShortcutStore(tmp_path / "shortcuts.json")
    store.save(first)
    store.save(second)
    store.save(replace(first, label="Renamed"), replace_existing=True)
    with pytest.raises(ValueError, match="already exists"):
        store.save(second)
    restored = {item.id: item for item in StudyShortcutStore(store.path).read()}
    assert len(restored) == 2 and restored[first.id].label == "Renamed"
    explorer = StudyExplorerModel(registry, state_path=tmp_path / "history.json")
    with pytest.raises(ValueError, match="room is unavailable"):
        resolve_shortcut(restored[first.id], explorer)
    selection = resolve_shortcut(restored[first.id], explorer, available_rooms=("PokerStars.COM",))
    assert selection.study.id == study.id
    assert selection.effective_filters["site"] == "PokerStars.COM"
    assert selection.effective_filters["tournament"] is True
    assert not (tmp_path / "history.json").exists()
    missing = StudyExplorerModel(StudyRegistry(tuple(s for s in registry.studies if s.id != study.id)),
                                 state_path=tmp_path / "history.json")
    with pytest.raises(ValueError, match="dependency is missing"):
        resolve_shortcut(first, missing, available_rooms=("PokerStars.COM",))
    with pytest.raises(ValueError, match="dependency has changed"):
        resolve_shortcut(replace(first, dependency="sha256:" + "0" * 64), explorer, available_rooms=("PokerStars.COM",))


def test_shortcuts_do_not_restore_private_filters_or_duplicate_ids(tmp_path):
    registry = study_explorer_registry()
    first = create_shortcut(registry, registry.studies[0].id, "Local")
    store = StudyShortcutStore(tmp_path / "shortcuts.json")
    store.save(first)
    data = store.path.read_text()
    assert all(key not in data for key in ('"hero"', '"player"', '"hand_id"', '"cohort"'))
    entries = json.loads(data)
    entries.append(entries[0])
    store.path.write_text(json.dumps(entries))
    with pytest.raises(ValueError, match="Duplicate shortcut ID"):
        store.read()


def test_duplicate_targets_are_rejected_without_changing_the_store(tmp_path):
    registry = study_explorer_registry()
    study = registry.studies[0]
    store = StudyShortcutStore(tmp_path / "shortcuts.json")
    first = create_shortcut(registry, study.id, "First", room="PokerStars.COM", study_format="cash")
    store.save(first)
    original = store.path.read_bytes()
    duplicate = create_shortcut(registry, study.id, "Another label", room="PokerStars.COM", study_format="cash")
    with pytest.raises(ValueError, match="target already exists"):
        store.save(duplicate)
    assert store.path.read_bytes() == original
    other = create_shortcut(registry, study.id, "First", room="PokerStars.FR", study_format="cash")
    store.save(other)
    original = store.path.read_bytes()
    with pytest.raises(ValueError, match="target already exists"):
        store.save(replace(other, room=first.room), replace_existing=True)
    assert store.path.read_bytes() == original
    store.save(replace(first, label="Renamed"), replace_existing=True)
    assert {item.id: item.label for item in store.read()} == {first.id: "Renamed", other.id: "First"}


def test_layout_shortcut_survives_rename_and_refuses_changed_definition(tmp_path):
    from fpdb_3_legacy.GuiStudyLayouts import default_layout

    registry = study_explorer_registry()
    layout = default_layout(registry, "mtt_preflop_rfi", "Original")
    store = StudyLayoutStore(registry, tmp_path / "layouts.json")
    # Existing name-indexed stores remain readable and receive stable IDs.
    store.path.write_text(json.dumps({"original": encode_layout(layout, registry)}))
    layout_id = store.id_for_name("Original")
    shortcut = create_layout_shortcut(store, layout_id, "My layout")
    store.save(replace(layout, name="Renamed"), overwrite=True, layout_id=layout_id)
    assert store.id_for_name("Renamed") == layout_id
    assert resolve_layout_shortcut(shortcut, store).name == "Renamed"
    assert "layout_id" not in encode_layout(store.load_id(layout_id), registry)
    store.save(replace(layout, name="Renamed", min_sample=99), overwrite=True)
    with pytest.raises(ValueError, match="dependency has changed"):
        resolve_layout_shortcut(shortcut, store)
    store.save(replace(layout, name="Copy"))
    assert store.id_for_name("Copy") != layout_id


def test_layout_shortcut_keeps_room_and_format_local_and_refuses_missing_room(tmp_path):
    from fpdb_3_legacy.GuiStudyLayouts import default_layout

    registry = study_explorer_registry()
    layout = default_layout(registry, "mtt_preflop_rfi", "Original")
    store = StudyLayoutStore(registry, tmp_path / "layouts.json")
    store.save(layout)
    layout_id = store.id_for_name("Original")
    shortcut = create_layout_shortcut(store, layout_id, "Local", room="PokerStars.COM", study_format="tournament")
    with pytest.raises(ValueError, match="room is unavailable"):
        resolve_layout_shortcut(shortcut, store)
    resolved = resolve_layout_shortcut(shortcut, store, available_rooms=("PokerStars.COM",))
    context = layout_shortcut_context(shortcut, resolved, registry, available_rooms=("PokerStars.COM",))
    assert context == {"site": "PokerStars.COM", "tournament": True}
    model = open_layout(resolved, registry, context_filters=context)
    assert model.base_filters["site"] == "PokerStars.COM"
    assert all(model.panel(panel.id).query.filters["site"] == "PokerStars.COM" for panel in resolved.panels)
    with pytest.raises(ValueError, match="personal study context"):
        layout_from_model(model, "Portable")
    assert "PokerStars.COM" not in encode_layout(resolved, registry)
    with pytest.raises(ValueError, match="conflicts"):
        create_layout_shortcut(store, layout_id, "Wrong format", study_format="cash")


@pytest.mark.qt
def test_shortcut_menu_resolves_only_on_explicit_open(qtbot, tmp_path, monkeypatch):
    import fpdb_3_legacy.GuiStudyExplorer as gui

    queries = []

    class Cursor:
        def execute(self, query):
            queries.append(query)

        def fetchall(self):
            return [("PokerStars.COM",)]

        def close(self):
            pass

    class Database:
        def get_cursor(self):
            return Cursor()

    widget = gui.GuiStudyExplorer(db=Database(), state_path=tmp_path / "history.json")
    qtbot.addWidget(widget)
    widget._select_study("mtt_preflop_rfi")
    answers = iter([("My study", True), ("PokerStars.COM", True)])
    monkeypatch.setattr(gui.QInputDialog, "getText", lambda *args: next(answers))
    monkeypatch.setattr(gui.QInputDialog, "getItem", lambda _parent, _title, _label, items, *_: (items[0], True))
    opened = []
    widget.study_opened.connect(opened.append)
    monkeypatch.setattr(widget, "selected_panel_id", lambda: "previous-panel")
    panels = []
    widget.study_opened.connect(lambda _selection: panels.append(widget.opened_panel_id()))
    widget._save_shortcut()
    assert not queries and not opened
    widget._open_shortcut()
    assert queries == ["SELECT name FROM Sites"]
    assert opened[0].effective_filters["site"] == "PokerStars.COM"
    assert panels == [None]


@pytest.mark.qt
def test_layout_shortcut_menu_opens_the_saved_layout(qtbot, tmp_path, monkeypatch):
    import fpdb_3_legacy.GuiStudyExplorer as gui
    import fpdb_3_legacy.GuiStudyLayouts as layouts_gui

    registry = study_explorer_registry()
    widget = gui.GuiStudyExplorer(registry=registry, state_path=tmp_path / "history.json")
    qtbot.addWidget(widget)
    widget.layout_store = StudyLayoutStore(registry, tmp_path / "layouts.json")
    layout = layouts_gui.default_layout(registry, "mtt_preflop_rfi", "Original")
    widget.layout_store.save(layout)
    layout_id = widget.layout_store.id_for_name("Original")
    monkeypatch.setattr(gui.QInputDialog, "getText", lambda _parent, _title, label: (
        "" if "Room" in label else "Shortcut", True
    ))
    monkeypatch.setattr(gui.QInputDialog, "getItem", lambda _parent, _title, _label, items, *_: (items[0], True))
    widget._save_layout_shortcut()
    original = widget.shortcuts.read()[0]
    monkeypatch.setattr(gui.QMessageBox, "question", lambda *args: gui.QMessageBox.StandardButton.Yes)
    widget._save_layout_shortcut()
    assert [item.id for item in widget.shortcuts.read()] == [original.id]
    library = layouts_gui.StudyLayoutLibrary(widget.layout_store)
    qtbot.addWidget(library)
    monkeypatch.setattr(gui.QInputDialog, "getText", lambda *args, **kwargs: ("Renamed", True))
    library.rename_selected()
    assert widget.layout_store.id_for_name("Renamed") == layout_id
    opened = []
    monkeypatch.setattr(layouts_gui, "show_layout_window", lambda _owner, selected, *_: opened.append(selected))
    widget._open_shortcut()
    assert opened == [replace(layout, name="Renamed")]


@pytest.mark.qt
def test_filtered_layout_shortcut_checks_room_only_when_opened(qtbot, tmp_path, monkeypatch):
    import fpdb_3_legacy.GuiStudyExplorer as gui
    import fpdb_3_legacy.GuiStudyLayouts as layouts_gui

    queries = []

    class Cursor:
        def execute(self, query):
            queries.append(query)

        def fetchall(self):
            return [("PokerStars.COM",)]

        def close(self):
            pass

    class Database:
        def get_cursor(self):
            return Cursor()

    registry = study_explorer_registry()
    widget = gui.GuiStudyExplorer(registry=registry, db=Database(), state_path=tmp_path / "history.json")
    qtbot.addWidget(widget)
    widget.layout_store = StudyLayoutStore(registry, tmp_path / "layouts.json")
    widget.shortcuts = StudyShortcutStore(tmp_path / "shortcuts.json")
    layout = layouts_gui.default_layout(registry, "mtt_preflop_rfi", "Original")
    widget.layout_store.save(layout)
    shortcut = create_layout_shortcut(widget.layout_store, widget.layout_store.id_for_name("Original"),
                                      "Local", room="PokerStars.COM", study_format="tournament")
    widget.shortcuts.save(shortcut)
    assert not queries
    monkeypatch.setattr(gui.QInputDialog, "getItem", lambda _p, _t, _l, items, *_: (items[0], True))
    opened = []
    monkeypatch.setattr(layouts_gui, "show_layout_window", lambda *args, **kwargs: opened.append((args[1], kwargs)))
    widget._open_shortcut()
    assert queries == ["SELECT name FROM Sites"]
    assert opened == [(layout, {"context_filters": {"site": "PokerStars.COM", "tournament": True}})]
