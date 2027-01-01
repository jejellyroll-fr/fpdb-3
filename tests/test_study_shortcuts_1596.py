import json
from dataclasses import replace

import pytest

from fpdb_3_legacy.mixed_game_studies import study_explorer_registry
from fpdb_3_legacy.research_studies import StudyRegistry
from fpdb_3_legacy.research_study_explorer import StudyExplorerModel
from fpdb_3_legacy.research_study_shortcuts import StudyShortcutStore, create_shortcut, resolve_shortcut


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
