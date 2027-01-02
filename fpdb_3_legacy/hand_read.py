"""Dispatch named hand reads to a Research cursor when available."""


def execute_hand_read(cursor, operation, sql, params):
    """Keep normal database cursors on their existing single-hand queries."""
    if execute := getattr(type(cursor), "execute_hand_read", None):
        return execute(cursor, operation, sql, params)
    return cursor.execute(sql, params)
