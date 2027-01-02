"""The editor must reject or cancel oversized previews before aggregation."""

import pytest

from fpdb_3_legacy import stat_editor as editor


def _definition():
    return editor.draft_definition({
        "name": "test.preview", "metric": "frequency", "filters": {"street": "flop"},
        "numerator": {"response": "fold"}, "display": {"label": "Preview", "format": "percentage"},
    })


def test_oversized_preview_never_runs_aggregate(monkeypatch):
    def too_many(_db, query):
        assert query.limit == editor.PREVIEW_LIMIT + 1
        return [(i, "synthetic", 1) for i in range(editor.PREVIEW_LIMIT + 1)]

    monkeypatch.setattr(editor.analytics, "run_decision_ids", too_many)
    monkeypatch.setattr(editor.analytics, "run_query", lambda *_: pytest.fail("aggregate ran before the limit check"))
    with pytest.raises(ValueError, match="5,000 decisions"):
        editor.preview(None, _definition(), None)


def test_cancel_after_id_reads_skips_aggregate(monkeypatch):
    reads = 0

    def ids(_db, _query):
        nonlocal reads
        reads += 1
        return [(1, "synthetic", 1)]

    monkeypatch.setattr(editor.analytics, "run_decision_ids", ids)
    monkeypatch.setattr(editor.analytics, "run_query", lambda *_: pytest.fail("cancelled aggregate ran"))
    with pytest.raises(InterruptedError, match="cancelled"):
        editor.preview(None, _definition(), None, cancelled=lambda: reads == 3)
    assert reads == 3
