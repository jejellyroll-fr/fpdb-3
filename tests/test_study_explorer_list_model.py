"""Catalog browsing, history and stable identity contracts for Study Explorer."""

from dataclasses import replace

import pytest

from fpdb_3_legacy.research_studies import StudyRegistry, builtin_studies
from fpdb_3_legacy.research_study_explorer import StudyExplorerModel


@pytest.fixture
def model(tmp_path):
    return StudyExplorerModel(state_path=tmp_path / "history.json")


@pytest.mark.parametrize("query", ["cbet", "c-bet", "3bet", "3-bet", "BB defend", "RFI"])
def test_search_aliases_return_registry_ids(model, query):
    rows = model.browse_rows(query)
    assert rows
    assert [row.study_id for row in rows] == [study.id for study in model.search(query)]
    assert all(model.registry.get(row.study_id) for row in rows)


def test_panel_names_and_tags_are_searchable(model):
    study = model.registry.get("mtt_preflop_rfi")
    for term in (study.panels[0].title, *study.tags):
        assert study.id in {row.study_id for row in model.browse_rows(term)}


def test_same_title_in_different_pack_keeps_ids_and_new_pack(tmp_path):
    original = builtin_studies().get("plo_river_srp_bb_facing_barrel")
    extra = replace(original, id="other_river", pack="extra", path=("new-family", "river"))
    model = StudyExplorerModel(StudyRegistry((original, extra)), tmp_path / "history.json")
    rows = model.browse_rows(original.title)
    assert [row.study_id for row in rows] == [original.id, extra.id]
    assert rows[0].title == rows[1].title
    assert rows[0].context != rows[1].context
    assert original.description in rows[0].accessible_name
    assert "BB faces the third barrel" in rows[0].accessible_name
    assert model.categories()[-1].id == "new-family"
    assert model.categories()[-1].study_count == 1


def test_favorites_recent_persist_and_scope_without_opening(model, tmp_path):
    cash = "srp_pfr_ip_flop"
    mtt = "mtt_preflop_rfi"
    assert model.toggle_favorite(cash)
    assert model.history.recent == []
    assert [r.study_id for r in model.browse_rows(collection="favorites")] == [cash]
    model.open_study(mtt)
    model.open_study(cash)
    model.open_study(mtt)
    assert [r.study_id for r in model.browse_rows(collection="recent")] == [mtt, cash]
    assert [r.study_id for r in model.browse_rows(game="holdem", tournament=False, collection="recent")] == [cash]
    restored = StudyExplorerModel(state_path=tmp_path / "history.json")
    assert [r.study_id for r in restored.browse_rows(collection="recent")] == [mtt, cash]
    assert restored.browse_rows(collection="favorites")[0].favorite
    assert not restored.toggle_favorite(cash)
    assert not restored.browse_rows(collection="favorites")
    assert not restored.browse_rows("unfindablexyz", collection="recent")
    restored.history.recent.insert(0, {"study_id": "deleted", "variables": {}})
    restored.history.recent.append({"study_id": mtt, "variables": {}})
    assert [r.study_id for r in restored.browse_rows(collection="recent")] == [mtt, cash]


def test_browsing_does_not_execute_analytics_or_write_history(model, monkeypatch):
    def fail(*args, **kwargs):
        raise AssertionError("browsing must not open or execute a study")

    monkeypatch.setattr(model, "open_study", fail)
    monkeypatch.setattr(model.history, "save", fail)
    for text in ("", "c", "cbet", "c-bet"):
        model.browse_rows(text)
    with pytest.raises(ValueError):
        model.browse_rows(collection="unknown")
