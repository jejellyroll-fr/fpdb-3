from __future__ import annotations

from contextlib import contextmanager

import pytest

from tools.pt4_join_validation import (
    CumulativeCounts,
    JoinContract,
    JoinCounts,
    JoinStatus,
    JoinStep,
    build_cumulative_probe_sql,
    build_join_probe_sql,
    execute_cumulative_probe,
    execute_join_probe,
    reviewed_candidate_composition,
    validate_cumulative_counts,
    validate_join_counts,
)


def _action_contract(**changes: object) -> JoinContract:
    values: dict[str, object] = {
        "name": "cash.player_hand_to_preflop_action",
        "source_table": "cash_hand_player_statistics",
        "source_identity_columns": ("id_player", "id_hand"),
        "source_join_columns": ("id_action_p",),
        "target_table": "lookup_actions",
        "target_join_columns": ("id_action",),
        "target_identity_column": "id_action",
    }
    values.update(changes)
    return JoinContract(**values)  # type: ignore[arg-type]


def _counts(**changes: int) -> JoinCounts:
    values = {
        "sample_source_rows": 100,
        "source_identity_count": 100,
        "duplicate_source_identity_rows": 0,
        "nonnull_source_key_rows": 90,
        "null_source_key_rows": 10,
        "matched_nonnull_source_rows": 90,
        "unmatched_nonnull_source_rows": 0,
        "duplicate_destination_key_count": 0,
        "inner_join_rows": 90,
        "inner_join_identity_count": 90,
        "left_join_rows": 100,
        "maximum_matches_per_source": 1,
        "multiplied_source_rows": 0,
    }
    values.update(changes)
    return JoinCounts(**values)


def test_query_uses_allowlisted_qualified_names_and_returns_aggregates_only() -> None:
    query = build_join_probe_sql(_action_contract())
    assert 'FROM public."cash_hand_player_statistics" AS s' in query
    assert 'LEFT JOIN public."lookup_actions" AS t' in query
    assert 't."id_action" = k."id_action_p"' in query
    assert "LIMIT %s" in query
    assert "player_name" not in query
    assert "hand_no" not in query
    assert "SELECT DISTINCT" in query
    assert '"__source_row_ordinal"' in query
    assert 'GROUP BY k."id_player", k."id_hand", k."__source_row_ordinal"' in query
    assert 'COUNT(DISTINCT ROW(s."id_player", s."id_hand")) FROM sample AS s' in query
    assert 'COUNT(*) FROM sample AS s WHERE s."id_action_p" IS NULL' in query


@pytest.mark.parametrize(
    "contract",
    [
        _action_contract(source_table='cash_hand_player_statistics"; DROP TABLE player;--'),
        _action_contract(source_join_columns=("player_name",)),
        _action_contract(target_table="lookup_actions_p"),
        _action_contract(target_join_columns=("action",)),
    ],
)
def test_query_rejects_unreviewed_sql_identifiers(contract: JoinContract) -> None:
    with pytest.raises(ValueError, match="unreviewed"):
        build_join_probe_sql(contract)


def test_empirical_cardinality_passes_with_nullable_optional_source_key() -> None:
    result = validate_join_counts(_action_contract(), _counts())
    assert result.status is JoinStatus.VERIFIED_EMPIRICAL
    assert result.counts.null_source_key_rows == 10


def test_empty_probe_is_not_mislabeled_as_empirical_evidence() -> None:
    result = validate_join_counts(
        _action_contract(),
        _counts(
            sample_source_rows=0,
            source_identity_count=0,
            duplicate_source_identity_rows=0,
            nonnull_source_key_rows=0,
            null_source_key_rows=0,
            matched_nonnull_source_rows=0,
            unmatched_nonnull_source_rows=0,
            inner_join_rows=0,
            inner_join_identity_count=0,
            left_join_rows=0,
            maximum_matches_per_source=0,
        ),
    )
    assert result.status is JoinStatus.NOT_OBSERVED


@pytest.mark.parametrize(
    ("changes", "finding"),
    [
        ({"unmatched_nonnull_source_rows": 2}, "unmatched_nonnull_source_rows_differ_from_contract"),
        ({"duplicate_destination_key_count": 1}, "duplicate_destination_keys_observed"),
        (
            {"maximum_matches_per_source": 2, "inner_join_rows": 91, "multiplied_source_rows": 1},
            "destination_fanout_observed",
        ),
        ({"duplicate_source_identity_rows": 1, "source_identity_count": 99}, "duplicate_source_identity_rows_observed"),
        ({"null_source_key_rows": 10}, "null_source_join_keys_not_allowed"),
    ],
)
def test_cardinality_anomalies_are_not_certified(changes: dict[str, int], finding: str) -> None:
    contract = (
        _action_contract(allow_null_source_key=False)
        if finding == "null_source_join_keys_not_allowed"
        else _action_contract()
    )
    result = validate_join_counts(contract, _counts(**changes))
    assert result.status is JoinStatus.AMBIGUOUS
    assert finding in result.findings


class _Cursor:
    def __init__(self, row: tuple[int, ...]):
        self.row = row
        self.query: str | None = None
        self.params: tuple[int, ...] | None = None

    def __enter__(self) -> _Cursor:
        return self

    def __exit__(self, *_: object) -> None:
        return None

    def execute(self, query: str, params: tuple[int, ...]) -> None:
        self.query = query
        self.params = params

    def fetchone(self) -> tuple[int, ...]:
        return self.row


class _Connection:
    def __init__(self, row: tuple[int, ...]):
        self.cursor_value = _Cursor(row)

    @contextmanager
    def cursor(self):
        yield self.cursor_value


def test_executor_binds_only_the_sample_limit_and_never_fetches_source_rows() -> None:
    row = tuple(_counts().__dict__.values())
    connection = _Connection(row)
    counts = execute_join_probe(connection, _action_contract(), sample_limit=50)
    assert counts == _counts()
    assert connection.cursor_value.params == (50,)
    assert connection.cursor_value.query is not None
    assert 'ORDER BY s."id_player", s."id_hand"' in connection.cursor_value.query


@pytest.mark.parametrize("limit", [0, 100_001])
def test_executor_rejects_unbounded_sample_sizes(limit: int) -> None:
    with pytest.raises(ValueError, match="sample limit"):
        execute_join_probe(_Connection(tuple(_counts().__dict__.values())), _action_contract(), sample_limit=limit)


def test_cumulative_query_composes_cash_stats_summary_limit_action_player_and_site() -> None:
    steps = (
        JoinStep(
            "base",
            ("id_hand", "id_limit"),
            "cash_hand_summary",
            ("id_hand", "id_limit"),
            "id_hand",
            target_projection_columns=("id_site",),
        ),
        JoinStep("base", ("id_limit",), "cash_limit", ("id_limit",), "id_limit"),
        JoinStep("base", ("id_action_p",), "lookup_actions", ("id_action",), "id_action", required=False),
        JoinStep("base", ("id_player",), "player", ("id_player",), "id_player"),
        JoinStep("join_0", ("id_site",), "lookup_sites", ("id_site",), "id_site"),
    )
    query = build_cumulative_probe_sql("cash_hand_player_statistics", ("id_player", "id_hand"), steps)
    assert 'LEFT JOIN public."cash_hand_summary" AS t' in query
    assert 'LEFT JOIN public."cash_limit" AS t' in query
    assert 'LEFT JOIN public."lookup_actions" AS t' in query
    assert 't."id_site" = s."__join_0_col_id_site"' in query
    assert "cumulative_left_join_rows" in query


def test_cumulative_identity_count_qualifies_the_sample_alias() -> None:
    base_table, identity_columns, steps = reviewed_candidate_composition("cash_vpip")
    query = build_cumulative_probe_sql(base_table, identity_columns, steps)

    assert 'COUNT(DISTINCT ROW(s."id_player", s."id_hand")) FROM sample AS s' in query
    assert 'COUNT(DISTINCT ROW(s."id_player", s."id_hand")) FROM sample)' not in query
    assert "missing_required_source_identities" in query


@pytest.mark.parametrize("name", ["cash_vpip", "cash_pfr", "tournament_vpip", "tournament_pfr"])
def test_reviewed_candidate_compositions_generate_without_unprojected_chain_columns(name: str) -> None:
    base_table, identity, steps = reviewed_candidate_composition(name)
    query = build_cumulative_probe_sql(base_table, identity, steps)
    assert "cumulative_left_join_rows" in query
    assert query.count("LEFT JOIN public.") == len(steps)


def test_unknown_reviewed_candidate_composition_fails_closed() -> None:
    with pytest.raises(ValueError, match="unsupported"):
        reviewed_candidate_composition("tournament_temporal_blinds")


@pytest.mark.parametrize(
    "steps",
    [
        (),
        (JoinStep("join_1", ("id_site",), "lookup_sites", ("id_site",), "id_site"),),
        (JoinStep("base", ("player_name",), "lookup_sites", ("id_site",), "id_site"),),
        (JoinStep("base", ("id_hand",), "lookup_sites", ("id_player",), "id_site"),),
    ],
)
def test_cumulative_query_rejects_invalid_or_unreviewed_steps(steps: tuple[JoinStep, ...]) -> None:
    with pytest.raises(ValueError):
        build_cumulative_probe_sql("cash_hand_player_statistics", ("id_player", "id_hand"), steps)


def test_cumulative_executor_returns_only_bounded_aggregate_counts() -> None:
    expected = CumulativeCounts(100, 100, 0, 100, 100, 1, 0, 2)
    connection = _Connection(tuple(expected.__dict__.values()))
    result = execute_cumulative_probe(
        connection,
        "cash_hand_player_statistics",
        ("id_player", "id_hand"),
        (JoinStep("base", ("id_action_p",), "lookup_actions", ("id_action",), "id_action", required=False),),
        sample_limit=100,
    )
    assert result == expected
    assert connection.cursor_value.params == (100,)


def test_cumulative_cardinality_requires_identity_and_row_conservation() -> None:
    conforming = CumulativeCounts(100, 100, 0, 100, 100, 1, 0, 0)
    assert validate_cumulative_counts("cash.core", conforming).status is JoinStatus.VERIFIED_EMPIRICAL

    duplicated = CumulativeCounts(100, 100, 0, 107, 100, 2, 7, 0)
    result = validate_cumulative_counts("cash.core", duplicated)
    assert result.status is JoinStatus.AMBIGUOUS
    assert "cumulative_fanout_observed" in result.findings
    assert "cumulative_row_multiplication_observed" in result.findings

    missing_required = CumulativeCounts(100, 100, 0, 100, 100, 1, 0, 3)
    result = validate_cumulative_counts("cash.core", missing_required)
    assert result.status is JoinStatus.AMBIGUOUS
    assert "required_relation_missing_for_source_identity" in result.findings
