"""The cutoff mutation matrix still describes the code it mutates (#988).

``tools/cutoff_mutation_check.py`` seeds each fault by replacing an exact snippet
of the shipped source. That makes the matrix a claim about the code, and a claim
that rots silently: rename ``cutoff_condition``'s expression and every mutation
below stops applying while the tool keeps reporting a green run of tests that were
never mutated.

These tests are the guard. They read the same table the tool reads, so there is one
description of the matrix rather than two, and they fail the moment an anchor stops
matching -- which is the signal to update the mutation to the new expression,
not to delete it.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from tools.cutoff_mutation_check import MUTATIONS, SELECTION, Mutation

ROOT = Path(__file__).resolve().parent.parent


@pytest.mark.parametrize("mutation", MUTATIONS, ids=[m.name for m in MUTATIONS])
def test_every_mutation_still_has_its_anchor(mutation: Mutation) -> None:
    """Each fault must still describe a real expression of the shipped source."""
    source = (ROOT / mutation.path).read_text(encoding="utf-8")

    assert mutation.anchor in source, (
        f"{mutation.name} no longer matches {mutation.path}: the expression it patches was renamed or removed, "
        "so the mutation proves nothing. Update the anchor to the new expression."
    )
    assert mutation.anchor != mutation.replacement


@pytest.mark.parametrize("mutation", MUTATIONS, ids=[m.name for m in MUTATIONS])
def test_every_mutation_names_a_file_that_exists(mutation: Mutation) -> None:
    assert (ROOT / mutation.path).is_file()


def test_the_selection_covers_the_contract_rather_than_one_file() -> None:
    """A compiler fault must be caught by the replay tests too, and the reverse."""
    assert "tests/test_analytics_query_cutoff.py" in SELECTION
    assert "tests/test_hud_point_in_time.py" in SELECTION


def test_every_mutation_name_is_unique_and_ordered() -> None:
    names = [mutation.name for mutation in MUTATIONS]

    assert len(names) == len(set(names))
    assert names == sorted(names, key=lambda name: int(name[1:]))


def test_the_matrix_still_covers_both_sides_of_the_contract() -> None:
    """Admitting the future and dropping eligible history must both be exercised."""
    paths = {mutation.path for mutation in MUTATIONS}

    assert "fpdb_3_legacy/analytics_query.py" in paths
    assert "fpdb_3_legacy/replay_population_sql.py" in paths
    assert "fpdb_3_legacy/analytics_profit.py" in paths
    assert "fpdb_3_legacy/replay_population.py" in paths
