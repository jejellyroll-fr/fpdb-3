"""A reference population must contain the entire draft population."""

from types import SimpleNamespace

import pytest

from fpdb_3_legacy import stat_editor as editor


def definition():
    return editor.draft_definition({
        "name": "test.preview", "metric": "frequency",
        "filters": {"street": "flop"}, "numerator": {"response": "fold"},
        "display": {"label": "Preview", "format": "percentage"},
    })


def test_reference_missing_draft_decision_is_rejected(monkeypatch):
    a, b = (1, "A", 3), (2, "B", 5)

    def ids(_db, query):
        return [a, b] if query.filters.get("street") else [a]

    monkeypatch.setattr(editor.analytics, "run_decision_ids", ids)
    monkeypatch.setattr(editor.analytics, "run_query", lambda *_: pytest.fail("aggregate must not run"))
    with pytest.raises(ValueError, match="Widen the reference filters"):
        editor.preview(None, definition(), {})


def test_wider_reference_keeps_counts_and_ledger_aligned(monkeypatch):
    a, b, c = (1, "A", 3), (2, "B", 5), (3, "C", 7)

    def ids(_db, query):
        if query.filters.get("response"):
            return [a]
        return [a, b] if query.filters.get("street") else [a, b, c]

    monkeypatch.setattr(editor.analytics, "run_decision_ids", ids)
    monkeypatch.setattr(editor.analytics, "run_query", lambda *_: SimpleNamespace(rows=[]))
    result = editor.preview(None, definition(), {})
    assert (result["candidates"], result["eligible"], result["numerator"], result["excluded"]) == (3, 2, 1, 1)
    assert result["decisions"] == [(a, "numerator"), (b, "eligible"), (c, "outside population")]
