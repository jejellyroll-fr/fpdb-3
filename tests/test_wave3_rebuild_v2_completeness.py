"""Rebuilds must retain V2 availability across all contributing hands."""
import pytest

from fpdb_3_legacy.cache_rebuild import stat_expressions


@pytest.mark.parametrize("server", ["sqlite", "postgresql", "mysql"])
def test_rebuild_uses_complete_v2_cohorts_and_legacy_sum(server):
    v2, legacy = stat_expressions(server, ["street1CheckRaiseChanceV2", "street0AggrChance"])
    expected_v2 = "hp.street1CheckRaiseChanceV2"
    expected_legacy = "hp.street0AggrChance"
    if server == "postgresql":
        expected_v2 = "CAST(hp.street1CheckRaiseChanceV2 AS integer)"
        expected_legacy = "CAST(hp.street0AggrChance AS integer)"
    assert v2 == f"case when count({expected_v2}) < count(*) then null else sum({expected_v2}) end"
    assert legacy == f"sum({expected_legacy})"
