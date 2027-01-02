"""Stat editor validation, pack round trips and decision previews."""

import os
from types import SimpleNamespace

import pytest

from fpdb_3_legacy import analytics_definitions as definitions
from fpdb_3_legacy import analytics_query as analytics
from fpdb_3_legacy import stat_editor as editor
from fpdb_3_legacy import stat_packs
from tests.helpers.declared_history import NATIVE_POKERSTARS


def draft(**changes):
    return {
        "name": "user.editor.test.stat",
        "metric": "frequency",
        "filters": {"street": "preflop"},
        "numerator": {"action_taken": "raises"},
        "display": {"label": {"en": "Test", "fr": "Essai"}, "format": "percentage", "min_sample": 10},
        **changes,
    }


def test_pack_round_trip_and_collision(tmp_path):
    root = tmp_path / "profile1"
    pack = editor.save_draft(draft(), "test", root)
    assert pack.definitions[0].display.label_for("fr") == "Essai"
    with pytest.raises(stat_packs.PackError, match="already installed"):
        editor.save_draft(draft(), "test", root)
    archive = tmp_path / "shared.fpdbstats"
    stat_packs.export_pack(pack.id, archive, root)
    other = tmp_path / "profile2"
    imported = stat_packs.install_pack(archive, other)
    assert imported.definitions[0].as_dict() == pack.definitions[0].as_dict()
    copied = editor.read_editor_pack("test", other).definitions[0]
    renamed = editor.editable_data(copied, {})
    renamed["display"]["label"] = {"en": "Renamed", "fr": "Essai"}
    editor.save_draft(renamed, "test", other, replace=True)
    editor.save_draft(renamed, "copy", other)
    assert editor.read_editor_pack("test", other).definitions[0].display.label_for() == "Renamed"
    assert editor.read_editor_pack("copy", other).id != pack.id


def test_invalid_drafts_leave_existing_pack_untouched(tmp_path):
    editor.save_draft(draft(), "test", tmp_path)
    original = (tmp_path / "user.editor.test" / "stats" / "stat.json").read_bytes()
    for data in (
        draft(filters={"not_a_filter": "x"}),
        draft(fragments=["loop"]),
        draft(metric="SELECT * FROM Hands"),
        draft(filters={"position": "not-a-position"}),
    ):
        with pytest.raises((ValueError, TypeError)):
            editor.save_draft(data, "test", tmp_path, replace=True)
        assert (tmp_path / "user.editor.test" / "stats" / "stat.json").read_bytes() == original
    with pytest.raises(ValueError):
        editor.save_draft(draft(), "../escape", tmp_path)


def test_clone_resolves_fragments_and_compiles_for_backends():
    registry = definitions.load_default_registry(include_packs=False)
    source = next(d for d in registry.all() if d.fragments)
    data = editor.editable_data(source, registry.fragments)
    clone = editor.draft_definition(data)
    assert not clone.fragments
    assert clone.to_query().filters == definitions.resolve_query(source, fragments=registry.fragments).filters
    for backend in ("sqlite", "postgresql", "mysql"):
        compiled = definitions.compile_definition(clone, backend=backend, placeholder="?" if backend == "sqlite" else "%s")
        assert compiled.sql


@pytest.mark.parametrize("successes", [0, 31])
@pytest.mark.parametrize("metric", ["frequency", "action_count"])
def test_reference_partition_and_multiple_decisions(monkeypatch, successes, metric):
    # 269 decisions, with two decisions per hand. The 17 outside the
    # population never contribute to the denominator or numerator.
    all_ids = [(i // 2, "player", i % 2 + 1) for i in range(269)]
    definition = editor.draft_definition(draft(metric=metric, display={"label": "Test", "format": "count"}))

    def ids(_db, query):
        if query.filters.get("action_taken"):
            return all_ids[:successes]
        if query.filters.get("street"):
            return all_ids[:250]
        return all_ids

    monkeypatch.setattr(analytics, "run_decision_ids", ids)
    monkeypatch.setattr(analytics, "run_query", lambda *_args: SimpleNamespace(rows=[]))
    result = editor.preview(None, definition, {})
    assert (result["candidates"], result["eligible"], result["numerator"], result["excluded"]) == (269, 250, successes, 19)
    assert result["hands"] == 135
    assert not any(state == "numerator" for _, state in result["decisions"][250:])


@pytest.mark.qt
def test_editor_keyboard_clone_and_reopen(qtbot, tmp_path):
    from PySide6.QtCore import Qt

    from fpdb_3_legacy.stat_editor_dialog import StatEditorDialog

    dialog = StatEditorDialog(packs_dir=tmp_path)
    qtbot.addWidget(dialog)
    dialog.resize(540, 440)
    dialog.show()
    dialog.source.setCurrentIndex(1)
    dialog.load_source()
    assert dialog.editing_slug is None
    dialog.duplicate()
    dialog.slug.setText("clone")
    dialog.label.setText("Clone")
    dialog.language.setCurrentText("fr")
    dialog.label.setText("Copie")
    dialog.language.setCurrentText("en")
    dialog.save()
    assert dialog.editing_slug == "clone"
    dialog.load_source()
    assert dialog.slug.isReadOnly()
    dialog.tabs.setFocus()
    qtbot.keyClick(dialog.tabs, Qt.Key.Key_Right)
    if output := os.environ.get("FPDB_STAT_EDITOR_SCREENSHOT"):
        assert dialog.grab().save(output)
    assert editor.read_editor_pack("clone", tmp_path).definitions[0].display.label_for() == "Clone"
    assert editor.read_editor_pack("clone", tmp_path).definitions[0].display.label_for("fr") == "Copie"


def test_real_query_preview(importer, fresh_db):
    from tests.helpers import analytics_golden as golden

    importer.addImportFile(str(next(iter(golden.golden_files()))), "PokerStars", source_declaration=NATIVE_POKERSTARS)
    assert importer.runImport()[0] > 0
    definition = editor.draft_definition(draft())
    result = editor.preview(fresh_db, definition, None)
    assert result["eligible"] == result["candidates"]
    assert result["excluded"] == 0
    assert result["numerator"] <= result["eligible"]
    assert all(len(identity) == 3 for identity, _state in result["decisions"])


def test_saved_editor_stat_hud_survives_pack_disable_and_reenable(tmp_path, importer, fresh_db):
    from fpdb_3_legacy import hud_analytics_stats as hud
    from fpdb_3_legacy import hud_panel_editor
    from tests.test_stars_room_boundaries_2163 import history

    source = tmp_path / "synthetic.txt"
    source.write_text(history("PokerStars", 1001), encoding="utf-8")
    assert importer.addImportFile(str(source), source_declaration=NATIVE_POKERSTARS)
    assert importer.runImport()[0] == 1
    pack = editor.save_draft(draft(display={"label": "Test", "format": "percentage", "min_sample": 0}), "test", tmp_path)
    name = pack.definitions[0].name
    binding = hud.AnalyticsStatBinding.from_attributes({"_stat_name": "vpip", "data_source": "analytics",
                                                       "data_definition": name})
    scope = hud.PlayerScope(alias="Aster", site="PokerStars.COM")

    def restart():
        registry = definitions.load_default_registry(packs_dir=tmp_path)
        return registry, hud.AnalyticsStatProvider(registry=registry, use_aggregate_cache=False)

    registry, provider = restart()
    assert name in {choice.name for choice in hud_panel_editor.analytics_choices(registry)}
    first = provider.compute(fresh_db, binding, scope)
    assert first.state == hud.STATE_OK and first.sample > 0
    stat_packs.set_enabled(pack.id, False, tmp_path)
    registry, provider = restart()
    assert name not in {choice.name for choice in hud_panel_editor.analytics_choices(registry)}
    missing = provider.compute(None, binding, scope)
    assert missing.state == hud.STATE_UNKNOWN_DEFINITION and missing.text == definitions.NO_DATA
    assert provider.counters.queries == 0
    assert hud.AnalyticsStatBinding.from_attributes({"_stat_name": "vpip"}) is None
    stat_packs.set_enabled(pack.id, True, tmp_path)
    _, provider = restart()
    restored = provider.compute(fresh_db, binding, scope)
    assert (restored.state, restored.raw, restored.sample, restored.numerator) == (
        first.state, first.raw, first.sample, first.numerator
    )


def test_legal_comparison_keeps_all_states_separate(monkeypatch):
    from fpdb_3_legacy import research_decision_explanations as explanations

    class Ledger:
        candidates = 269
        hands = 135
        numerator = 31
        counts = {"eligible": 250, "excluded": 17, "unknown": 1, "unsupported": 1}
        rate = 31 / 250
        closed = False

        def __init__(self, _db, filters, metric, min_sample, cancelled=None, max_selected=None):
            assert max_selected == editor.PREVIEW_LIMIT
            assert cancelled is None or callable(cancelled)
            assert filters == {"street": "preflop"}
            assert metric == explanations.OPENER_FOUR_BET
            assert min_sample == 10

        def page(self, offset, limit):
            rows = []
            for i in range(offset, min(offset + limit, self.candidates)):
                state = "eligible" if i < 250 else "excluded" if i < 267 else "unknown" if i == 267 else "unsupported"
                rows.append({"database_hand_id": i // 2, "player": "p", "action_no": i % 2 + 1,
                             "state": state, "numerator": i < 31, "reason": state})
            return rows

        def close(self):
            self.closed = True

    monkeypatch.setattr(explanations, "ExplanationHandle", Ledger)
    result = editor.legal_preview(None, editor.draft_definition(draft()), explanations.OPENER_FOUR_BET)
    assert result["rate"] == 0.124
    assert (result["candidates"], result["eligible"], result["numerator"]) == (269, 250, 31)
    assert (result["excluded"], result["unknown"], result["unsupported"]) == (17, 1, 1)
    assert len({identity for identity, _, _ in result["decisions"]}) == 269
    assert all(state != "numerator" for _, state, _ in result["decisions"][250:])


def test_legal_comparison_uses_source_bound_rules(importer, fresh_db, tmp_path):
    import shutil

    from fpdb_3_legacy import research_decision_explanations as explanations
    from tests.test_wave3_preflop_decisions import FIXTURES

    path = tmp_path / "99000000005.txt"
    shutil.copyfile(FIXTURES / path.name, path)
    importer.addImportFile(str(path), "PokerStars", source_declaration=NATIVE_POKERSTARS)
    assert importer.runImport()[0] > 0
    definition = editor.draft_definition(draft(filters={}, display={"label": "Test", "min_sample": 1}))
    fold = editor.legal_preview(fresh_db, definition, explanations.OPENER_FOLD_TO_THREE_BET)
    four = editor.legal_preview(fresh_db, definition, explanations.OPENER_FOUR_BET)
    assert fold["eligible"] == 1
    assert fold["numerator"] == 1
    assert four["eligible"] == 0
    assert four["excluded"] == 1
    assert four["rate"] is None


@pytest.mark.parametrize("filters", [
    {"game": ["holdem", "plo4"]},
    {"limit": ["nl", "pl"]},
    {"street": ["preflop", "flop"]},
    {"street": "flop"},
])
def test_legal_preview_rejects_mixed_or_unavailable_population(filters):
    from fpdb_3_legacy import research_decision_explanations as explanations

    with pytest.raises(ValueError, match="NLHE preflop"):
        explanations._nlhe_filters(filters)


@pytest.mark.parametrize("key", [
    "action_taken", "response", "enum_response", "all_in", "showdown_seen", "showdown_win",
])
def test_legal_preview_rejects_outcome_filtered_populations(key):
    from fpdb_3_legacy import research_decision_explanations as explanations

    with pytest.raises(ValueError, match="outcome filters"):
        explanations._nlhe_filters({key: ["folds"]})


@pytest.mark.parametrize("state", ["unknown", "unsupported"])
def test_legal_preview_preserves_source_bound_noneligible_states(
    importer, fresh_db, legacy_config, tmp_path, monkeypatch, state,
):
    import shutil
    from dataclasses import replace

    from fpdb_3_legacy import research_decision_explanations as explanations
    from fpdb_3_legacy.Hand import hand_factory
    from fpdb_3_legacy.raise_eligibility import HandDecisionTimeline
    from tests.test_wave3_preflop_decisions import FIXTURES

    path = tmp_path / "99000000005.txt"
    shutil.copyfile(FIXTURES / path.name, path)
    importer.addImportFile(str(path), "PokerStars", source_declaration=NATIVE_POKERSTARS)
    assert importer.runImport()[0] > 0
    timeline = explanations.hand_decision_timeline

    def incomplete(hand):
        result = timeline(hand)
        if state == "unsupported":
            return HandDecisionTimeline(None, "unsupported_betting_structure")
        decisions = {
            key: replace(decision, actions=replace(decision.actions, can_raise=None))
            for key, decision in result.decisions.items()
        }
        return replace(result, decisions=decisions)

    monkeypatch.setattr(explanations, "hand_decision_timeline", incomplete)
    definition = editor.draft_definition(draft(filters={}, display={"label": "Test", "min_sample": 1}))
    handle = explanations.ExplanationHandle(fresh_db, {}, explanations.OPENER_FOUR_BET)
    try:
        rows = handle.page()
        assert len(rows) == 1 and rows[0]["state"] == state
        row = rows[0]
        hand = hand_factory(row["database_hand_id"], legacy_config, fresh_db)
        direct, = explanations.explain_hand(
            hand, row["database_hand_id"], {(row["player"], row["action_no"])},
            explanations.OPENER_FOUR_BET, handle.snapshot,
        )
        preview = editor.legal_preview(fresh_db, definition, explanations.OPENER_FOUR_BET)
        assert (direct.state, direct.reason, direct.numerator) == (state, row["reason"], False)
        assert preview["decisions"] == [
            ((row["database_hand_id"], row["player"], row["action_no"]), state, direct.reason)
        ]
        assert preview[state] == 1 and preview["eligible"] == preview["numerator"] == 0
        assert preview["rate"] is None
    finally:
        handle.close()


def test_builtin_clone_and_pack_preserve_preview_decision_ids(importer, fresh_db, tmp_path):
    import shutil

    from fpdb_3_legacy import research_decision_explanations as explanations
    from tests.test_wave3_preflop_decisions import FIXTURES

    path = tmp_path / "99000000005.txt"
    shutil.copyfile(FIXTURES / path.name, path)
    importer.addImportFile(str(path), "PokerStars", source_declaration=NATIVE_POKERSTARS)
    assert importer.runImport()[0] > 0
    registry = definitions.load_default_registry(include_packs=False)
    source = next(d for d in registry.all() if d.name == "fold_to_3bet_preflop")
    data = editor.editable_data(source, registry.fragments)
    data["display"]["label"] = {"en": "My fold", "fr": "Mon fold"}
    data["display"]["min_sample"] = 1
    clone = editor.draft_definition(data)
    pack = editor.save_draft(data, "fold", tmp_path / "first")
    archive = tmp_path / "fold.fpdbstats"
    stat_packs.export_pack(pack.id, archive, tmp_path / "first")
    imported = stat_packs.install_pack(archive, tmp_path / "second").definitions[0]
    original = editor.preview(fresh_db, source, {})
    assert original["decisions"]
    for definition in (clone, imported):
        result = editor.preview(fresh_db, definition, {})
        assert result["decisions"] == original["decisions"]
        assert (result["eligible"], result["numerator"]) == (original["eligible"], original["numerator"])
    # Legal comparisons remain source-bound and independent of display changes.
    before = editor.legal_preview(fresh_db, source, explanations.OPENER_FOUR_BET)
    after = editor.legal_preview(fresh_db, imported, explanations.OPENER_FOUR_BET)
    assert before["decisions"] and before["decisions"] == after["decisions"]
    assert before["excluded"] == after["excluded"] == 1


def test_preview_values_are_readable():
    from fpdb_3_legacy.stat_editor_dialog import format_preview_values

    assert format_preview_values([({}, "25%"), ({"position": "BB"}, "50%")]) == "25%\nposition=BB: 50%"
    assert format_preview_values([]) == "-"


@pytest.mark.qt
def test_editor_uses_section_selector_when_tabs_do_not_fit(qtbot, tmp_path):
    from fpdb_3_legacy.stat_editor_dialog import StatEditorDialog

    dialog = StatEditorDialog(packs_dir=tmp_path)
    qtbot.addWidget(dialog)
    dialog.resize(540, 440)
    dialog.show()
    assert dialog.section_selector.isVisible()
    dialog.section_selector.setCurrentIndex(2)
    assert dialog.tabs.currentIndex() == 2
    dialog.section_selector.setCurrentIndex(dialog.tabs.count() - 1)
    assert not dialog.formula.isVisible()
    dialog.section_selector.setCurrentIndex(0)
    assert dialog.formula.isVisible()


def test_legal_preview_rejects_large_selection_before_reconstructing(monkeypatch):
    from contextlib import nullcontext

    from fpdb_3_legacy import research_decision_explanations as explanations

    monkeypatch.setattr(explanations, "_consistent_draw_read", lambda *_args, **_kwargs: nullcontext(None))

    def probe(_db, query):
        assert query.limit == editor.PREVIEW_LIMIT + 1
        assert query.filters["game"] == ["holdem"] and query.filters["limit"] == ["nl"]
        return [None] * query.limit

    def unexpected(*_args):
        pytest.fail("Hand reconstruction must not start for an oversized preview")

    monkeypatch.setattr(analytics, "run_decision_ids", probe)
    monkeypatch.setattr(explanations, "_selection_pages", unexpected)
    definition = editor.draft_definition(draft())
    with pytest.raises(ValueError, match="5,000"):
        editor.legal_preview(None, definition, explanations.OPENER_FOUR_BET)
