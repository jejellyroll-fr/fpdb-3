"""Independent SQLite population oracles for the Study dashboard."""

from __future__ import annotations

import sqlite3
from types import SimpleNamespace

import pytest

from fpdb_3_legacy.analytics_query import run_decision_ids, run_hand_ids
from fpdb_3_legacy.research_studies import StudyPanelSpec, StudySpec
from fpdb_3_legacy.research_study_dashboard import (
    COMPARISON_FIELD,
    COMPARISON_HERO,
    COMPARISON_HERO_VS_FIELD,
    DashboardComparison,
    StudyDashboardModel,
)
from fpdb_3_legacy.research_study_explorer import StudySelection


@pytest.fixture
def population_db():
    connection = sqlite3.connect(":memory:")
    connection.executescript("""
        CREATE TABLE Hands (id INTEGER PRIMARY KEY, sourceResolved INTEGER, sourceProvenance TEXT);
        CREATE TABLE HandsActions (handId INTEGER, actionNo INTEGER, playerId INTEGER, position INTEGER);
        CREATE TABLE HandsSituations (handId INTEGER, actionNo INTEGER, isHero INTEGER, response TEXT, streetName TEXT);
        CREATE TABLE Players (id INTEGER, name TEXT);
        INSERT INTO Players VALUES (1, 'Hero'), (2, 'Alice'), (3, 'Bob');
        -- Historical rows have neither provenance field. Provisional rows have
        -- an explicit decision and must never contribute to a population.
        INSERT INTO Hands VALUES
            (11, NULL, NULL), (12, 1, 'resolved'), (13, 1, 'resolved'), (14, 0, 'provisional'),
            (21, NULL, NULL), (22, 1, 'resolved'), (23, 1, 'resolved'), (24, 1, 'resolved'), (25, 0, 'provisional');
        INSERT INTO HandsActions VALUES
            (11, 1, 1, 0), (12, 1, 1, -2), (13, 1, 1, 0), (14, 1, 1, 0),
            (21, 1, 2, 0), (22, 1, 3, -2), (23, 1, 2, 0), (24, 1, 3, 0), (25, 1, 2, 0);
        INSERT INTO HandsSituations VALUES
            (11, 1, 1, 'bet', 'flop'), (12, 1, 1, 'check', 'flop'), (13, 1, 1, 'bet', 'flop'), (14, 1, 1, 'check', 'flop'),
            (21, 1, 0, 'check', 'flop'), (22, 1, 0, 'bet', 'flop'),
            (23, 1, 0, 'check', 'flop'), (24, 1, 0, 'bet', 'flop'), (25, 1, 0, 'bet', 'flop');
    """)

    def table_columns(table):
        assert table == "Hands"
        return [row[1] for row in connection.execute("PRAGMA table_info(Hands)")]

    db = SimpleNamespace(
        backend=4,
        sql=SimpleNamespace(query={"placeholder": "?"}),
        get_cursor=connection.cursor,
        _get_table_columns=table_columns,
    )
    yield db, connection
    connection.close()


def selection(side=None, *, default_comparison=True, player=None):
    panels = (
        StudyPanelSpec(
            "first", "Frequency by position", "frequency", "frequency", ("position",), numerator={"response": "bet"}
        ),
        StudyPanelSpec(
            "second", "Frequency by street", "frequency", "frequency", ("street",), numerator={"response": "bet"}
        ),
    )
    study = StudySpec(
        id="test_population",
        title="Test population",
        path=("preflop",),
        base_filters={"street": "flop"},
        variables=(),
        panels=panels,
        table_size=None,
        default_comparison=default_comparison,
    )
    filters = {"street": "flop"}
    if side is not None:
        filters["hero"] = side
    if player is not None:
        filters["player"] = player
    return StudySelection(study, context_filters=dict(filters), effective_filters=filters)


def assert_side(db, connection, model, panel, hero, *, position=None, player=None):
    result = model.execute_panel(db, panel)
    if isinstance(result, DashboardComparison):
        result = result.hero if hero else result.field
    query = model.side_query(panel, hero)
    position_code = {"btn": 0, "bb": -2}[position] if position else None
    rows = connection.execute(
        """
        SELECT A.handId, P.name, A.actionNo, S.response
        FROM HandsActions A
        JOIN Hands H ON H.id=A.handId
        JOIN HandsSituations S ON S.handId=A.handId AND S.actionNo=A.actionNo
        JOIN Players P ON P.id=A.playerId
        WHERE S.isHero = ? AND S.streetName = ?
          AND (H.sourceResolved = 1 OR (H.sourceResolved IS NULL AND H.sourceProvenance IS NULL))
          AND (? IS NULL OR A.position = ?) AND (? IS NULL OR P.name = ?)
        ORDER BY A.handId
        """,
        (int(hero), "flop", position_code, position_code, player, player),
    ).fetchall()
    ids = [row[0] for row in rows]
    numerator_ids = [row[0] for row in rows if row[3] == "bet"]
    assert result.total_opportunities == len(ids)
    assert result.total_actions == len(numerator_ids)
    assert run_hand_ids(db, query) == ids
    assert run_hand_ids(db, query, include_numerator=True) == numerator_ids
    assert run_decision_ids(db, query) == [row[:3] for row in rows]
    return query


@pytest.mark.parametrize("side,mode", [(True, COMPARISON_HERO), (False, COMPARISON_FIELD)])
def test_exact_population_across_panel_filter_cache_and_comparison(population_db, side, mode, monkeypatch):
    import fpdb_3_legacy.research_study_dashboard as module

    db, connection = population_db
    calls = []
    execute = module.execute_panel

    def recorded(db, compiled, **kwargs):
        calls.append(dict(compiled.query.filters))
        return execute(db, compiled, **kwargs)

    monkeypatch.setattr(module, "execute_panel", recorded)
    model = StudyDashboardModel(selection(side))
    assert model.state.comparison == mode
    first = model.execute_cached(db)
    assert model.execute_cached(db) is first
    assert [item["hero"] for item in calls] == [side]
    assert_side(db, connection, model, "first", side)
    model.add_cross_filter("position", "btn")
    assert_side(db, connection, model, "first", side, position="btn")
    model.set_active_panel("second")
    assert_side(db, connection, model, "second", side, position="btn")
    model.set_active_panel("first")
    model.remove_cross_filter("position")
    assert model.execute_cached(db) is first
    model.set_comparison(COMPARISON_HERO_VS_FIELD)
    pair = model.execute_panel(db)
    assert isinstance(pair, DashboardComparison)
    hero_query = assert_side(db, connection, model, "first", True)
    field_query = assert_side(db, connection, model, "first", False)
    assert {k: v for k, v in hero_query.filters.items() if k != "hero"} == {
        k: v for k, v in field_query.filters.items() if k != "hero"
    }
    model.set_comparison(mode)
    assert model.execute_cached(db) is first


def test_default_and_named_player_keep_their_intersection(population_db):
    db, connection = population_db
    assert StudyDashboardModel(selection(default_comparison=False)).state.comparison == COMPARISON_HERO
    assert StudyDashboardModel(selection()).state.comparison == COMPARISON_HERO_VS_FIELD
    model = StudyDashboardModel(selection(False, player="Hero"))
    result = model.execute_panel(db)
    assert result.total_opportunities == 0
    assert "empty" in model.population_note()
    assert_side(db, connection, model, "first", False, player="Hero")
    model.set_comparison(COMPARISON_HERO)
    assert model.population_note() is None
    assert_side(db, connection, model, "first", True, player="Hero")
    field = StudyDashboardModel(selection(False, player="Alice"))
    assert_side(db, connection, field, "first", False, player="Alice")


def test_population_sources_and_cache_invalidation(population_db):
    db, connection = population_db
    model = StudyDashboardModel(selection(True))
    query = model.side_query("first", True)
    first = model.execute_cached(db)
    assert first.total_opportunities == 3
    assert first.total_actions == 2
    assert run_hand_ids(db, query) == [11, 12, 13]
    assert run_decision_ids(db, query) == [(11, "Hero", 1), (12, "Hero", 1), (13, "Hero", 1)]
    assert run_hand_ids(db, query, include_numerator=True) == [11, 13]

    # Exchange one resolved and one provisional hand without changing the count.
    connection.execute("UPDATE Hands SET sourceResolved=0, sourceProvenance='provisional' WHERE id=13")
    connection.execute("UPDATE Hands SET sourceResolved=1, sourceProvenance='resolved' WHERE id=14")
    assert model.execute_cached(db) is first
    model.invalidate_cache()
    refreshed = model.execute_cached(db)
    assert refreshed.total_actions == 1
    assert refreshed is not first
    assert run_hand_ids(db, query) == [11, 12, 14]
    assert run_decision_ids(db, query) == [(11, "Hero", 1), (12, "Hero", 1), (14, "Hero", 1)]
    assert run_hand_ids(db, query, include_numerator=True) == [11]
    assert_side(db, connection, model, "first", True)


def test_initial_panel_validated_before_execution():
    assert StudyDashboardModel(selection(), initial_panel_id="second").state.active_panel == "second"
    with pytest.raises(KeyError):
        StudyDashboardModel(selection(), initial_panel_id="removed")


@pytest.mark.parametrize(
    "count,state",
    [
        (0, "empty"),
        (1, "low"),
        (10, "low"),
        (149, "low"),
        (150, "available"),
        (151, "available"),
        (200, "available"),
        (1000, "available"),
    ],
)
def test_numeric_sample_thresholds(count, state):
    from fpdb_3_legacy.analytics_query import QueryResult, QueryRow
    from fpdb_3_legacy.research_study_dashboard import sample_status

    result = QueryResult([QueryRow({}, count, 0, 0.0, "bp", 0)], SimpleNamespace(metric="frequency"))
    status = sample_status(result, 150)
    assert status.opportunities == count
    assert status.state == state
    assert status.zero_actions is (count > 0)


def test_unknown_and_partial_coverage_do_not_mean_empty():
    from fpdb_3_legacy.hand_state_composition import Composition
    from fpdb_3_legacy.research_study_dashboard import sample_status

    assert sample_status(object(), 150).state == "unknown"
    partial = Composition("made_hand", "Made hand", 200, 10, 190, (), "partition", 150)
    status = sample_status(partial, 150)
    assert status.state == "available"
    assert status.classified == 10
    assert status.partial_coverage
    no_cards = Composition("made_hand", "Made hand", 200, 0, 200, (), "partition", 150)
    assert sample_status(no_cards, 150).state == "available"
    assert sample_status(no_cards, 150).partial_coverage


def test_incompatible_panel_is_rejected_before_changing_state():
    from fpdb_3_legacy.research_studies import StudyUnavailable

    study = StudySpec(
        id="custom_plo",
        title="PLO study",
        path=("preflop",),
        base_filters={"game": ["omahahi", "5_omahahi"]},
        variables=(),
        supported_games=("omahahi", "5_omahahi"),
        table_size=None,
        panels=(
            StudyPanelSpec("range", "Hold'em range", "range_grid", holdem_only=True),
            StudyPanelSpec("overview", "Overview", "frequency", "opportunities"),
        ),
        default_panel="range",
    )
    selected = StudySelection(study, effective_filters={"game": "5_omahahi"})
    model = StudyDashboardModel(selected)
    assert model.state.active_panel == "overview"
    with pytest.raises(StudyUnavailable, match="Hold'em-only"):
        StudyDashboardModel(selected, initial_panel_id="range")
    with pytest.raises(StudyUnavailable, match="Hold'em-only"):
        model.set_active_panel("range")
    assert model.state.active_panel == "overview"

    only_range = StudySpec(
        id="range_only",
        title="Range only",
        path=("preflop",),
        base_filters={"game": "5_omahahi"},
        variables=(),
        table_size=None,
        panels=(study.panels[0],),
    )
    with pytest.raises(StudyUnavailable, match="Hold'em-only"):
        StudyDashboardModel(StudySelection(only_range, effective_filters={"game": "5_omahahi"}))


def test_population_note_uses_runtime_translation(monkeypatch):
    import builtins

    msgid = (
        "Field includes only non-Hero decisions for {player}. "
        "If this name identifies Hero, the Field population is empty."
    )
    monkeypatch.setattr(builtins, "_", lambda message: "Champ {player}" if message == msgid else message, raising=False)
    assert StudyDashboardModel(selection(False, player="Alice")).population_note() == "Champ Alice"


def test_population_side_cannot_be_a_cross_filter():
    model = StudyDashboardModel(selection(False))
    with pytest.raises(ValueError, match="population selector"):
        model.add_cross_filter("hero", True)
    assert not model.state.cross_filters
    assert model.state.comparison == COMPARISON_FIELD
