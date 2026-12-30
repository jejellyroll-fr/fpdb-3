"""Offline gallery round trips and atomic failure handling for study layouts."""

import json

import pytest

from fpdb_3_legacy import pack_gallery, study_layout_gallery
from fpdb_3_legacy.research_studies import builtin_studies
from fpdb_3_legacy.research_study_dashboard import StudyDashboardModel
from fpdb_3_legacy.research_study_explorer import StudyExplorerModel
from fpdb_3_legacy.research_study_layouts import layout_from_model, open_layout
from tests.helpers import pack_gallery as fixtures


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
