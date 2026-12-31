"""Compare bounded Draw Research with the existing complete report."""

import shutil
from pathlib import Path

import pytest

from fpdb_3_legacy.research_draw_advantage import run_draw_advantage_research
from fpdb_3_legacy.research_draw_stream import open_draw_research
from tests.helpers.declared_history import add_declared_fixture
from tests.test_research_draw_advantage import FIXTURE, STARS_TRIPLE_DRAW


@pytest.fixture
def draw_store(importer, fresh_db, tmp_path):
    for source in (FIXTURE, STARS_TRIPLE_DRAW):
        copy = tmp_path / source.name
        shutil.copyfile(source, copy)
        add_declared_fixture(importer, copy, "PokerStars", "PokerStars.COM")
        assert importer.runImport()[0] > 0
    return fresh_db


@pytest.mark.parametrize("batch_size", [1, 2, 127])
def test_stream_matches_complete_report(draw_store, batch_size):
    expected = run_draw_advantage_research(draw_store, {}, min_sample=3)
    with open_draw_research(draw_store, {}, batch_size=batch_size, min_sample=3) as snapshot:
        actual = snapshot.materialize()
        assert actual == expected
        assert snapshot.instrumentation["peak_buffered_hands"] <= batch_size
        for size in (1, 2, 127):
            assert tuple(snapshot.iter_details("decisions", size)) == expected.decision_ledger
            assert tuple(snapshot.iter_details("transitions", size)) == expected.transition_ledger
            assert tuple(snapshot.iter_details("transition_details", size)) == expected.transition_details
        page = snapshot.page("decisions", 1)
        assert page.next_cursor
        with pytest.raises(ValueError, match="mismatched"):
            snapshot.page("pairs", 1, page.next_cursor)
        path = snapshot.path
    assert not path.exists()


def test_snapshot_survives_rebuild_and_rejects_other_snapshot(draw_store):
    with open_draw_research(draw_store, {}, batch_size=2) as first:
        page = first.page("decisions", 2)
        assert page.next_cursor
        original = first.materialize()
        draw_store.rebuild_cache(None, None, "HudCache")
        with open_draw_research(draw_store, {}, batch_size=1) as second:
            assert second.materialize() == original
            assert second.source_revision == first.source_revision
            with pytest.raises(ValueError, match="stale"):
                second.page("decisions", 2, page.next_cursor)
        assert first.materialize() == original


def test_materialized_matrix_scans_use_order_index(draw_store):
    with open_draw_research(draw_store, {}) as snapshot:
        queries = []
        snapshot.connection.set_trace_callback(queries.append)
        snapshot.materialize()
        snapshot.connection.set_trace_callback(None)
        matrix_scans = [query for query in queries if query.startswith("SELECT variant, version, draw, position, payload")]
        assert len(matrix_scans) == 2
        plans = {
            "SELECT variant, version, draw, position, payload FROM details WHERE kind = 'pairs' "
            "ORDER BY variant, version, draw, sort_position, seq":
                "EXPLAIN QUERY PLAN SELECT variant, version, draw, position, payload FROM details WHERE kind = 'pairs' "
                "ORDER BY variant, version, draw, sort_position, seq",
            "SELECT variant, version, draw, position, payload FROM details WHERE kind = 'multiway_opening' "
            "ORDER BY variant, version, draw, sort_position, seq":
                "EXPLAIN QUERY PLAN SELECT variant, version, draw, position, payload FROM details "
                "WHERE kind = 'multiway_opening' ORDER BY variant, version, draw, sort_position, seq",
        }
        for query in matrix_scans:
            plan = snapshot.connection.execute(plans[query]).fetchall()
            assert not any("TEMP B-TREE" in row[3] for row in plan)


@pytest.mark.parametrize("filters", [
    {"player": ["Player1"]}, {"player": ["no-such-player"]}, {"draw_number": [1, 1]},
    {"game": ["27_3draw"], "draw_number": [2, 3]},
])
def test_filtered_summary_and_details_match_reference(draw_store, filters):
    expected = run_draw_advantage_research(draw_store, filters)
    with open_draw_research(draw_store, filters, batch_size=2) as snapshot:
        assert snapshot.materialize() == expected
        selection = {"metric": "fold_vs_pat", "numerator": True}
        rows = list(snapshot.iter_details("decisions", 2, selection=selection))
        assert rows == [r for r in expected.decision_ledger if r["metric"] == "fold_vs_pat"
                        and r["numerator"] is True]
        page = snapshot.page("decisions", 1, selection={"metric": "fold_vs_pat"})
        if page.next_cursor:
            with pytest.raises(ValueError, match="mismatched"):
                snapshot.page("decisions", 1, page.next_cursor, selection={"metric": "bet_equal_draw"})


def test_transition_selection_matches_reference(draw_store):
    expected = run_draw_advantage_research(draw_store, {})
    with open_draw_research(draw_store, {}) as snapshot:
        selection = {"variant": "27_3draw", "draw_number": 1}
        assert list(snapshot.iter_details("transitions", 2, selection=selection)) == [
            row for row in expected.transition_ledger
            if row["variant"] == "27_3draw" and row["draw_number"] == 1
        ]


def test_filters_are_frozen_before_loading_hands(draw_store, legacy_config):
    from fpdb_3_legacy.Hand import hand_factory

    filters = {"draw_number": [1, 1]}
    expected = run_draw_advantage_research(draw_store, {"draw_number": [1, 1]})

    def load(hand_id):
        filters["draw_number"][:] = [3, 3]
        return hand_factory(hand_id, legacy_config, draw_store)

    with open_draw_research(draw_store, filters, batch_size=1, load_hand=load) as snapshot:
        assert snapshot.materialize() == expected
        assert snapshot.filters["draw_number"] == [1, 1]


def test_missing_reconstructed_decision_is_reported_instead_of_silently_dropped(draw_store, monkeypatch):
    from fpdb_3_legacy import player_situations

    original = player_situations.decision_contexts
    omitted = []

    def missing_one(*args, **kwargs):
        contexts = original(*args, **kwargs)
        if not omitted:
            target = next((c for c in contexts if c.draw_number is not None), None)
            if target is not None:
                omitted.append((target.player_id, target.action_no))
                return tuple(c for c in contexts if (c.player_id, c.action_no) != omitted[0])
        return contexts

    monkeypatch.setattr(player_situations, "decision_contexts", missing_one)
    with open_draw_research(draw_store, {}, batch_size=1) as snapshot:
        rejected = list(snapshot.iter_details("coverage_unreconciled", 1))
        assert omitted
        assert any((row["player_id"], row["action_no"]) == omitted[0] for row in rejected)
        assert snapshot.summary.coverage["unreconciled_selected_actions"] >= 1
        assert all((row["player_id"], row["action_no"]) != omitted[0]
                   for row in snapshot.iter_details("decisions", 2)
                   if row["database_hand_id"] == rejected[0]["database_hand_id"])


def test_detail_iteration_keeps_initial_selection(draw_store):
    from types import MappingProxyType

    with open_draw_research(draw_store, {}) as snapshot:
        selection = {"metric": "fold_vs_pat"}
        expected = list(snapshot.iter_details("decisions", 1, selection=selection))
        assert list(snapshot.iter_details("decisions", 1, selection=MappingProxyType(selection))) == expected
        rows = snapshot.iter_details("decisions", 1, selection=selection)
        first = next(rows)
        selection["metric"] = "bet_equal_draw"
        assert [first, *rows] == expected


def test_export_contains_every_page(draw_store):
    import io
    import json

    with open_draw_research(draw_store, {}, batch_size=2) as snapshot:
        output = io.StringIO()
        selection = {"metric": "fold_vs_pat"}
        count = snapshot.export_jsonl("decisions", output, selection=selection)
        expected = list(snapshot.iter_details("decisions", 1, selection=selection))
        assert count == len(expected) > 1
        assert [json.loads(line) for line in output.getvalue().splitlines()] == json.loads(json.dumps(expected, default=str))


def test_detail_pages_seek_without_scanning_prior_rows(tmp_path):
    from fpdb_3_legacy.research_draw_stream import DrawResearchSnapshot

    snapshot = DrawResearchSnapshot(tmp_path / "details.sqlite3", {}, 1)
    try:
        for i in range(20000):
            snapshot._append("pairs", {"index": i}, ("variant", "v1", 1, None if i < 10000 else 0))
        snapshot.connection.commit()
        first = snapshot.page("pairs", 10000)
        assert first.next_cursor is not None
        assert first.rows[-1]["index"] == 9999
        steps = []
        snapshot.connection.set_progress_handler(lambda: steps.append(1) or 0, 100)
        second = snapshot.page("pairs", 2, first.next_cursor)
        snapshot.connection.set_progress_handler(None, 0)
        assert [row["index"] for row in second.rows] == [10000, 10001]
        assert second.rows[0]["position"] == 0
        # A late page should use the ordering index instead of walking 10k rows.
        assert len(steps) < 30
        assert first.rows[0]["position"] is None
    finally:
        snapshot.connection.close()


def test_cancel_removes_spool(draw_store, tmp_path, monkeypatch):
    import tempfile

    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    with pytest.raises(InterruptedError, match="cancelled"), open_draw_research(
        draw_store, {}, cancelled=lambda: True
    ):
        pytest.fail("cancelled snapshot was exposed")
    assert not list(Path(tmp_path).glob("fpdb-draw-*"))


def test_previous_hands_are_not_retained(importer, fresh_db, legacy_config, tmp_path):
    import gc
    import weakref

    from fpdb_3_legacy.Hand import hand_factory
    from tests.test_phenom_converter import HISTORY

    path = tmp_path / "synthetic.txt"
    path.write_text("\n".join(HISTORY.replace("0000000000ab", f"{i:012x}") for i in range(1, 9)))
    importer.addImportFile(str(path), "Phenom")
    assert importer.runImport()[0] == 8
    refs = []

    def load(hid):
        gc.collect()
        assert not any(ref() is not None for ref in refs)
        hand = hand_factory(hid, legacy_config, fresh_db)
        refs.append(weakref.ref(hand))
        return hand

    with open_draw_research(fresh_db, {}, batch_size=2, load_hand=load) as snapshot:
        assert snapshot.summary.coverage["selected_hands"] == 8
        assert snapshot.instrumentation["peak_buffered_hands"] == 2
        assert len(refs) == 8


def test_reimport_during_build_reads_one_sqlite_snapshot(draw_store, legacy_config):
    import sqlite3

    from fpdb_3_legacy.Hand import hand_factory

    draw_store.connection.commit()
    with open_draw_research(draw_store, {}, batch_size=1) as baseline:
        before = baseline.materialize()
        revision = baseline.source_revision

    writer = sqlite3.connect(draw_store.db_path, timeout=5)
    changed = False

    def load(hand_id):
        nonlocal changed
        if not changed:
            cursor = writer.execute(
                "UPDATE HandsActions SET numDiscarded = CASE WHEN numDiscarded = 1 THEN 2 ELSE 1 END "
                "WHERE actionType = 'discards' AND handId = "
                "(SELECT MAX(handId) FROM HandsActions WHERE actionType = 'discards')"
            )
            assert cursor.rowcount > 0
            writer.commit()
            changed = True
        return hand_factory(hand_id, legacy_config, draw_store)

    try:
        with open_draw_research(draw_store, {}, batch_size=1, load_hand=load) as during:
            assert during.materialize() == before
            assert during.source_revision == revision
        assert changed
        with open_draw_research(draw_store, {}, batch_size=1) as after:
            assert after.source_revision != revision
    finally:
        writer.close()


@pytest.mark.parametrize("failure", ["cancel", "merge_error"])
def test_partial_build_releases_spool_and_read_snapshot(
    draw_store, importer, legacy_config, tmp_path, monkeypatch, failure,
):
    import tempfile

    from fpdb_3_legacy.Hand import hand_factory
    from fpdb_3_legacy.research_draw_stream import DrawResearchSnapshot

    # Keep a third hand available after the injected failure on hand two.
    # The shared store contains one hand from each of its two fixtures.
    third = tmp_path / "synthetic-third-hand.txt"
    text = FIXTURE.read_text(encoding="utf-8")
    assert "PokerStars Hand #4234567890:" in text
    third.write_text(text.replace("PokerStars Hand #4234567890:", "PokerStars Hand #4234567891:", 1), encoding="utf-8")
    add_declared_fixture(importer, third, "PokerStars", "PokerStars.COM")
    assert importer.runImport()[0] == 1
    draw_store.connection.commit()
    with open_draw_research(draw_store, {}, batch_size=1) as baseline:
        expected = baseline.materialize()
        assert baseline.summary.coverage["selected_hands"] >= 3
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    loaded = []
    observed_spool = []
    original_merge = DrawResearchSnapshot._merge

    def cancelled():
        if len(loaded) >= 2:
            observed_spool.extend(tmp_path.glob("fpdb-draw-*/details.sqlite3"))
            return failure == "cancel"
        return False

    def merge(snapshot, report):
        if failure == "merge_error" and len(loaded) == 2:
            observed_spool.extend(tmp_path.glob("fpdb-draw-*/details.sqlite3"))
            raise RuntimeError("synthetic merge failure")
        return original_merge(snapshot, report)

    def load(hand_id):
        loaded.append(hand_id)
        return hand_factory(hand_id, legacy_config, draw_store)

    monkeypatch.setattr(DrawResearchSnapshot, "_merge", merge)
    exception = InterruptedError if failure == "cancel" else RuntimeError
    with pytest.raises(exception), open_draw_research(
        draw_store, {}, batch_size=1, load_hand=load, cancelled=cancelled
    ):
        pytest.fail("partial snapshot was exposed")
    assert len(loaded) == 2
    assert observed_spool
    assert not list(tmp_path.glob("fpdb-draw-*"))
    assert not draw_store.connection.in_transaction
    monkeypatch.setattr(DrawResearchSnapshot, "_merge", original_merge)
    with open_draw_research(draw_store, {}, batch_size=1) as retry:
        assert retry.materialize() == expected
