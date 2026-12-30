"""Portable layouts preserve study semantics and reject private data."""

import json
from dataclasses import replace

import pytest

from fpdb_3_legacy.analytics_query import Query, run_hand_ids, run_query
from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.Importer import Importer
from fpdb_3_legacy.research_studies import builtin_studies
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
    for version in (0, 2, True, "1"):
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
