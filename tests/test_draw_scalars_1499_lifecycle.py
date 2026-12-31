"""Independent Draw scalar lifecycle and custom HUD pack checks (#1499).

The modified PokerStars histories below are synthetic continuations of a
pinned fixture. The original source is separately imported unchanged.
"""

import json
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest
from defusedxml import minidom
from PySide6.QtWidgets import QApplication, QLabel

from fpdb_3_legacy import analytics_cache, analytics_definitions, hud_analytics_stats, stat_packs
from fpdb_3_legacy.analytics_query import Query, run_query
from fpdb_3_legacy.analytics_rebuild import AnalyticsRebuilder
from fpdb_3_legacy.Aux_Hud import SimpleStat
from tests.helpers.declared_history import add_declared_fixture

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "tests/fixtures/hands/pokerstars/draw/triple_draw.txt"
REGISTRY = analytics_definitions.load_default_registry()


def definition_result(db, name, registry=REGISTRY):
    return analytics_definitions.run_definition(db, registry.resolve(name), fragments=registry.fragments)


def synthetic_hand(tmp_path, number, count):
    text = SOURCE.read_text(encoding="utf-8").replace("Game #35839001292:", f"Game #{number}:", 1)
    if count != 2:
        text = text.replace("cypis28: discards 2 cards", f"cypis28: discards {count} cards", 1)
    path = tmp_path / f"synthetic-{number}.txt"
    path.write_text(text, encoding="utf-8")
    return path


def test_exact_counts_and_unknown_reconcile_with_grouped(importer, fresh_db, tmp_path):
    # Explicit synthetic first-round observations for one player: PAT, 1, 2,
    # 3, 4, 5, missing and invalid. No second-round row is manufactured.
    for index in range(8):
        add_declared_fixture(importer, synthetic_hand(tmp_path, 35839002000 + index, 2), "PokerStars", "PokerStars.COM")
    stored, *_ = importer.runImport()
    assert stored == 8
    cursor = fresh_db.get_cursor()
    cursor.execute(
        "SELECT A.handId, A.actionNo FROM HandsActions A JOIN Players P ON P.id=A.playerId "
        "WHERE P.name='cypis28' AND A.street=1 AND A.actionType='discards' ORDER BY A.handId"
    )
    decisions = cursor.fetchall()
    assert len(decisions) == 8
    for (hand, action), count in zip(decisions, (0, 1, 2, 3, 4, 5, None, -1), strict=True):
        cursor.execute(
            "UPDATE HandsActions SET actionType=?, numDiscarded=? WHERE handId=? AND actionNo=?",
            ("stands pat" if count == 0 else "discards", count, hand, action),
        )
    cursor.execute(
        "DELETE FROM HandsActions WHERE street=1 AND actionType IN ('discards','stands pat') "
        "AND playerId != (SELECT id FROM Players WHERE name='cypis28')"
    )
    filters = {"player": "cypis28", "draw_number": (1, 1), "action_taken": ("discards", "stands pat")}
    grouped = run_query(fresh_db, Query(metric="opportunities", filters=filters, group_by=("cards_drawn",)))
    assert {row.group["cards_drawn"]: row.opportunities for row in grouped.rows} == {
        0: 1,
        1: 1,
        2: 1,
        3: 1,
        4: 1,
        5: 1,
        None: 2,
    }
    expected = {"pat": 1, "d1": 1, "d2": 1, "d3p": 3, "d3": 1, "d4": 1, "d5": 1}
    for prefix, count in expected.items():
        (row,) = definition_result(fresh_db, f"{prefix}_1").rows
        assert (row.actions, row.opportunities) == (count, 6), prefix
    (row,) = definition_result(fresh_db, "avg_draw_1").rows
    assert (row.value, row.opportunities) == (2.5, 6)
    (row,) = definition_result(fresh_db, "unknown_draw_1").rows
    assert row.opportunities == 2


def test_incremental_import_cached_and_direct_draw_results_agree(importer, fresh_db, tmp_path):
    add_declared_fixture(importer, SOURCE, "PokerStars", "PokerStars.COM")
    stored, *_ = importer.runImport()
    assert stored == 1
    registry = REGISTRY
    frequency = analytics_definitions.resolve_query(registry.resolve("d2_1"), fragments=registry.fragments)
    average = analytics_definitions.resolve_query(registry.resolve("avg_draw_1"), fragments=registry.fragments)
    # Scope the same player across the original and the synthetic continuation.
    frequency.filters["player"] = "cypis28"
    average.filters["player"] = "cypis28"
    assert analytics_cache.is_cacheable(frequency)
    assert not analytics_cache.is_cacheable(average)

    def verify(query, opportunities, actions, value):
        direct = run_query(fresh_db, query).rows[0]
        cached = analytics_cache.cached_query(fresh_db, query).rows[0]
        assert (direct.opportunities, direct.actions) == (opportunities, actions)
        assert direct.value == pytest.approx(value)
        if query.metric == "frequency":
            assert direct.frequency_bp == actions * 10000 // opportunities
        assert cached.as_dict() == direct.as_dict()

    verify(frequency, 1, 1, 1)
    verify(average, 1, 0, 2)
    assert analytics_cache.cached_query_if_fresh(fresh_db, frequency) is not None
    add_declared_fixture(importer, synthetic_hand(tmp_path, 35839002099, 4), "PokerStars", "PokerStars.COM")
    stored, *_ = importer.runImport()
    assert stored == 1
    assert analytics_cache.cached_query_if_fresh(fresh_db, frequency) is None
    verify(frequency, 2, 1, 1)
    verify(average, 2, 0, 3)
    result = AnalyticsRebuilder(fresh_db, None).run(["action_events"])
    assert result.failed == 0 and result.rebuilt == 2
    fresh_db.rebuild_cache(None, None, "HudCache")
    analytics_cache.invalidate_aggregates(fresh_db, "test full rebuild")
    verify(frequency, 2, 1, 1)
    verify(average, 2, 0, 3)


def installed_draw_registry(tmp_path):
    source = tmp_path / "source-pack"
    shutil.copytree(ROOT / "docs/examples/example-preflop-pack", source)
    manifest_path = source / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest.update(id="qa.draw", name="Draw QA", fragments={}, definitions=["stats/draw.json"], presets=[])
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    core = json.loads((ROOT / "fpdb_3_legacy/analytics_definitions.d/core.json").read_text(encoding="utf-8"))
    builtins = {stat["name"]: stat for stat in core["stats"]}
    stats = []
    for builtin, custom in (("avg_draw_1", "qa.draw.mean"), ("d2_1", "qa.draw.two")):
        stat = dict(builtins[builtin])
        stat["name"] = custom
        stats.append(stat)
    (source / "stats/draw.json").write_text(json.dumps({"schema_version": 1, "stats": stats}), encoding="utf-8")
    packs = tmp_path / "packs"
    stat_packs.install_pack(source, packs)
    archive = stat_packs.export_pack("qa.draw", tmp_path / "draw.fpdbstats", packs)
    restored = tmp_path / "restored"
    stat_packs.install_pack(archive, restored)
    return analytics_definitions.load_default_registry(packs_dir=restored)


def test_installed_draw_pack_hud_cells_and_minimum(importer, fresh_db, tmp_path):
    add_declared_fixture(importer, SOURCE, "PokerStars", "PokerStars.COM")
    stored, *_ = importer.runImport()
    assert stored == 1
    registry = installed_draw_registry(tmp_path)
    provider = hud_analytics_stats.AnalyticsStatProvider(registry=registry)
    config = SimpleNamespace(
        doc=minidom.parseString(
            '<stat_sets><ss name="draw">'
            '<stat _stat_name="mean" data_source="analytics" data_definition="qa.draw.mean" data_min_sample="1"/>'
            '<stat _stat_name="two" data_source="analytics" data_definition="qa.draw.two" data_min_sample="1"/>'
            '<stat _stat_name="needs_two" data_source="analytics" data_definition="qa.draw.mean" data_min_sample="2"/>'
            "</ss></stat_sets>"
        )
    )
    session = hud_analytics_stats.AnalyticsStatSession.from_config(config, provider, stat_set="draw")
    scope = hud_analytics_stats.PlayerScope(alias="cypis28", site="PokerStars.COM")
    values = {binding.stat_name: provider.compute(fresh_db, binding, scope) for binding in session.bindings}
    session.publish({1: values})
    assert values["mean"].raw == pytest.approx(2)
    assert values["two"].raw == pytest.approx(100)
    assert values["needs_two"].state == hud_analytics_stats.STATE_BELOW_SAMPLE
    assert session.text_for("needs_two", 1) == analytics_definitions.NO_DATA
    app = QApplication.instance() or QApplication([])
    aw = SimpleNamespace(
        aw_class_label=QLabel,
        hud=SimpleNamespace(layout=SimpleNamespace(hh_seats={1: 1}), hand_instance=None),
        aux_params={"font_size": 8},
        analytics_session=lambda: session,
    )
    cells = {}
    for name in ("mean", "two", "needs_two"):
        cell = SimpleStat(name, 1, "default", aw)
        cell.update(1, {1: {"screen_name": "cypis28"}})
        cells[name] = cell.lab.text()
    assert cells["mean"] == values["mean"].rendered
    assert cells["two"] == values["two"].rendered
    assert cells["needs_two"] == analytics_definitions.NO_DATA
    assert app is not None
    add_declared_fixture(importer, synthetic_hand(tmp_path, 35839002100, 4), "PokerStars", "PokerStars.COM")
    stored, *_ = importer.runImport()
    assert stored == 1
    session.on_import()
    assert session.is_stale and session.text_for("mean", 1) == analytics_definitions.NO_DATA
    values = {binding.stat_name: provider.compute(fresh_db, binding, scope) for binding in session.bindings}
    session.publish({1: values})
    assert not session.is_stale
    assert (values["mean"].raw, values["mean"].sample) == (3, 2)
    assert (values["two"].raw, values["two"].sample) == (50, 2)
    assert values["needs_two"].state == hud_analytics_stats.STATE_OK
    cell = SimpleStat("needs_two", 1, "default", aw)
    cell.update(1, {1: {"screen_name": "cypis28"}})
    assert cell.lab.text() == values["needs_two"].rendered


@pytest.mark.parametrize(
    ("filename", "rounds"),
    [
        ("5card_draw.txt", {1: {0: 1, 3: 1}}),
        ("badugi.txt", {1: {0: 1, 1: 1}, 2: {0: 2}, 3: {0: 2}}),
    ],
)
def test_native_variant_rounds_match_source_ledger(importer, fresh_db, filename, rounds):
    add_declared_fixture(importer, SOURCE.parent / filename, "PokerStars", "PokerStars.COM")
    stored, *_ = importer.runImport()
    assert stored == 1
    grouped = definition_result(fresh_db, "draw_decision_distribution")
    assert {(row.group["draw_number"], row.group["cards_drawn"]): row.opportunities for row in grouped.rows} == {
        (number, count): total for number, counts in rounds.items() for count, total in counts.items()
    }
    for number in (1, 2, 3):
        counts = rounds.get(number, {})
        sample = sum(counts.values())
        for prefix, selected in (
            ("pat", lambda count: count == 0),
            ("d1", lambda count: count == 1),
            ("d2", lambda count: count == 2),
            ("d3p", lambda count: count >= 3),
            ("d3", lambda count: count == 3),
            ("d4", lambda count: count == 4),
            ("d5", lambda count: count == 5),
        ):
            rows = definition_result(fresh_db, f"{prefix}_{number}").rows
            if filename == "badugi.txt" and prefix == "d5":
                # A four-card game cannot exchange five cards.
                assert not rows or rows[0].opportunities == 0
            elif sample:
                assert len(rows) == 1
                assert (rows[0].actions, rows[0].opportunities) == (
                    sum(total for count, total in counts.items() if selected(count)),
                    sample,
                )
            else:
                assert not rows or rows[0].opportunities == 0
        rows = definition_result(fresh_db, f"avg_draw_{number}").rows
        if sample:
            assert rows[0].value == pytest.approx(sum(k * v for k, v in counts.items()) / sample)
        else:
            assert not rows or rows[0].opportunities == 0


def test_native_drawmaha_does_not_invent_round_identity(importer, fresh_db):
    path = ROOT / "regression-test-files/cash/KingsClub/Draw/2-7 Drawmaha-FL-USD-60-120-202108.showdown.txt"
    importer.addImportFile(str(path), "KingsClub")
    stored, *_ = importer.runImport()
    assert stored == 1
    grouped = definition_result(fresh_db, "draw_decision_distribution")
    assert {(row.group["draw_number"], row.group["cards_drawn"]): row.opportunities for row in grouped.rows} == {
        (None, 1): 1,
        (None, 2): 1,
    }
    for number in (1, 2, 3):
        rows = definition_result(fresh_db, f"pat_{number}").rows
        assert not rows or rows[0].opportunities == 0


def test_exact_five_uses_only_variants_with_five_cards(importer, fresh_db):
    # A mixed sample contains three 2-7 decisions and two Badugi decisions.
    # D5 is applicable to the former only. Other buckets use all five.
    for path in (SOURCE, SOURCE.parent / "badugi.txt"):
        add_declared_fixture(importer, path, "PokerStars", "PokerStars.COM")
    stored, *_ = importer.runImport()
    assert stored == 2
    cursor = fresh_db.get_cursor()
    cursor.execute(
        "UPDATE HandsActions SET numDiscarded=5 WHERE street=1 AND actionType='discards' "
        "AND playerId=(SELECT id FROM Players WHERE name='cypis28')"
    )
    cursor.execute(
        "UPDATE HandsActions SET numDiscarded=4 WHERE street=1 AND actionType='discards' "
        "AND playerId=(SELECT id FROM Players WHERE name='Player3')"
    )
    for name, actions, sample in (("d3p_1", 2, 5), ("d4_1", 1, 5), ("d5_1", 1, 3)):
        (row,) = definition_result(fresh_db, name).rows
        assert (row.actions, row.opportunities) == (actions, sample)
