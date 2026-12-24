"""Bounded, identifier-free empirical validation for reviewed PT4 joins.

This module contains no credentials and never returns source row values. A
caller supplies a guarded read-only PostgreSQL connection; each probe returns
only aggregate counts over a deterministic prefix of the declared source key.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, fields
from enum import StrEnum
from typing import Any

# The fixed allowlist prevents caller-controlled SQL identifiers. Keep this in
# sync with catalog v4 and expand only after schema review.
_COLUMNS: dict[str, frozenset[str]] = {
    "cash_hand_player_statistics": frozenset(
        {"id_hand", "id_player", "id_limit", "id_action_p", "id_action_f", "id_action_t", "id_action_r"}
    ),
    "cash_hand_summary": frozenset({"id_hand", "id_limit", "id_site"}),
    "cash_limit": frozenset({"id_limit"}),
    "lookup_actions": frozenset({"id_action"}),
    "lookup_sites": frozenset({"id_site"}),
    "player": frozenset({"id_player"}),
    "tourney_hand_player_statistics": frozenset(
        {"id_hand", "id_player", "id_tourney", "id_blinds", "id_action_p", "id_action_f", "id_action_t", "id_action_r"}
    ),
    "tourney_hand_summary": frozenset({"id_hand", "id_site", "id_tourney", "id_blinds"}),
    "tourney_summary": frozenset({"id_tourney"}),
    "tourney_blinds": frozenset({"id_blinds"}),
}


class JoinStatus(StrEnum):
    """Evidence classification for one reviewed relationship."""

    VERIFIED_EMPIRICAL = "VERIFIED_EMPIRICAL"
    AMBIGUOUS = "AMBIGUOUS"
    REJECTED = "REJECTED"
    NOT_OBSERVED = "NOT_OBSERVED"


@dataclass(frozen=True)
class JoinContract:  # pylint: disable=too-many-instance-attributes
    """A semantic candidate whose identifiers have been reviewed separately."""

    name: str
    source_table: str
    source_identity_columns: tuple[str, ...]
    source_join_columns: tuple[str, ...]
    target_table: str
    target_join_columns: tuple[str, ...]
    target_identity_column: str
    expected_unmatched_nonnull: int = 0
    allow_null_source_key: bool = True


@dataclass(frozen=True)
class JoinCounts:  # pylint: disable=too-many-instance-attributes
    """Aggregate-only result; intentionally has no key or row-value fields."""

    sample_source_rows: int
    source_identity_count: int
    duplicate_source_identity_rows: int
    nonnull_source_key_rows: int
    null_source_key_rows: int
    matched_nonnull_source_rows: int
    unmatched_nonnull_source_rows: int
    duplicate_destination_key_count: int
    inner_join_rows: int
    inner_join_identity_count: int
    left_join_rows: int
    maximum_matches_per_source: int
    multiplied_source_rows: int


@dataclass(frozen=True)
class JoinResult:
    """Sanitized status and counts for one relationship."""

    relation: str
    status: JoinStatus
    findings: tuple[str, ...]
    counts: JoinCounts

    def to_dict(self) -> dict[str, object]:
        result = asdict(self)
        result["status"] = self.status.value
        return result


@dataclass(frozen=True)
class JoinStep:
    """One edge in a cumulative LEFT JOIN composition.

    ``source_alias`` is ``base`` or ``join_<n>`` for an earlier step. A
    ``join_<n>`` source exposes the earlier target's join columns, which lets
    callers validate real chains such as stats -> hand summary -> site.
    """

    source_alias: str
    source_columns: tuple[str, ...]
    target_table: str
    target_columns: tuple[str, ...]
    target_identity_column: str
    required: bool = True
    target_projection_columns: tuple[str, ...] = ()


@dataclass(frozen=True)
class CumulativeCounts:  # pylint: disable=too-many-instance-attributes
    """Aggregate-only measurements for the complete declared composition."""

    sample_source_rows: int
    source_identity_count: int
    duplicate_source_identity_rows: int
    cumulative_left_join_rows: int
    cumulative_identity_count: int
    maximum_rows_per_source: int
    multiplied_source_rows: int
    missing_required_source_identities: int


@dataclass(frozen=True)
class CumulativeResult:
    """Sanitized cumulative-composition classification."""

    relation: str
    status: JoinStatus
    findings: tuple[str, ...]
    counts: CumulativeCounts

    def to_dict(self) -> dict[str, object]:
        result = asdict(self)
        result["status"] = self.status.value
        return result


def _validate_contract(contract: JoinContract) -> None:
    if not contract.name or len(contract.source_join_columns) != len(contract.target_join_columns):
        raise ValueError("invalid join contract")
    if not contract.source_identity_columns:
        raise ValueError("join contract requires source identity columns")
    pairs = (
        (contract.source_table, contract.source_identity_columns),
        (contract.source_table, contract.source_join_columns),
        (contract.target_table, contract.target_join_columns),
        (contract.target_table, (contract.target_identity_column,)),
    )
    for table, columns in pairs:
        allowed = _COLUMNS.get(table)
        if allowed is None or any(column not in allowed for column in columns):
            raise ValueError("join contract contains an unreviewed table or column")


def build_join_probe_sql(contract: JoinContract) -> str:
    """Build a bounded query from validated identifiers and bound values."""
    _validate_contract(contract)
    identity = contract.source_identity_columns
    source_keys = contract.source_join_columns
    target_keys = contract.target_join_columns
    select_columns = tuple(dict.fromkeys((*identity, *source_keys)))
    select_sql = ", ".join(f's."{column}"' for column in select_columns)
    order_sql = ", ".join(f's."{column}"' for column in identity)
    identity_sql = ", ".join(f'k."{column}"' for column in identity)
    sample_identity_sql = ", ".join(f's."{column}"' for column in identity)
    per_source_identity_sql = ", ".join(f'p."{column}"' for column in identity)
    null_predicate = " OR ".join(f's."{column}" IS NULL' for column in source_keys)
    nonnull_predicate = " AND ".join(f's."{column}" IS NOT NULL' for column in source_keys)
    join_predicate = " AND ".join(
        f't."{target}" = k."{source}"' for source, target in zip(source_keys, target_keys, strict=True)
    )
    target_group = ", ".join(f't."{column}"' for column in target_keys)
    target_identity = f't."{contract.target_identity_column}"'
    return f'''WITH sample AS MATERIALIZED (
    SELECT {select_sql}, ROW_NUMBER() OVER (ORDER BY {order_sql})::bigint AS "__source_row_ordinal"
    FROM public."{contract.source_table}" AS s
    ORDER BY {order_sql}
    LIMIT %s
), source_keys AS (
    SELECT * FROM sample AS s WHERE {nonnull_predicate}
), per_source_row AS (
    SELECT {identity_sql}, k."__source_row_ordinal", COUNT({target_identity})::bigint AS match_count
    FROM source_keys AS k
    LEFT JOIN public."{contract.target_table}" AS t ON {join_predicate}
    GROUP BY {identity_sql}, k."__source_row_ordinal"
), destination_counts AS (
    SELECT {target_group}, COUNT(*)::bigint AS key_count
    FROM public."{contract.target_table}" AS t
    JOIN (SELECT DISTINCT {", ".join(f'k."{column}"' for column in source_keys)} FROM source_keys AS k) AS k
      ON {" AND ".join(f't."{target}" = k."{source}"' for source, target in zip(source_keys, target_keys, strict=True))}
    GROUP BY {target_group}
)
SELECT
    (SELECT COUNT(*) FROM sample)::bigint AS sample_source_rows,
    (SELECT COUNT(DISTINCT ROW({sample_identity_sql})) FROM sample AS s)::bigint AS source_identity_count,
    ((SELECT COUNT(*) FROM sample) - (SELECT COUNT(DISTINCT ROW({sample_identity_sql})) FROM sample AS s))::bigint
        AS duplicate_source_identity_rows,
    (SELECT COUNT(*) FROM source_keys)::bigint AS nonnull_source_key_rows,
    (SELECT COUNT(*) FROM sample AS s WHERE {null_predicate})::bigint AS null_source_key_rows,
    (SELECT COUNT(*) FROM per_source_row WHERE match_count > 0)::bigint AS matched_nonnull_source_rows,
    (SELECT COUNT(*) FROM per_source_row WHERE match_count = 0)::bigint AS unmatched_nonnull_source_rows,
    (SELECT COUNT(*) FROM destination_counts WHERE key_count > 1)::bigint AS duplicate_destination_key_count,
    (SELECT COALESCE(SUM(match_count), 0) FROM per_source_row)::bigint AS inner_join_rows,
    (SELECT COUNT(DISTINCT ROW({per_source_identity_sql})) FROM per_source_row AS p WHERE match_count > 0)::bigint AS inner_join_identity_count,
    ((SELECT COUNT(*) FROM sample) + (SELECT COALESCE(SUM(GREATEST(match_count - 1, 0)), 0) FROM per_source_row))::bigint
        AS left_join_rows,
    (SELECT COALESCE(MAX(match_count), 0) FROM per_source_row)::bigint AS maximum_matches_per_source,
    (SELECT COALESCE(SUM(GREATEST(match_count - 1, 0)), 0) FROM per_source_row)::bigint AS multiplied_source_rows
'''  # nosec B608


def execute_join_probe(connection: Any, contract: JoinContract, *, sample_limit: int = 25_000) -> JoinCounts:
    """Execute a reviewed bounded probe and retain only aggregate values."""
    if sample_limit < 1 or sample_limit > 100_000:
        raise ValueError("sample limit must be between 1 and 100000")
    query = build_join_probe_sql(contract)
    with connection.cursor() as cursor:
        cursor.execute(query, (sample_limit,))
        row = cursor.fetchone()
    if row is None or len(row) != len(fields(JoinCounts)):
        raise ValueError("join probe returned an invalid aggregate shape")
    if any(not isinstance(value, int) or value < 0 for value in row):
        raise ValueError("join probe returned an invalid count")
    return JoinCounts(*row)


def validate_join_counts(contract: JoinContract, counts: JoinCounts) -> JoinResult:
    """Classify empirical cardinality without conflating null optional keys."""
    _validate_contract(contract)
    if counts.sample_source_rows == 0:
        return JoinResult(contract.name, JoinStatus.NOT_OBSERVED, ("empty_sample",), counts)
    findings = [
        code
        for violation, code in (
            (any(value < 0 for value in asdict(counts).values()), "negative_aggregate_count"),
            (counts.source_identity_count != counts.sample_source_rows, "source_identity_not_unique_at_sample_grain"),
            (counts.duplicate_source_identity_rows > 0, "duplicate_source_identity_rows_observed"),
            (
                counts.null_source_key_rows > 0 and not contract.allow_null_source_key,
                "null_source_join_keys_not_allowed",
            ),
            (
                counts.unmatched_nonnull_source_rows != contract.expected_unmatched_nonnull,
                "unmatched_nonnull_source_rows_differ_from_contract",
            ),
            (counts.duplicate_destination_key_count > 0, "duplicate_destination_keys_observed"),
            (counts.maximum_matches_per_source > 1, "destination_fanout_observed"),
            (counts.multiplied_source_rows > 0, "source_row_multiplication_observed"),
            (
                counts.nonnull_source_key_rows + counts.null_source_key_rows != counts.sample_source_rows,
                "source_key_nullability_counts_inconsistent",
            ),
            (
                counts.matched_nonnull_source_rows + counts.unmatched_nonnull_source_rows
                != counts.nonnull_source_key_rows,
                "matched_unmatched_counts_inconsistent",
            ),
            (
                counts.inner_join_identity_count > counts.source_identity_count,
                "inner_join_identity_count_exceeds_source",
            ),
            (counts.inner_join_rows < counts.inner_join_identity_count, "inner_join_rows_below_identity_count"),
        )
        if violation
    ]
    expected_left_rows = counts.sample_source_rows + counts.multiplied_source_rows
    if counts.left_join_rows != expected_left_rows:
        findings.append("left_join_row_count_inconsistent")
    if counts.inner_join_rows != counts.inner_join_identity_count + counts.multiplied_source_rows:
        findings.append("inner_join_row_count_inconsistent")
    status = JoinStatus.AMBIGUOUS if findings else JoinStatus.VERIFIED_EMPIRICAL
    return JoinResult(contract.name, status, tuple(findings) or ("sample_cardinality_conforms",), counts)


def aggregate_counts_to_dict(counts: JoinCounts) -> dict[str, int]:
    """Explicit public-safe projection of count fields only."""
    return asdict(counts)


def _validate_cumulative_step(step: JoinStep, index: int, base_table: str, prior_steps: tuple[JoinStep, ...]) -> None:
    """Reject unsafe or forward-referencing cumulative join steps."""
    if step.source_alias == "base":
        source_table = base_table
    elif step.source_alias.startswith("join_"):
        try:
            previous = int(step.source_alias[5:])
        except ValueError as exc:
            raise ValueError("cumulative probe contains an invalid join alias") from exc
        if previous < 0 or previous >= index:
            raise ValueError("cumulative probe must reference an earlier join step")
        prior_step = prior_steps[previous]
        source_table = prior_step.target_table
        available = set((*prior_step.target_columns, *prior_step.target_projection_columns))
        if any(column not in available for column in step.source_columns):
            raise ValueError("cumulative probe references a column not projected by the prior join")
    else:
        raise ValueError("cumulative probe contains an invalid source alias")
    if any(column not in _COLUMNS[source_table] for column in step.source_columns):
        raise ValueError("cumulative probe contains an unreviewed source column")
    if (
        step.target_table not in _COLUMNS
        or len(step.source_columns) != len(step.target_columns)
        or any(column not in _COLUMNS[step.target_table] for column in step.target_columns)
        or step.target_identity_column not in _COLUMNS[step.target_table]
    ):
        raise ValueError("cumulative probe contains an unreviewed target contract")


def build_cumulative_probe_sql(
    base_table: str,
    base_identity_columns: tuple[str, ...],
    steps: tuple[JoinStep, ...],
) -> str:
    """Build aggregate-only SQL for a bounded, cumulative LEFT JOIN chain."""
    if base_table not in _COLUMNS or not base_identity_columns:
        raise ValueError("cumulative probe requires an allowlisted base grain")
    if any(column not in _COLUMNS[base_table] for column in base_identity_columns):
        raise ValueError("cumulative probe contains an unreviewed base identity column")
    if not steps:
        raise ValueError("cumulative probe requires at least one join step")

    base_columns = list(base_identity_columns)
    for step_index, step in enumerate(steps):
        _validate_cumulative_step(step, step_index, base_table, steps)
        if step.source_alias == "base":
            base_columns.extend(step.source_columns)

    base_columns = list(dict.fromkeys(base_columns))
    base_select = ", ".join(f'b."{column}"' for column in base_columns)
    order_by = ", ".join(f'b."{column}"' for column in base_identity_columns)
    ctes = [
        f'''sample AS MATERIALIZED (
    SELECT {base_select}
    FROM public."{base_table}" AS b
    ORDER BY {order_by}
    LIMIT %s
)'''  # nosec B608
    ]
    previous_cte = "sample"
    for index, step in enumerate(steps):
        if step.source_alias == "base":
            source_exprs = [f's."{column}"' for column in step.source_columns]
        else:
            previous = int(step.source_alias[5:])
            source_exprs = [f's."__join_{previous}_col_{column}"' for column in step.source_columns]
        predicate = " AND ".join(
            f't."{target}" = {source}' for source, target in zip(source_exprs, step.target_columns, strict=True)
        )
        projected = tuple(dict.fromkeys((*step.target_columns, *step.target_projection_columns)))
        selected_target = ", ".join(f't."{column}" AS "__join_{index}_col_{column}"' for column in projected)
        ctes.append(
            f'''stage_{index} AS (
    SELECT s.*, t."{step.target_identity_column}" AS "__join_{index}_present", {selected_target}
    FROM {previous_cte} AS s
    LEFT JOIN public."{step.target_table}" AS t ON {predicate}
)'''  # nosec B608
        )
        previous_cte = f"stage_{index}"
    identity_group = ", ".join(f'f."{column}"' for column in base_identity_columns)
    required_present = [f'f."__join_{index}_present" IS NOT NULL' for index, step in enumerate(steps) if step.required]
    required_predicate = " AND ".join(required_present) if required_present else "TRUE"
    ctes.append(
        f"""per_source AS (
    SELECT {identity_group}, COUNT(*)::bigint AS row_count,
           BOOL_AND({required_predicate}) AS required_present
    FROM {previous_cte} AS f
    GROUP BY {identity_group}
)"""  # nosec B608
    )
    identity_sql = ", ".join(f's."{column}"' for column in base_identity_columns)
    return (
        "WITH "
        + ",\n".join(ctes)
        + f"""
SELECT
    (SELECT COUNT(*) FROM sample)::bigint AS sample_source_rows,
    (SELECT COUNT(DISTINCT ROW({identity_sql})) FROM sample AS s)::bigint AS source_identity_count,
    ((SELECT COUNT(*) FROM sample) - (SELECT COUNT(DISTINCT ROW({identity_sql})) FROM sample AS s))::bigint
        AS duplicate_source_identity_rows,
    (SELECT COALESCE(SUM(row_count), 0) FROM per_source)::bigint AS cumulative_left_join_rows,
    (SELECT COUNT(*) FROM per_source)::bigint AS cumulative_identity_count,
    (SELECT COALESCE(MAX(row_count), 0) FROM per_source)::bigint AS maximum_rows_per_source,
    (SELECT COALESCE(SUM(GREATEST(row_count - 1, 0)), 0) FROM per_source)::bigint AS multiplied_source_rows,
    (SELECT COUNT(*) FROM per_source WHERE NOT required_present)::bigint AS missing_required_source_identities
"""  # nosec B608
    )


def execute_cumulative_probe(
    connection: Any,
    base_table: str,
    base_identity_columns: tuple[str, ...],
    steps: tuple[JoinStep, ...],
    *,
    sample_limit: int = 25_000,
) -> CumulativeCounts:
    """Execute a bounded composition and return only aggregate values."""
    if sample_limit < 1 or sample_limit > 100_000:
        raise ValueError("sample limit must be between 1 and 100000")
    query = build_cumulative_probe_sql(base_table, base_identity_columns, steps)
    with connection.cursor() as cursor:
        cursor.execute(query, (sample_limit,))
        row = cursor.fetchone()
    if row is None or len(row) != len(fields(CumulativeCounts)):
        raise ValueError("cumulative probe returned an invalid aggregate shape")
    if any(not isinstance(value, int) or value < 0 for value in row):
        raise ValueError("cumulative probe returned an invalid count")
    return CumulativeCounts(*row)


def reviewed_candidate_composition(name: str) -> tuple[str, tuple[str, ...], tuple[JoinStep, ...]]:
    """Return a fixed Agent 2-reviewed candidate chain, never an empirical claim.

    Separate VPIP and PFR chains keep the PFR-only limit/blind requirements
    from disabling independently supported VPIP composition checks.
    """
    cash_core = (
        JoinStep(
            "base",
            ("id_hand", "id_limit"),
            "cash_hand_summary",
            ("id_hand", "id_limit"),
            "id_hand",
            target_projection_columns=("id_site",),
        ),
        JoinStep("base", ("id_action_p",), "lookup_actions", ("id_action",), "id_action", required=False),
        JoinStep("base", ("id_player",), "player", ("id_player",), "id_player"),
        JoinStep("join_0", ("id_site",), "lookup_sites", ("id_site",), "id_site"),
    )
    tourney_core = (
        JoinStep(
            "base",
            ("id_hand",),
            "tourney_hand_summary",
            ("id_hand",),
            "id_hand",
            target_projection_columns=("id_blinds", "id_tourney", "id_site"),
        ),
        JoinStep("base", ("id_action_p",), "lookup_actions", ("id_action",), "id_action", required=False),
        JoinStep("base", ("id_player",), "player", ("id_player",), "id_player"),
        JoinStep("join_0", ("id_site",), "lookup_sites", ("id_site",), "id_site"),
    )
    compositions: dict[str, tuple[str, tuple[str, ...], tuple[JoinStep, ...]]] = {
        "cash_vpip": ("cash_hand_player_statistics", ("id_player", "id_hand"), cash_core),
        "cash_pfr": (
            "cash_hand_player_statistics",
            ("id_player", "id_hand"),
            (*cash_core[:1], JoinStep("base", ("id_limit",), "cash_limit", ("id_limit",), "id_limit"), *cash_core[1:]),
        ),
        "tournament_vpip": ("tourney_hand_player_statistics", ("id_player", "id_hand"), tourney_core),
        "tournament_pfr": (
            "tourney_hand_player_statistics",
            ("id_player", "id_hand"),
            (
                *tourney_core[:1],
                JoinStep("join_0", ("id_blinds",), "tourney_blinds", ("id_blinds",), "id_blinds"),
                JoinStep("join_0", ("id_tourney",), "tourney_summary", ("id_tourney",), "id_tourney"),
                *tourney_core[1:],
            ),
        ),
    }
    try:
        return compositions[name]
    except KeyError as exc:
        raise ValueError("unsupported reviewed candidate composition") from exc


def validate_cumulative_counts(relation: str, counts: CumulativeCounts) -> CumulativeResult:
    """Require the entire cumulative LEFT JOIN composition to conserve grain."""
    if counts.sample_source_rows == 0:
        return CumulativeResult(relation, JoinStatus.NOT_OBSERVED, ("empty_sample",), counts)
    findings = [
        code
        for violation, code in (
            (any(value < 0 for value in asdict(counts).values()), "negative_aggregate_count"),
            (counts.source_identity_count != counts.sample_source_rows, "source_identity_not_unique_at_sample_grain"),
            (counts.duplicate_source_identity_rows > 0, "duplicate_source_identity_rows_observed"),
            (counts.cumulative_identity_count != counts.source_identity_count, "cumulative_identity_not_preserved"),
            (
                counts.cumulative_identity_count > counts.source_identity_count,
                "cumulative_identity_count_exceeds_source",
            ),
            (counts.cumulative_left_join_rows != counts.sample_source_rows, "cumulative_row_count_not_preserved"),
            (
                counts.cumulative_left_join_rows != counts.sample_source_rows + counts.multiplied_source_rows,
                "cumulative_row_count_inconsistent",
            ),
            (counts.maximum_rows_per_source > 1, "cumulative_fanout_observed"),
            (counts.multiplied_source_rows > 0, "cumulative_row_multiplication_observed"),
            (
                counts.missing_required_source_identities > 0,
                "required_relation_missing_for_source_identity",
            ),
        )
        if violation
    ]
    status = JoinStatus.AMBIGUOUS if findings else JoinStatus.VERIFIED_EMPIRICAL
    return CumulativeResult(relation, status, tuple(findings) or ("cumulative_grain_conforms",), counts)
