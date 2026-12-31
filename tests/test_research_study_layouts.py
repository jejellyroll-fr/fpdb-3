"""Portable layouts preserve study semantics and reject private data."""

import json
from dataclasses import replace

import pytest

from fpdb_3_legacy.analytics_query import Query, run_hand_ids, run_query
from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.Importer import Importer
from fpdb_3_legacy.research_studies import StudyRegistry, builtin_studies
from fpdb_3_legacy.research_study_dashboard import CrossFilter, StudyDashboardModel
from fpdb_3_legacy.research_study_explorer import StudyExplorerModel
from fpdb_3_legacy.research_study_layouts import (
    StudyLayoutStore,
    decode_layout,
    encode_layout,
    layout_from_model,
    open_layout,
    validate_layout,
)
from tests.helpers import analytics_golden as golden
from tests.helpers import plo_golden as plo

_IMPORTERS = []


@pytest.fixture(scope="module", params=["holdem", "omahahi"])
def corpus(request, tmp_path_factory):
    helper = golden if request.param == "holdem" else plo
    config = helper.build_config(tmp_path_factory.mktemp("layout-corpus"))
    db = Database(config)
    db.recreate_tables()
    importer = Importer(caller=None, settings={"testData": False, "threads": 1}, config=config, sql=None)
    importer.database = db
    files = golden.golden_files() if request.param == "holdem" else plo.plo_files()
    for path in files:
        importer.addImportFile(str(path), "PokerStars")
    importer.runImport()
    _IMPORTERS.append(importer)
    return db, request.param


def model_for(study_id="srp_pfr_ip_flop"):
    explorer = StudyExplorerModel(builtin_studies())
    return StudyDashboardModel(explorer.open_study(study_id, remember=False))


def test_roundtrip_is_independent_and_preserves_filters_and_sides(tmp_path):
    registry = builtin_studies()
    model = model_for()
    model.set_comparison("hero_vs_field")
    model.set_min_sample(42)
    model.add_cross_filter("sizing_bucket", "25-33")
    layout = layout_from_model(model, "Sizing study", {"sizing": "table"})
    layout = replace(layout, panels=tuple(reversed(layout.panels)))
    store = StudyLayoutStore(registry, tmp_path / "layouts.json")
    store.save(layout)
    restored = decode_layout(store.read()["sizing study"], registry)
    reopened = open_layout(restored, registry)
    assert reopened.panel_ids() == tuple(reversed(model.panel_ids()))
    assert reopened.state.min_sample == 42
    assert reopened.side_query("hands", True).filters["hero"] is True
    assert reopened.side_query("hands", False).filters["hero"] is False
    assert reopened.panel_query("hands").filters["sizing_bucket"] == "25-33"
    reopened.clear_cross_filters()
    assert "sizing_bucket" not in reopened.panel_query("hands").filters
    assert model.state.cross_filters
    assert registry.get("srp_pfr_ip_flop").panels[0].id == "overview"
    assert restored.panels[-2].chart == "table"


def test_private_context_is_never_serialized():
    registry = builtin_studies()
    explorer = StudyExplorerModel(registry)
    selection = explorer.open_study("srp_pfr_ip_flop", context_filters={"player": "private name"}, remember=False)
    with pytest.raises(ValueError, match="personal"):
        layout_from_model(StudyDashboardModel(selection), "Study")
    model = model_for()
    model.add_cross_filter("hand_tag_any", "private note")
    layout = layout_from_model(model, "Study")
    with pytest.raises(ValueError, match="cannot be shared"):
        encode_layout(layout, registry)
    with pytest.raises(ValueError):
        encode_layout(replace(layout, filters=(), name="/Users/private/file"), registry)


def test_bad_imports_and_failed_updates_leave_store_untouched(tmp_path):
    registry = builtin_studies()
    layout = layout_from_model(model_for(), "Original")
    store = StudyLayoutStore(registry, tmp_path / "layouts.json")
    store.save(layout)
    before = store.path.read_bytes()
    with pytest.raises(ValueError, match="already exists"):
        store.save(replace(layout, name="ORIGINAL"))
    with pytest.raises(ValueError, match="Missing panel"):
        store.save(replace(layout, panels=(replace(layout.panels[0], id="removed"),)), overwrite=True)
    assert store.path.read_bytes() == before
    raw = json.loads(encode_layout(layout, registry))
    for version in (0, 4, True, "1"):
        with pytest.raises(ValueError, match="version"):
            decode_layout(json.dumps({**raw, "version": version}), registry)
    for field in ("hand_ids", "notes", "path", "cohort_members"):
        with pytest.raises(ValueError):
            decode_layout(json.dumps({**raw, field: "private"}), registry)
    with pytest.raises(ValueError, match="Missing study"):
        validate_layout(replace(layout, study_id="removed"), registry)
    with pytest.raises(ValueError, match="Unsupported grouping"):
        validate_layout(replace(layout, panels=(replace(layout.panels[0], grouping=("unknown",)),)), registry)
    with pytest.raises(ValueError, match="Filter conflicts"):
        validate_layout(replace(layout, filters=(CrossFilter("street", "river", ""),)), registry)


def test_layout_pins_installed_study_semantics_and_reads_legacy():
    registry = builtin_studies()
    layout = layout_from_model(model_for(), "Portable")
    raw = json.loads(encode_layout(layout, registry))
    assert raw["version"] == 3 and raw["dependency"]["sha256"].startswith("sha256:")
    study = registry.get(layout.study_id)
    panel = study.panels[0]
    changed = replace(study, panels=(replace(panel, filters={"position": "BTN"}), *study.panels[1:]))
    translated = replace(study, title="Translated", panels=(replace(panel, title="Translated"), *study.panels[1:]))

    def installed(spec):
        return StudyRegistry(tuple(spec if s.id == study.id else s for s in registry.studies))

    with pytest.raises(ValueError, match="dependency has changed"):
        decode_layout(json.dumps(raw), installed(changed))
    assert decode_layout(json.dumps(raw), installed(translated)) == layout
    restricted = replace(study, panels=(replace(panel, holdem_only=True), *study.panels[1:]))
    with pytest.raises(ValueError, match="dependency has changed"):
        decode_layout(json.dumps(raw), installed(restricted))
    from fpdb_3_legacy.research_study_layouts import _definition_reference

    version_two = {**raw, "version": 2, "dependency": _definition_reference(layout, registry, version=2)}
    assert decode_layout(json.dumps(version_two), registry) == layout
    legacy = {key: value for key, value in raw.items() if key != "dependency"}
    legacy["version"] = 1
    assert decode_layout(json.dumps(legacy), registry) == layout
    with pytest.raises(ValueError, match="version or fields"):
        decode_layout(json.dumps({**raw, "version": 1}), registry)


def test_unavailable_panel_title_does_not_change_layout_dependency():
    registry = builtin_studies()
    layout = layout_from_model(model_for("plo_srp_pfr_ip_flop"), "Portable")
    study = registry.get(layout.study_id)
    selected_id = layout.panels[0].id
    restricted = replace(study, panels=tuple(
        replace(panel, holdem_only=True) if panel.id == selected_id else panel for panel in study.panels
    ))
    translated = replace(restricted, panels=tuple(
        replace(panel, title="Translated") if panel.id == selected_id else panel for panel in restricted.panels
    ))

    def installed(spec):
        return StudyRegistry(tuple(spec if s.id == study.id else s for s in registry.studies))

    assert not restricted.panel(selected_id).available
    data = encode_layout(layout, installed(restricted))
    assert decode_layout(data, installed(translated)) == layout


def test_nlhe_and_plo4_linked_sizing_matches_underlying_queries(corpus):
    db, game = corpus
    study_id = "srp_pfr_ip_flop" if game == "holdem" else "plo_srp_pfr_ip_flop"
    registry = builtin_studies()
    layout = layout_from_model(model_for(study_id), "Portable")
    model = open_layout(decode_layout(encode_layout(layout, registry), registry), registry)
    model.set_comparison("hero_vs_field")
    original_ids = {
        hero: set(run_hand_ids(db, model.side_query("hands", hero))) for hero in (True, False)
    }
    for bucket in ("0-25", "25-33"):
        model.add_cross_filter("sizing_bucket", bucket)
        for hero in (True, False):
            query = model.side_query("hands", hero)
            assert query.filters["sizing_bucket"] == bucket
            expected = run_query(db, Query(metric="opportunities", filters=query.filters))
            compiled = model.panel("hands")
            actual = run_query(db, replace(compiled.query, metric="opportunities", filters=query.filters))
            assert actual.total_opportunities == expected.total_opportunities
            drill = model.drill_context("hands")
            assert drill.query.filters["sizing_bucket"] == bucket
            source = drill.side_query("hero" if hero else "field")
            assert set(run_hand_ids(db, source)) <= original_ids[hero]
        model.clear_cross_filters()
        assert "sizing_bucket" not in model.drill_context("hands").query.filters


def test_layout_pins_effective_sample_threshold():
    registry = builtin_studies()
    layout = layout_from_model(model_for(), "Threshold")
    study = registry.get(layout.study_id)
    panel = study.panels[0]
    changed = replace(study, panels=(replace(panel, min_sample=study.panel(panel.id).min_sample + 1),
                                     *study.panels[1:]))
    installed = StudyRegistry(tuple(changed if s.id == study.id else s for s in registry.studies))
    with pytest.raises(ValueError, match="dependency has changed"):
        decode_layout(encode_layout(layout, registry), installed)
    fixed = replace(layout, min_sample=42)
    assert decode_layout(encode_layout(fixed, registry), installed) == fixed
