"""Inspect exact hands without losing signed pot contributions."""

from types import SimpleNamespace

from fpdb_3_legacy.chip_flow_inspector import inspect_hands, load_metadata, permitted_cards
from fpdb_3_legacy.chip_flows import AggregateEdge, FlowEdge, FlowSource


def test_inspector_groups_slices_and_sorts_by_absolute_amount():
    item = AggregateEdge(FlowEdge(3, None, 9, "balance"), (5, 9),
                         (FlowSource(5, 0, 1, 25), FlowSource(5, 1, 2, -30), FlowSource(9, None, None, -4)))
    rows = inspect_hands(item, balance=True)
    assert [(r.hand_id, r.amount) for r in rows] == [(5, -5), (9, -4)]
    assert len(rows[0].sources) == 2
    assert [r.hand_id for r in inspect_hands(item, balance=True, dates={5: "2025-01-01", 9: "2026-01-01"},
                                             order="date")] == [9, 5]


def test_only_complete_known_variant_cards_are_displayed():
    assert permitted_cards("holdem", (14, 28, 0))
    assert permitted_cards("omahahi", (14, 28, 42, 4))
    assert not permitted_cards("omahahi", (14, 28, 0, 4))
    assert not permitted_cards("unknown", (14, 28))


def test_metadata_is_batched_and_only_configured_heroes_get_cards():
    class Cursor:
        def __init__(self):
            self.batches = []

        def execute(self, _sql, params):
            self.batches.append(params)

        def close(self):
            pass

        def fetchall(self):
            return [(1, "2026-01-01", "holdem", "Site", "Hero", 14, 28, 0, 0, 0, 0, 0),
                    (2, "2026-01-02", "holdem", "Site", "Other", 15, 29, 0, 0, 0, 0, 0)]

    cursor = Cursor()
    db = SimpleNamespace(sql=SimpleNamespace(query={"placeholder": "?"}), get_cursor=lambda: cursor)
    config = SimpleNamespace(get_hero_aliases=lambda _site: ["Hero"])
    dates, cards = load_metadata(db, list(range(201)), config)
    assert [len(batch) for batch in cursor.batches] == [200, 200]
    assert cursor.batches[1][0] == 200 and all(value is None for value in cursor.batches[1][1:])
    assert dates[1] == "2026-01-01" and cards == {1: permitted_cards("holdem", (14, 28))}
