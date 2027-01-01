"""Offline gallery round trips and atomic failure handling for study layouts."""

import json
from dataclasses import replace

import pytest

from fpdb_3_legacy import pack_gallery, study_layout_gallery
from fpdb_3_legacy.mixed_game_studies import study_explorer_registry
from fpdb_3_legacy.research_studies import StudyRegistry, builtin_studies
from fpdb_3_legacy.research_study_dashboard import StudyDashboardModel
from fpdb_3_legacy.research_study_explorer import StudyExplorerModel
from fpdb_3_legacy.research_study_layouts import layout_from_model, open_layout
from tests.helpers import pack_gallery as fixtures


def test_custom_study_layout_requires_matching_installed_definition(tmp_path):
    builtins = builtin_studies()
    custom = replace(builtins.get("srp_pfr_ip_flop"), id="example.custom", pack="example.studies")
    installed = StudyRegistry((*builtins.studies, custom))
    selection = StudyExplorerModel(installed).open_study(custom.id, remember=False)
    layout = layout_from_model(StudyDashboardModel(selection), "Custom study")
    data = study_layout_gallery.package_bytes(layout, "example.layout", "1.0.0", registry=installed)
    assert study_layout_gallery.read_package(data, registry=installed)[2] == layout
    with pytest.raises(ValueError, match="Missing study"):
        study_layout_gallery.read_package(data, registry=builtins)
    changed = replace(custom, panels=(replace(custom.panels[0], min_sample=99), *custom.panels[1:]))
    with pytest.raises(ValueError, match="dependency has changed"):
        study_layout_gallery.read_package(data, registry=StudyRegistry((*builtins.studies, changed)))
    path = study_layout_gallery.package_path("example.layout", tmp_path)
    path.parent.mkdir(parents=True)
    path.write_bytes(data)
    assert not study_layout_gallery.installed_layouts(tmp_path, registry=builtins)
    assert study_layout_gallery.installed_layouts(tmp_path, registry=installed) == (("example.layout", layout),)


def test_study_and_stat_pack_install_offline_and_uninstall(tmp_path):
    registry = builtin_studies()
    selection = StudyExplorerModel(registry).open_study("srp_pfr_ip_flop", remember=False)
    layout = layout_from_model(StudyDashboardModel(selection), "Synthetic study")
    submission = study_layout_gallery.write_submission(
        tmp_path, layout, pack_id="example.study", version="1.0.0", author="Example", license_name="AGPL-3.0-or-later",
    )
    index = json.loads((submission / "index-entry.json").read_text())
    study = submission / index["file"]
    stats = fixtures.stat_pack(tmp_path, "example.stats")
    stat_index = pack_gallery.index_entry(stats, pack_id="example.stats", kind="stats", name="Example",
                                          version="1.0.0", author="Example", license="AGPL-3.0-or-later")
    parsed = pack_gallery.parse_index(json.dumps({"schema": pack_gallery.INDEX_SCHEMA, "version": 1,
                                                   "packs": [index, stat_index]}))
    assert not parsed.rejected
    packs = tmp_path / "offline" / "packs"
    record = tmp_path / "offline" / "record.json"
    for entry, path in zip(parsed.entries, (study, stats), strict=True):
        assert not pack_gallery.package_problems_for(entry, path.read_bytes())
        pack_gallery.install_entry(entry, path, config_doc=None, record=record, packs_dir=packs)
    assert pack_gallery.installed_versions(record, packs) == {"example.study": "1.0.0", "example.stats": "1.0.0"}
    restored = study_layout_gallery.installed_layouts(packs)[0][1]
    assert open_layout(restored, registry).panel_ids() == tuple(p.id for p in layout.panels)
    pack_gallery.uninstall_entry("example.study", config_doc=None, record=record, packs_dir=packs)
    assert not study_layout_gallery.installed_layouts(packs)
    assert "example.stats" in pack_gallery.installed_versions(record, packs)


def test_shipped_mixed_game_study_uses_explorer_catalogue_in_gallery(tmp_path):
    registry = study_explorer_registry()
    study = next(s for s in registry.studies if s.pack == "mixed-games")
    selection = StudyExplorerModel(registry).open_study(study.id, remember=False)
    layout = layout_from_model(StudyDashboardModel(selection), "Mixed study")
    submission = study_layout_gallery.write_submission(
        tmp_path, layout, pack_id="example.mixed", version="1.0.0",
        author="Example", license_name="AGPL-3.0-or-later", registry=registry,
    )
    index = json.loads((submission / "index-entry.json").read_text(encoding="utf-8"))
    entry = pack_gallery.parse_index(json.dumps({
        "schema": pack_gallery.INDEX_SCHEMA, "version": 1, "packs": [index],
    })).entries[0]
    package = submission / index["file"]
    assert not pack_gallery.package_problems_for(entry, package.read_bytes())
    packs, record = tmp_path / "packs", tmp_path / "record.json"
    pack_gallery.install_entry(entry, package, config_doc=None, record=record, packs_dir=packs)
    assert study_layout_gallery.installed_layouts(packs) == (("example.mixed", layout),)


def test_submission_does_not_replace_a_concurrently_created_empty_directory(tmp_path, monkeypatch):
    registry = builtin_studies()
    model = StudyDashboardModel(StudyExplorerModel(registry).open_study("srp_pfr_ip_flop", remember=False))
    layout = layout_from_model(model, "Study")
    target = tmp_path / "example.study"
    publish = pack_gallery.publish_directory
    identity = []

    def create_target_before_publish(source, destination):
        destination.mkdir()
        identity.append(destination.stat().st_ino)
        publish(source, destination)

    monkeypatch.setattr(pack_gallery, "publish_directory", create_target_before_publish)
    with pytest.raises(FileExistsError):
        study_layout_gallery.write_submission(
            tmp_path, layout, pack_id="example.study", version="1.0.0", author="Example",
            license_name="AGPL-3.0-or-later", registry=registry,
        )
    assert target.stat().st_ino == identity[0]
    assert list(target.iterdir()) == []
    assert list(tmp_path.iterdir()) == [target]


def test_invalid_or_failed_gallery_update_keeps_previous_package(tmp_path, monkeypatch):
    registry = builtin_studies()
    model = StudyDashboardModel(StudyExplorerModel(registry).open_study("srp_pfr_ip_flop", remember=False))
    layout = layout_from_model(model, "Study")
    data = study_layout_gallery.package_bytes(layout, "example.study", "1.0.0")
    package = tmp_path / "package.fpdbstudypack"
    package.write_bytes(data)
    raw = pack_gallery.index_entry(package, pack_id="example.study", kind="study", name="Study",
                                   version="1.0.0", author="Example", license="AGPL-3.0-or-later")
    entry = pack_gallery.parse_index(json.dumps({"schema": pack_gallery.INDEX_SCHEMA, "version": 1,
                                                  "packs": [raw]})).entries[0]
    packs, record = tmp_path / "packs", tmp_path / "record.json"
    pack_gallery.install_entry(entry, package, config_doc=None, record=record, packs_dir=packs)
    assert study_layout_gallery.package_path(entry.id, packs).read_bytes() == data
    def fail_record(*_args):
        raise OSError("disk full")
    monkeypatch.setattr(pack_gallery, "_write_record", fail_record)
    with pytest.raises(OSError):
        pack_gallery.install_entry(entry, package, config_doc=None, record=record, packs_dir=packs, replace=True)
    assert study_layout_gallery.package_path(entry.id, packs).read_bytes() == data
    with pytest.raises(ValueError):
        study_layout_gallery.read_package(data.replace(b'"version": 1', b'"version": 9', 1))
