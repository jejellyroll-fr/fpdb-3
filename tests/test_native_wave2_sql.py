"""SQLite roundtrips for native tournament imports."""

import pytest

from tests.helpers.native_wave2_sql import certify_native_tournament_sql_roundtrip


@pytest.mark.integration
@pytest.mark.parametrize("cached", [False, True])
def test_native_tournament_sqlite_roundtrip(tmp_path, monkeypatch, cached):
    certify_native_tournament_sql_roundtrip(tmp_path, monkeypatch, "sqlite", cached)
