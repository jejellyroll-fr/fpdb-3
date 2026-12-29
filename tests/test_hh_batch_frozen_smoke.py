"""Run the packaged-worker probe against source before building it (#1626)."""

import pytest

from tools.hh_wave3_frozen_smoke import exercise


@pytest.mark.qt
def test_complete_worker_smoke_from_source(qapp, tmp_path):
    assert qapp is not None
    assert exercise(tmp_path) == {
        "parser_probe": "passed",
        "preview": "validated_and_saved",
        "cancel": "passed",
        "cleanup": "passed",
    }
