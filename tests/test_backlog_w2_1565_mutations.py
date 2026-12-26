"""Synthetic controls for business mutation regression tests."""

from fpdb_3_legacy.research_draw_batch import _BatchDatabase


def test_persisted_batch_preserves_order_and_hand_keys():
    batch = _BatchDatabase.__new__(_BatchDatabase)
    batch._buffers = {"handActions": ((), {1: [(1,), (2,)], 2: [(3,)]})}
    assert batch.rows_for("handActions", 1)[1] == [(1,), (2,)]
    assert batch.rows_for("handActions", 2)[1] == [(3,)]


def test_postgres_optional_fallback_preserves_transaction():
    from types import SimpleNamespace

    import pytest

    from fpdb_3_legacy.research_draw_batch import _BatchCursor

    class Cursor:
        aborted = False

        def execute(self, sql, params=()):
            if sql.startswith("ROLLBACK TO"):
                self.aborted = False
            elif sql == "SELECT optional":
                self.aborted = True
                raise RuntimeError("missing optional table")

        def close(self):
            pass

    cursor = Cursor()
    owner = SimpleNamespace(source=SimpleNamespace(backend=3, get_cursor=lambda: cursor))
    batch_cursor = _BatchCursor(owner)
    batch_cursor._cursor = cursor
    with pytest.raises(RuntimeError, match="missing optional table"):
        batch_cursor._execute_original("SELECT optional", (), "get_hands_showdown")
    assert cursor.aborted is False
