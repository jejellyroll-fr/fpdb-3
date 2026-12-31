"""Regression coverage for provenance reads through the Research batch adapter."""

from types import SimpleNamespace

from fpdb_3_legacy.hand_provenance import load_hand_provenance
from fpdb_3_legacy.research_hand_batch import _BatchCursor, _BatchDatabase


def test_provenance_read_closes_fallback_cursor():
    class SourceCursor:
        description = None

        def __init__(self):
            self.closed = 0
            self.executed = []

        def execute(self, query, params):
            self.executed.append((query, params))

        def fetchone(self):
            return (None,)

        def close(self):
            self.closed += 1

    source_cursor = SourceCursor()
    source = SimpleNamespace(
        _hand_provenance_columns=True,
        sql=SimpleNamespace(query={"placeholder": "?"}),
        get_cursor=lambda: source_cursor,
    )
    batch = _BatchDatabase(source, (42,))
    batch.disabled.add("handProvenance")
    assert load_hand_provenance(batch, 42) is None
    assert source_cursor.executed == [("SELECT sourceProvenance FROM Hands WHERE id=?", (42,))]
    assert source_cursor.closed == 1


def test_closing_buffered_cursor_does_not_modify_shared_rows():
    rows = [(42, "first"), (42, "second")]
    owner = SimpleNamespace(
        ordered_ids=(42,),
        disabled=set(),
        rows_for=lambda _key, _hand_id: (("description",), rows),
    )
    cursor = _BatchCursor(owner)
    cursor.execute_hand_read("handActions", "unused", (42,))
    assert cursor.fetchone() == (42, "first")
    cursor.close()
    cursor.close()
    assert rows == [(42, "first"), (42, "second")]


def test_provenance_reads_are_batched_with_bound_hand_ids():
    import json
    import sqlite3

    record = {
        "version": 1,
        "room": "PokerStars",
        "network": None,
        "id_namespace": "PokerStars",
        "text_format": "PokerStars",
        "format_version": None,
        "producer": None,
        "kind": "native",
        "reason": "declared",
        "evidence": ["declaration"],
    }
    with sqlite3.connect(":memory:") as connection:
        connection.execute("CREATE TABLE Hands (id INTEGER PRIMARY KEY, sourceProvenance TEXT)")
        connection.executemany("INSERT INTO Hands VALUES (?, ?)", [(42, json.dumps(record)), (43, None)])
        statements = []
        connection.set_trace_callback(statements.append)
        source = SimpleNamespace(
            _hand_provenance_columns=True,
            sql=SimpleNamespace(query={"placeholder": "?"}),
            connection=connection,
            get_cursor=connection.cursor,
        )
        batch = _BatchDatabase(source, (42, 43))
        decision = load_hand_provenance(batch, 42)
        assert decision is not None
        assert decision.room == "PokerStars" and decision.resolved
        assert decision.evidence == ("declaration",)
        assert load_hand_provenance(batch, 43) is None
        assert len(statements) == 1
        assert "id IN (42,43)" in statements[0]
