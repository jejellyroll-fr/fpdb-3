"""The optional mixed-game picker and offline studies share exact definitions."""

from fpdb_3_legacy import analytics_definitions as analytics
from fpdb_3_legacy.hud_analytics_stats import (
    STATE_UNSUPPORTED,
    AnalyticsStatBinding,
    AnalyticsStatProvider,
    PlayerScope,
)
from fpdb_3_legacy.mixed_game_catalog import MIXED_GAMES, builtin_mixed_game_definitions, mixed_game_definitions
from fpdb_3_legacy.mixed_game_studies import study_explorer_registry


def test_variant_scopes_and_scalar_only():
    catalog = builtin_mixed_game_definitions()
    assert set(catalog) == {game for game, _label in MIXED_GAMES}
    names = {game: {item.definition.name for item in rows} for game, rows in catalog.items()}
    assert "pat_3" in names["badugi"] and "pat_3" not in names["fivedraw"]
    assert "d5_1" not in names["badugi"] and "d5_1" in names["fivedraw"]
    assert "stud7_final_street_call_win_frequency_v1" in names["studhi"] & names["studhilo"] & names["razz"]
    assert "stud5_final_street_call_win_frequency_v1" not in names["studhi"]
    assert "draw_decision_distribution" not in names["badugi"]
    assert not mixed_game_definitions("holdem", analytics.get_registry())
    assert not mixed_game_definitions("unknown", analytics.get_registry())


def test_offline_studies_use_the_same_scoped_query_and_no_holdem_ranges():
    registry = study_explorer_registry()
    catalog = builtin_mixed_game_definitions()
    for game, rows in catalog.items():
        questions = {q.id: q.count for q in registry.guided_questions(game=game)}
        assert questions["mixed-game"] == len(rows)
        for item in rows:
            study = registry.get(f"mixed-{game}-{item.definition.name}")
            query = study.panel("overview").query
            assert query.filters == item.filters and query.filters["game"] == game
            assert query.metric == item.definition.metric and query.numerator == item.definition.numerator
            assert all(p.kind != "range_grid" for p in study.panels)
    assert not registry.question_studies("mixed-game", game="holdem")


def test_hud_rejects_an_incompatible_rotation_before_querying():
    provider = AnalyticsStatProvider()
    binding = AnalyticsStatBinding(stat_name="d5_1", definition="d5_1")
    scope = PlayerScope(site="PokerStars", alias="Synthetic")
    plan = provider._plan(binding, scope, {"game": ["badugi"]})
    assert plan.state == STATE_UNSUPPORTED
    assert "does not apply" in plan.reason
    assert provider.counters.queries == 0
    assert provider._plan(binding, scope, {"game": ["27_3draw"]}).query.filters["game"] == ["27_3draw"]


def test_scoped_hud_cells_reject_empty_or_ambiguous_rotation_context():
    provider = AnalyticsStatProvider()
    scope = PlayerScope(site="PokerStars", alias="Synthetic")
    binding = AnalyticsStatBinding(stat_name="pat_1", definition="pat_1")
    for games in ([], None, ["27_3draw", "badugi"]):
        value = provider.compute(None, binding, scope, {"game": games})
        assert value.state == STATE_UNSUPPORTED
        assert not value.available and value.raw is None
    assert provider.counters.queries == 0
    assert provider._plan(binding, scope, {"game": ["27_3draw"]}).query.filters["game"] == ["27_3draw"]
    assert provider._plan(binding, scope, {"game": ["badugi"]}).query.filters["game"] == ["badugi"]


def test_study_registry_uses_the_active_display_locale():
    assert "Deuxième tirage" in study_explorer_registry("fr_FR").get("mixed-27_3draw-pat_2").title
    assert "Second draw" in study_explorer_registry("en_US").get("mixed-27_3draw-pat_2").title


def test_study_overview_preserves_definition_grouping(monkeypatch):
    from dataclasses import replace

    from fpdb_3_legacy import mixed_game_studies

    catalog = builtin_mixed_game_definitions()
    item = next(row for row in catalog["27_3draw"] if row.definition.name == "pat_2")
    grouped = replace(item, definition=replace(item.definition, group_by=("site", "player")))
    monkeypatch.setattr(mixed_game_studies, "builtin_mixed_game_definitions", lambda: {**catalog, "27_3draw": (grouped,)})
    study = next(s for s in mixed_game_studies.mixed_game_studies() if s.id == "mixed-27_3draw-pat_2")
    assert study.panel("overview").query.group_by == ("site", "player")
    assert study.panel("hands").query.group_by == ()


def test_hud_and_offline_study_agree_on_imported_draw_hands(tmp_path):
    from dataclasses import replace

    from fpdb_3_legacy.analytics_query import run_query
    from fpdb_3_legacy.Database import Database
    from tests.test_draw_transition_dependencies import _import
    from tests.test_wave10_backend_parity import _config

    config = _config(tmp_path, "sqlite")
    db = Database(config)
    db.recreate_tables()
    try:
        _import(db, config, tmp_path)
        provider = AnalyticsStatProvider(use_aggregate_cache=False)
        binding = AnalyticsStatBinding(stat_name="pat_2", definition="pat_2", min_sample=0)
        scope = PlayerScope(site="PokerStars.COM", alias="Player2")
        plan = provider._plan(binding, scope, {"game": ["27_3draw"]})
        values = provider.compute_batch(db, [(binding, scope)] * 4, {"game": ["27_3draw"]})
        value = next(iter(values.values()))
        study = study_explorer_registry().get("mixed-27_3draw-pat_2").panel("overview").query
        query = replace(study, filters=dict(study.filters) | {"player": ["Player2"], "site": ["PokerStars.COM"]})
        result = run_query(db, query)
        assert result.total_opportunities > 0
        assert (value.sample, value.numerator) == (result.total_opportunities, result.total_actions)
        assert plan.query.metric == query.metric
        assert provider.counters.queries == 1
        provider.compute_batch(db, [(binding, scope)], {"game": ["27_3draw"]})
        assert provider.counters.queries == 1 and provider.counters.cache_hits == 1
    finally:
        db.disconnect()
