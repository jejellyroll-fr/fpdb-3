"""Study layouts resolve independently installed stat packs in offline profiles."""

import json
from dataclasses import replace

import pytest

from fpdb_3_legacy import analytics_definitions, pack_gallery, stat_editor, stat_packs, study_layout_gallery
from fpdb_3_legacy.mixed_game_studies import study_explorer_registry
from fpdb_3_legacy.research_study_dashboard import StudyDashboardModel
from fpdb_3_legacy.research_study_explorer import StudyExplorerModel
from fpdb_3_legacy.research_study_layouts import layout_from_model, open_layout
from tests.helpers import pack_gallery as gallery_fixtures


def _draft(**filters):
    return {"name": "user.editor.control.stat", "metric": "frequency",
            "filters": {"game": "holdem", "street": "preflop", **filters},
            "numerator": {"action_taken": "raises"},
            "display": {"label": {"en": "Control", "fr": "Contrôle"}, "format": "percentage", "min_sample": 10}}


def test_custom_stat_layout_requires_matching_enabled_pack(tmp_path):
    source = tmp_path / "source"
    pack = stat_editor.save_draft(_draft(), "control", source)
    archive = tmp_path / "control.fpdbstats"
    stat_packs.export_pack(pack.id, archive, source)
    registry = study_explorer_registry(packs_dir=source)
    study = registry.get("stat-user.editor.control.stat")
    assert study.pack == pack.id and len(study.panels) == 2
    model = StudyDashboardModel(StudyExplorerModel(registry).open_study(study.id, remember=False))
    layout = layout_from_model(model, "Synthetic control")
    data = study_layout_gallery.package_bytes(layout, "example.study", "1.0.0", registry=registry)
    assert b"user.editor.control.stat" in data
    package = tmp_path / "example.fpdbstudypack"
    package.write_bytes(data)
    raw = pack_gallery.index_entry(package, pack_id="example.study", kind="study", name="Control",
                                   version="1.0.0", author="Example", license="AGPL-3.0-or-later")
    entry = pack_gallery.parse_index(json.dumps({"schema": pack_gallery.INDEX_SCHEMA, "version": 1,
                                                  "packs": [raw]})).entries[0]
    target, record = tmp_path / "offline", tmp_path / "record.json"
    with pytest.raises(pack_gallery.GalleryError, match="Missing study"):
        pack_gallery.install_entry(entry, package, config_doc=None, record=record, packs_dir=target)
    assert not study_layout_gallery.package_path(entry.id, target).exists()
    stat_packs.install_pack(archive, target)
    pack_gallery.install_entry(entry, package, config_doc=None, record=record, packs_dir=target)
    assert study_layout_gallery.installed_layouts(target) == ((entry.id, layout),)
    restored = study_explorer_registry(packs_dir=target)
    assert open_layout(layout, restored).panel_ids() == ("overview", "hands")
    changed = {**_draft(), "numerator": {"action_taken": "calls"}}
    stat_editor.save_draft(changed, "control", target, replace=True)
    assert not study_layout_gallery.installed_layouts(target)
    assert pack_gallery.package_problems_for(entry, data, packs_dir=target)


def test_private_custom_stat_cannot_be_shared(tmp_path):
    stat_editor.save_draft(_draft(player="private-player"), "control", tmp_path)
    registry = study_explorer_registry(packs_dir=tmp_path)
    model = StudyDashboardModel(StudyExplorerModel(registry).open_study(
        "stat-user.editor.control.stat", remember=False,
    ))
    layout = layout_from_model(model, "Private")
    with pytest.raises(ValueError, match="Private study dependencies"):
        study_layout_gallery.package_bytes(layout, "example.private", "1.0.0", registry=registry)


def test_installed_stat_fragments_match_study_queries(tmp_path):
    archive = gallery_fixtures.stat_pack(tmp_path, "example.stats")
    pack = stat_packs.install_pack(archive, tmp_path / "packs")
    registry = study_explorer_registry(packs_dir=tmp_path / "packs")
    fragments = {**analytics_definitions.FILTER_FRAGMENTS, **pack.fragments}
    dashboard = registry.get(f"stats-{pack.id}")
    assert len(dashboard.panels) == len(pack.definitions) == 2
    model = StudyDashboardModel(StudyExplorerModel(registry).open_study(dashboard.id, remember=False))
    layout = layout_from_model(model, "Two statistics")
    data = study_layout_gallery.package_bytes(layout, "example.multi", "1.0.0", registry=registry)
    assert study_layout_gallery.read_package(data, registry=registry)[2] == layout
    for definition in pack.definitions:
        expected = analytics_definitions.resolve_query(definition, fragments=fragments).resolved()
        study = registry.get(f"stat-{definition.name}")
        actual = study.panel("overview").query.resolved()
        assert actual == expected
        assert dashboard.panel(definition.name).query.resolved() == expected


def test_grouped_stat_and_dashboard_context(tmp_path, monkeypatch):
    pack = stat_editor.save_draft(_draft(), "control", tmp_path)
    original = pack.definitions[0]
    grouped = replace(original, group_by=("position",))
    second = replace(grouped, name="user.editor.control.other")
    monkeypatch.setattr(stat_packs, "enabled_packs", lambda _root: (replace(pack, definitions=(grouped, second)),))
    registry = study_explorer_registry(packs_dir=tmp_path)
    study = registry.get(f"stat-{grouped.name}")
    dashboard = registry.get(f"stats-{pack.id}")
    assert study.panel("overview").query.group_by == ("position",)
    assert study.panel("hands").query.group_by == ()
    assert dashboard.panel(grouped.name).query.group_by == ("position",)
    assert dashboard.base_filters["game"] == "holdem"
    explorer = StudyExplorerModel(registry)
    assert not explorer.open_study(dashboard.id, context_filters={"game": "omaha"}, remember=False).available
    assert explorer.open_study(dashboard.id, context_filters={"game": "holdem"}, remember=False).available
    layout = layout_from_model(StudyDashboardModel(explorer.open_study(dashboard.id, remember=False)), "Grouped")
    assert layout.panels[0].grouping == ("position",)


def test_panel_specific_context_conflict_is_unavailable(tmp_path, monkeypatch):
    pack = stat_editor.save_draft(_draft(), "control", tmp_path)
    original = pack.definitions[0]
    second = replace(original, name="user.editor.control.other", filters={**original.filters, "game": "omaha"})
    monkeypatch.setattr(stat_packs, "enabled_packs", lambda _root: (replace(pack, definitions=(original, second)),))
    registry = study_explorer_registry(packs_dir=tmp_path)
    selection = StudyExplorerModel(registry).open_study(
        f"stats-{pack.id}", context_filters={"game": "holdem"}, remember=False,
    )
    assert not selection.available
