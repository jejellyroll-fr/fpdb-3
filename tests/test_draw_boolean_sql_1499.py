"""Draw known-count filters must be boolean on PostgreSQL as well as SQLite."""

import pytest

from fpdb_3_legacy.analytics_query import Query, compile_query


@pytest.mark.parametrize(
    ("backend", "placeholder", "literal"),
    [("sqlite", "?", "1"), ("mysql", "%s", "TRUE"), ("postgresql", "%s", "TRUE")],
)
@pytest.mark.parametrize("known", [True, False])
def test_draw_known_filter_compiles_as_boolean(backend, placeholder, literal, known):
    query = Query(metric="opportunities", filters={"draw_count_known": known})
    sql = compile_query(query, placeholder, backend).sql
    assert "THEN TRUE ELSE FALSE END" in sql
    assert f"END = {literal}" in sql


@pytest.mark.parametrize("name", ["stud_first_in", "stud_cfi_completion_event", "hole_cards_known"])
def test_other_computed_boolean_filters_use_predicates(name):
    query = Query(metric="opportunities", filters={name: True})
    sql = compile_query(query, "%s", "postgresql").sql
    assert ") = TRUE" in sql
