"""Keep the frozen sample probe usable against the source application too."""

import pytest

from tools.hh_samples_frozen_smoke import exercise


@pytest.mark.qt
@pytest.mark.usefixtures("qapp")
def test_sample_probe_preserves_real_selection(tmp_path, monkeypatch):
    monkeypatch.setenv("FPDB_DATA_DIR", str(tmp_path / "disposable-data"))
    result = exercise(tmp_path)
    assert result["batch_selection"] == "unchanged"
    assert result["approval"] == "not_granted"
    assert (tmp_path / "selected-batch.txt").read_bytes()
