"""Decision counts for draw rounds, from the canonical imported action rows."""

from __future__ import annotations

from pathlib import Path

import pytest

from fpdb_3_legacy import analytics_cache, analytics_definitions, hud_analytics_stats, hud_panel_editor
from fpdb_3_legacy.analytics_query import Query, run_query
from tests.helpers.declared_history import add_declared_fixture

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "hands" / "pokerstars" / "draw" / "triple_draw.txt"
MERGE_FIXTURE = (
    Path(__file__).resolve().parents[1]
    / "regression-test-files"
    / "cash"
    / "Merge"
    / "Draw"
    / "3-Draw-Limit-USD-1-2-201104.Sample.with.showdown.txt"
)
DRAWMAHA_FIXTURE = (
    Path(__file__).resolve().parents[1]
    / "regression-test-files"
    / "cash"
    / "KingsClub"
    / "Draw"
    / "2-7 Drawmaha-FL-USD-60-120-202108.showdown.txt"
)
ALL_IN_DRAW_FIXTURE = (
    Path(__file__).resolve().parents[1]
    / "regression-test-files"
    / "cash"
    / "Merge"
    / "Draw"
    / "3-Draw-Limit-USD-5-10-201105.All-in.on.second.draw.txt"
)


def test_draw_counts_only_players_who_reached_each_decision(importer, fresh_db) -> None:
    add_declared_fixture(importer, FIXTURE, "PokerStars", "PokerStars.COM")
    stored, *_ = importer.runImport()
    assert stored == 1

    def distribution(draw_number: int) -> dict[int | None, int]:
        result = run_query(
            fresh_db,
            Query(
                metric="opportunities",
                filters={
                    "draw_number": [draw_number, draw_number],
                    "action_taken": ["discards", "stands pat"],
                },
                group_by=("cards_drawn",),
            ),
        )
        return {row.group["cards_drawn"]: row.opportunities for row in result.rows}

    # Hero folded before the first draw; rumble1111 folded after it. Neither
    # creates a phantom opportunity in a draw they never reached.
    assert distribution(1) == {1: 1, 2: 2}
    assert distribution(2) == {0: 1, 1: 1}
    assert distribution(3) == {0: 2}



def test_missing_middle_draw_does_not_renumber_later_street(importer, fresh_db) -> None:
    add_declared_fixture(importer, FIXTURE, "PokerStars", "PokerStars.COM")
    stored, *_ = importer.runImport()
    assert stored == 1
    cursor = fresh_db.get_cursor()
    cursor.execute(
        "SELECT H.id, A.playerId FROM HandsActions A JOIN Hands H ON H.id = A.handId "
        "WHERE A.actionType IN ('discards', 'stands pat') "
        "GROUP BY H.id, A.playerId HAVING COUNT(DISTINCT A.street) = 3 LIMIT 1",
    )
    hand_id, player_id = cursor.fetchone()
    cursor.execute(
        "DELETE FROM HandsActions WHERE handId = ? AND playerId = ? AND street = 2 "
        "AND actionType IN ('discards', 'stands pat')",
        (hand_id, player_id),
    )
    result = run_query(
        fresh_db,
        Query(
            metric="opportunities",
            filters={"action_taken": ["discards", "stands pat"]},
            group_by=("player", "draw_number"),
        ),
    )
    (player_name,) = cursor.execute("SELECT name FROM Players WHERE id = ?", (player_id,)).fetchone()
    observed_rounds = {row.group["draw_number"] for row in result.rows if row.group["player"] == player_name}
    assert observed_rounds == {1, 3}


def test_builtin_draw_definitions_run_on_the_imported_draw_hand(importer, fresh_db) -> None:
    add_declared_fixture(importer, FIXTURE, "PokerStars", "PokerStars.COM")
    stored, *_ = importer.runImport()
    assert stored == 1

    definition = analytics_definitions.load_default_registry().resolve("draw_decision_distribution")
    assert "game" not in definition.filters
    result = analytics_definitions.run_definition(fresh_db, definition)
    grouped = {(row.group["draw_number"], row.group["cards_drawn"]): row.opportunities for row in result.rows}
    assert grouped == {
        (1, 1): 1,
        (1, 2): 2,
        (2, 0): 1,
        (2, 1): 1,
        (3, 0): 2,
    }


def test_draw_scalar_definitions_reconcile_with_grouped_decisions(importer, fresh_db) -> None:
    add_declared_fixture(importer, FIXTURE, "PokerStars", "PokerStars.COM")
    stored, *_ = importer.runImport()
    assert stored == 1

    registry = analytics_definitions.load_default_registry()
    expected = {
        1: {
            "pat_1": (0, 3),
            "d1_1": (1, 3),
            "d2_1": (2, 3),
            "d3p_1": (0, 3),
            "d3_1": (0, 3),
            "d4_1": (0, 3),
            "d5_1": (0, 3),
            "avg_draw_1": (5 / 3, 3),
        },
        2: {
            "pat_2": (1, 2),
            "d1_2": (1, 2),
            "d2_2": (0, 2),
            "d3p_2": (0, 2),
            "d3_2": (0, 2),
            "d4_2": (0, 2),
            "d5_2": (0, 2),
            "avg_draw_2": (0.5, 2),
        },
        3: {
            "pat_3": (2, 2),
            "d1_3": (0, 2),
            "d2_3": (0, 2),
            "d3p_3": (0, 2),
            "d3_3": (0, 2),
            "d4_3": (0, 2),
            "d5_3": (0, 2),
            "avg_draw_3": (0.0, 2),
        },
    }
    for draw_number, stats in expected.items():
        observed_counts = {}
        for name, (value, sample) in stats.items():
            result = analytics_definitions.run_definition(fresh_db, registry.resolve(name))
            assert len(result.rows) == 1
            row = result.rows[0]
            assert row.opportunities == sample
            if name.startswith("avg_draw_"):
                assert row.value == pytest.approx(value)
            else:
                assert row.actions == value
                observed_counts[name] = row.actions
        suffix = str(draw_number)
        assert (
            observed_counts[f"pat_{suffix}"]
            + observed_counts[f"d1_{suffix}"]
            + observed_counts[f"d2_{suffix}"]
            + observed_counts[f"d3p_{suffix}"]
        ) == next(iter(stats.values()))[1]
        assert observed_counts[f"d3p_{suffix}"] == sum(
            observed_counts[f"d{count}_{suffix}"] for count in (3, 4, 5)
        )


def test_draw_scalars_reconcile_four_exchange_and_unknown_fixture_counts(importer, fresh_db, tmp_path) -> None:
    raw = FIXTURE.read_text(encoding="utf-8")
    decisions = ("stands pat", "discards 1 card", "discards 2 cards", "discards 4 cards", "discards 2 cards")
    paths = []
    for index, decision in enumerate(decisions):
        text = raw.replace("Game #35839001292:", f"Game #{35839001292 + index}:", 1)
        text = text.replace("cypis28: discards 2 cards", f"cypis28: {decision}", 1)
        path = tmp_path / f"draw-decision-{index}.txt"
        path.write_text(text, encoding="utf-8")
        paths.append(path)
        add_declared_fixture(importer, path, "PokerStars", "PokerStars.COM")

    stored, *_ = importer.runImport()
    assert stored == len(paths)
    cursor = fresh_db.get_cursor()
    cursor.execute("SELECT id FROM Players WHERE name = ?", ("cypis28",))
    (player_id,) = cursor.fetchone()
    cursor.execute(
        "DELETE FROM HandsActions WHERE playerId != ? AND actionType IN ('discards', 'stands pat')",
        (player_id,),
    )
    cursor.execute(
        "SELECT handId, actionNo FROM HandsActions "
        "WHERE playerId = ? AND actionType = 'discards' AND numDiscarded = 2 AND street = 1 ORDER BY handId",
        (player_id,),
    )
    unknown_hand, unknown_action = cursor.fetchall()[-1]
    cursor.execute(
        "UPDATE HandsActions SET numDiscarded = NULL WHERE handId = ? AND actionNo = ?",
        (unknown_hand, unknown_action),
    )

    grouped = run_query(
        fresh_db,
        Query(
            metric="opportunities",
            filters={"draw_number": (1, 1), "action_taken": ("discards", "stands pat")},
            group_by=("cards_drawn",),
        ),
    )
    counts = {row.group["cards_drawn"]: row.opportunities for row in grouped.rows}
    assert counts == {0: 1, 1: 1, 2: 1, 4: 1, None: 1}

    registry = analytics_definitions.load_default_registry()
    expected = {
        "pat_1": (1, 4),
        "d1_1": (1, 4),
        "d2_1": (1, 4),
        "d3p_1": (1, 4),
        "d3_1": (0, 4),
        "d4_1": (1, 4),
        "d5_1": (0, 4),
    }
    for name, (actions, opportunities) in expected.items():
        result = analytics_definitions.run_definition(fresh_db, registry.resolve(name))
        assert (result.rows[0].actions, result.rows[0].opportunities) == (actions, opportunities), name
    average = analytics_definitions.run_definition(fresh_db, registry.resolve("avg_draw_1"))
    unknown = analytics_definitions.run_definition(fresh_db, registry.resolve("unknown_draw_1"))
    assert average.rows[0].value == pytest.approx(1.75)
    assert average.rows[0].opportunities == 4
    assert unknown.rows[0].opportunities == 1


def test_draw_scalars_keep_valid_later_round_after_all_in(importer, fresh_db) -> None:
    importer.addImportFile(str(ALL_IN_DRAW_FIXTURE), "Merge")
    stored, *_ = importer.runImport()
    assert stored == 1

    grouped = run_query(
        fresh_db,
        Query(
            metric="opportunities",
            filters={"action_taken": ("discards", "stands pat")},
            group_by=("draw_number", "cards_drawn"),
        ),
    )
    assert {(row.group["draw_number"], row.group["cards_drawn"]): row.opportunities for row in grouped.rows} == {
        (1, 1): 1,
        (1, 3): 1,
        (2, 0): 1,
        (2, 1): 1,
        (3, 0): 2,
    }

    registry = analytics_definitions.load_default_registry()
    pat = analytics_definitions.run_definition(fresh_db, registry.resolve("pat_3"))
    unknown = analytics_definitions.run_definition(fresh_db, registry.resolve("unknown_draw_3"))
    average = analytics_definitions.run_definition(fresh_db, registry.resolve("avg_draw_3"))
    assert (pat.rows[0].actions, pat.rows[0].opportunities) == (0, 0)
    assert unknown.rows[0].opportunities == 2
    assert average.rows[0].value is None
    assert average.rows[0].opportunities == 0


def test_draw_scalar_known_count_excludes_unknown_discard_count(importer, fresh_db) -> None:
    add_declared_fixture(importer, FIXTURE, "PokerStars", "PokerStars.COM")
    stored, *_ = importer.runImport()
    assert stored == 1
    cursor = fresh_db.get_cursor()
    cursor.execute(
        "UPDATE HandsActions SET numDiscarded = NULL WHERE actionType = 'discards' AND numDiscarded = 1 AND street = 1",
    )
    definition = analytics_definitions.load_default_registry().resolve("d2_1")
    result = analytics_definitions.run_definition(fresh_db, definition)
    assert result.rows[0].opportunities == 2
    assert result.rows[0].actions == 2
    unknown = analytics_definitions.run_definition(
        fresh_db,
        analytics_definitions.load_default_registry().resolve("unknown_draw_1"),
    )
    assert unknown.rows[0].opportunities == 1


def test_zero_count_discard_is_unknown_not_implicit_pat(importer, fresh_db) -> None:
    add_declared_fixture(importer, FIXTURE, "PokerStars", "PokerStars.COM")
    stored, *_ = importer.runImport()
    assert stored == 1
    cursor = fresh_db.get_cursor()
    cursor.execute(
        "UPDATE HandsActions SET numDiscarded = 0 WHERE actionType = 'discards' AND numDiscarded = 1 AND street = 1",
    )
    registry = analytics_definitions.load_default_registry()
    pat = analytics_definitions.run_definition(fresh_db, registry.resolve("pat_1"))
    unknown = analytics_definitions.run_definition(fresh_db, registry.resolve("unknown_draw_1"))
    assert pat.rows[0].opportunities == 2
    assert pat.rows[0].actions == 0
    assert unknown.rows[0].opportunities == 1
    # Keep the pre-existing grouped Research contract: zero-valued discard
    # rows remain in its zero bucket even though scalar rates call them UNKNOWN.
    grouped = analytics_definitions.run_definition(fresh_db, registry.resolve("draw_decision_distribution"))
    assert any(row.group.get("cards_drawn") == 0 for row in grouped.rows)


def test_average_draw_count_without_known_filter_excludes_zero_discard(importer, fresh_db) -> None:
    add_declared_fixture(importer, FIXTURE, "PokerStars", "PokerStars.COM")
    stored, *_ = importer.runImport()
    assert stored == 1
    cursor = fresh_db.get_cursor()
    cursor.execute(
        "UPDATE HandsActions SET numDiscarded = 0 WHERE actionType = 'discards' AND numDiscarded = 1 AND street = 1",
    )
    result = run_query(fresh_db, Query(metric="average_draw_count", filters={"draw_number": (1, 1)}))
    assert result.rows[0].opportunities == 2
    assert result.rows[0].value == pytest.approx(2)


def test_average_draw_count_excludes_stand_pat_outside_the_variant_rounds(importer, fresh_db) -> None:
    add_declared_fixture(importer, FIXTURE, "PokerStars", "PokerStars.COM")
    stored, *_ = importer.runImport()
    assert stored == 1
    # Later-round stands pat are not decisions a single-draw game can hold: they
    # must leave the mean as well as its sample.
    fresh_db.get_cursor().execute("UPDATE Gametypes SET category = '27_1draw'")

    result = run_query(fresh_db, Query(metric="average_draw_count"))

    assert result.rows[0].opportunities == 3
    assert result.rows[0].value == pytest.approx(5 / 3)


def test_draw_aggregates_cached_under_the_previous_semantics_are_rebuilt(importer, fresh_db) -> None:
    importer.addImportFile(str(DRAWMAHA_FIXTURE), "KingsClub")
    stored, *_ = importer.runImport()
    assert stored == 1
    query = Query(
        metric="opportunities",
        filters={"action_taken": ["discards", "stands pat"]},
        group_by=("draw_number",),
    )
    analytics_cache.cached_query(fresh_db, query)
    # What version 1 stored: the round counted from the player's prior draws.
    cursor = fresh_db.get_cursor()
    cursor.execute("UPDATE AnalyticsAggregates SET groupKey = ?", ('{"draw_number": 1}',))
    cursor.execute("UPDATE AnalyticsMeta SET value = '1' WHERE name = 'aggregate_version'")
    fresh_db.commit()

    assert analytics_cache.cached_query_if_fresh(fresh_db, query) is None
    rebuilt = analytics_cache.cached_query(fresh_db, query)

    assert {row.group["draw_number"]: row.opportunities for row in rebuilt.rows} == {None: 2}


def test_draw_scalar_catalog_has_bilingual_round_and_exchange_labels() -> None:
    registry = analytics_definitions.load_default_registry()
    for name in (
        "pat_1",
        "d1_1",
        "d2_1",
        "d3p_1",
        "d3_1",
        "d4_1",
        "d5_1",
        "avg_draw_1",
        "unknown_draw_1",
        "pat_2",
        "d1_2",
        "d2_2",
        "d3p_2",
        "d3_2",
        "d4_2",
        "d5_2",
        "avg_draw_2",
        "unknown_draw_2",
        "pat_3",
        "d1_3",
        "d2_3",
        "d3p_3",
        "d3_3",
        "d4_3",
        "d5_3",
        "avg_draw_3",
        "unknown_draw_3",
    ):
        display = registry.resolve(name).display
        assert display.label["en"]
        assert display.label["fr"]


def test_draw_scalar_can_be_selected_and_computed_in_a_hud_cell(importer, fresh_db) -> None:
    add_declared_fixture(importer, FIXTURE, "PokerStars", "PokerStars.COM")
    stored, *_ = importer.runImport()
    assert stored == 1

    choices = hud_panel_editor.stat_choices()
    assert any(choice.source == "analytics" and choice.name == "avg_draw_1" for choice in choices)
    provider = hud_analytics_stats.AnalyticsStatProvider(
        registry=analytics_definitions.load_default_registry(),
    )
    binding = hud_analytics_stats.AnalyticsStatBinding(stat_name="avg_draw_1", definition="avg_draw_1")
    player = hud_analytics_stats.PlayerScope(alias="cypis28")

    value = provider.compute(fresh_db, binding, player)
    below_sample = provider.compute(
        fresh_db,
        hud_analytics_stats.AnalyticsStatBinding(stat_name="avg_draw_1", definition="avg_draw_1", min_sample=2),
        player,
    )

    assert value.state == hud_analytics_stats.STATE_OK
    assert value.raw == pytest.approx(2)
    assert value.sample == 1
    assert below_sample.state == hud_analytics_stats.STATE_BELOW_SAMPLE


def test_draw_definition_excludes_non_draw_discard_actions(importer, fresh_db) -> None:
    add_declared_fixture(importer, FIXTURE, "PokerStars", "PokerStars.COM")
    stored, *_ = importer.runImport()
    assert stored == 1

    # Irish Poker is stored as base="hold" even though its mandatory turn
    # discard is represented by the same action type as a draw decision.
    cursor = fresh_db.get_cursor()
    cursor.execute("UPDATE Gametypes SET base = 'hold'")

    definition = analytics_definitions.load_default_registry().resolve("draw_decision_distribution")
    result = analytics_definitions.run_definition(fresh_db, definition)
    assert result.rows == []

    # The reusable dimensions also refuse to label non-draw actions with a
    # draw number or card count when a caller omits the built-in definition.
    unscoped = run_query(
        fresh_db,
        Query(
            metric="opportunities",
            filters={"action_taken": ["discards", "stands pat"]},
            group_by=("draw_number", "cards_drawn"),
        ),
    )
    assert {(row.group["draw_number"], row.group["cards_drawn"]): row.opportunities for row in unscoped.rows} == {
        (None, None): 7
    }


def test_drawmaha_round_without_structural_street_is_unknown(importer, fresh_db) -> None:
    importer.addImportFile(str(DRAWMAHA_FIXTURE), "KingsClub")
    stored, *_ = importer.runImport()
    assert stored == 1

    result = run_query(
        fresh_db,
        Query(
            metric="opportunities",
            filters={"action_taken": ["discards", "stands pat"]},
            group_by=("draw_number", "cards_drawn"),
        ),
    )
    assert {(row.group["draw_number"], row.group["cards_drawn"]): row.opportunities for row in result.rows} == {
        (None, 1): 1,
        (None, 2): 1,
    }


def test_single_draw_variant_does_not_expose_later_decisions(importer, fresh_db) -> None:
    add_declared_fixture(importer, FIXTURE, "PokerStars", "PokerStars.COM")
    stored, *_ = importer.runImport()
    assert stored == 1
    fresh_db.get_cursor().execute("UPDATE Gametypes SET category = '27_1draw'")

    result = run_query(
        fresh_db,
        Query(
            metric="opportunities",
            filters={"action_taken": ["discards", "stands pat"]},
            group_by=("draw_number", "cards_drawn"),
        ),
    )
    assert result.rows
    assert {row.group["draw_number"] for row in result.rows if row.group["draw_number"] is not None} == {1}
    registry = analytics_definitions.load_default_registry()
    later_pat = analytics_definitions.run_definition(fresh_db, registry.resolve("pat_2"))
    later_average = analytics_definitions.run_definition(fresh_db, registry.resolve("avg_draw_3"))
    assert not later_pat.rows or later_pat.rows[0].opportunities == 0
    assert not later_average.rows or later_average.rows[0].opportunities == 0


@pytest.mark.parametrize("category, max_exchange", [("badugi", 4), ("badacey", 5), ("badeucey", 5)])
def test_draw_exchange_limit_uses_variant_hand_size(importer, fresh_db, category, max_exchange) -> None:
    add_declared_fixture(importer, FIXTURE, "PokerStars", "PokerStars.COM")
    stored, *_ = importer.runImport()
    assert stored == 1
    cursor = fresh_db.get_cursor()
    cursor.execute("UPDATE Gametypes SET category = ?", (category,))
    cursor.execute(
        "SELECT handId, actionNo FROM HandsActions "
        "WHERE actionType = 'discards' AND numDiscarded > 0 ORDER BY actionNo LIMIT 2",
    )
    first, second = cursor.fetchall()
    cursor.execute(
        "UPDATE HandsActions SET numDiscarded = 4 WHERE handId = ? AND actionNo = ?",
        first,
    )
    cursor.execute(
        "UPDATE HandsActions SET numDiscarded = 5 WHERE handId = ? AND actionNo = ?",
        second,
    )

    grouped = run_query(
        fresh_db,
        Query(
            metric="opportunities",
            filters={"draw_number": [1, 1], "action_taken": ["discards", "stands pat"]},
            group_by=("cards_drawn",),
        ),
    )
    counts = {row.group["cards_drawn"]: row.opportunities for row in grouped.rows}
    assert counts.get(4) == 1
    assert counts.get(5, 0) == (1 if max_exchange == 5 else 0)
    assert counts.get(None, 0) == (1 if max_exchange == 4 else 0)

    registry = analytics_definitions.load_default_registry()
    d4 = analytics_definitions.run_definition(fresh_db, registry.resolve("d4_1"))
    assert len(d4.rows) == 1 and d4.rows[0].actions == 1
    d5 = analytics_definitions.run_definition(fresh_db, registry.resolve("d5_1"))
    assert len(d5.rows) == 1 and d5.rows[0].actions == (1 if max_exchange == 5 else 0)


def test_merge_zero_discard_events_are_stand_pat_decisions(importer, fresh_db) -> None:
    importer.addImportFile(str(MERGE_FIXTURE), "Merge")
    stored, *_ = importer.runImport()
    assert stored == 1

    result = run_query(
        fresh_db,
        Query(
            metric="opportunities",
            filters={"action_taken": ["discards", "stands pat"]},
            group_by=("draw_number", "cards_drawn"),
        ),
    )
    grouped = {(row.group["draw_number"], row.group["cards_drawn"]): row.opportunities for row in result.rows}
    assert grouped == {
        (1, 1): 1,
        (1, 2): 1,
        (2, 0): 1,
        (2, 1): 1,
        (3, 0): 2,
    }

    cursor = fresh_db.get_cursor()
    cursor.execute(
        "SELECT handId, actionNo FROM HandsActions WHERE actionType = 'discards' AND numDiscarded = 1 LIMIT 1",
    )
    hand_id, action_no = cursor.fetchone()
    cursor.execute(
        "UPDATE HandsActions SET numDiscarded = -1 WHERE handId = ? AND actionNo = ?",
        (hand_id, action_no),
    )
    unknown = run_query(
        fresh_db,
        Query(
            metric="opportunities",
            filters={"action_taken": ["discards", "stands pat"]},
            group_by=("draw_number", "cards_drawn"),
        ),
    )
    assert {(row.group["draw_number"], row.group["cards_drawn"]): row.opportunities for row in unknown.rows} == {
        (1, 2): 1,
        (1, None): 1,
        (2, 0): 1,
        (2, 1): 1,
        (3, 0): 2,
    }
