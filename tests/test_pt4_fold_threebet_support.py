import pytest

from tools.pt4_fold_threebet_support import inspect_catalog_columns, project_leaves, resolve_definition


def test_native_conditional_counts_and_nulls():
    assert project_leaves("F", True).events == 1
    assert project_leaves("C", True).opportunities == 1
    assert project_leaves("F", False).event_without_opportunity
    missing = project_leaves(None, None)
    assert (missing.events, missing.opportunities) == (0, 0)
    assert missing.action_missing and missing.opportunity_missing


@pytest.mark.parametrize("action,opp", [("fold", True), ("F", 1), (12, False)])
def test_invalid_leaf_types_fail_closed(action, opp):
    with pytest.raises(ValueError):
        project_leaves(action, opp)


def test_catalog_requires_unique_typed_physical_columns():
    cols = [
        {"table": "cash_hand_player_statistics", "name": name, "data_type": kind}
        for name, kind in (
            ("id_hand", "integer"),
            ("id_player", "integer"),
            ("enum_p_3bet_action", "character"),
            ("flg_p_3bet_def_opp", "boolean"),
        )
    ]
    assert inspect_catalog_columns(cols)
    assert not inspect_catalog_columns(cols[:-1])
    assert not inspect_catalog_columns(cols + [cols[-1]])


def test_unknown_definition_resource_is_rejected():
    with pytest.raises(ValueError, match="unsupported"):
        resolve_definition(b"not a stock resource")
