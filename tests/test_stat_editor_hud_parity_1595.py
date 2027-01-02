"""Compare editor previews with HUD cells on synthetic imported decisions (#1595)."""

from fpdb_3_legacy import analytics_definitions as definitions
from fpdb_3_legacy import hud_analytics_stats as hud
from fpdb_3_legacy import stat_editor as editor
from fpdb_3_legacy.hand_provenance import SourceDeclaration, SourceKind
from tests.test_stars_room_boundaries_2163 import history


def test_preview_matches_hud_and_preserves_unavailable_states(tmp_path, importer, fresh_db, monkeypatch):
    source = tmp_path / "synthetic.txt"
    source.write_text("\n".join(history("PokerStars", n) for n in range(8101, 8104)), encoding="utf-8")
    assert importer.addImportFile(
        str(source), source_declaration=SourceDeclaration("PokerStars.COM", SourceKind.NATIVE)
    )
    assert importer.runImport()[0] == 3

    data = {
        "name": "user.editor.parity.stat",
        "metric": "frequency",
        "filters": {"street": "preflop"},
        "numerator": {"action_taken": "folds"},
        "display": {"label": {"en": "Fold", "fr": "Abandon"}, "format": "percentage", "min_sample": 1},
    }
    definition = editor.draft_definition(data)
    pack = editor.save_draft(data, "parity", tmp_path / "packs")
    registry = definitions.DefinitionRegistry()
    registry.add(pack.definitions[0])
    provider = hud.AnalyticsStatProvider(registry, locale="fr", use_aggregate_cache=False)
    binding = hud.AnalyticsStatBinding(pack.definitions[0].name, pack.definitions[0].name)
    scope = hud.PlayerScope(alias="Aster", site="PokerStars.COM")
    preview = editor.preview(fresh_db, definition, {"street": "preflop", **scope.filters()})
    value = provider.compute(fresh_db, binding, scope)
    assert (preview["eligible"], preview["numerator"]) == (3, 3)
    assert (value.state, value.sample, value.numerator, value.raw) == (hud.STATE_OK, 3, 3, 100.0)
    assert value.rendered == preview["display"][0][1]
    assert value.label == "Abandon"

    stricter = hud.AnalyticsStatBinding(binding.stat_name, binding.definition, min_sample=4)
    low = provider.compute(fresh_db, stricter, scope)
    assert (low.state, low.sample, low.rendered) == (hud.STATE_BELOW_SAMPLE, 3, "-")
    stricter_data = {**data, "display": {**data["display"], "min_sample": 4}}
    low_preview = editor.preview(fresh_db, editor.draft_definition(stricter_data),
                                 {"street": "preflop", **scope.filters()})
    assert low_preview["display"][0][1] == low.rendered
    unknown = provider.compute(fresh_db, binding, hud.PlayerScope())
    assert unknown.state == hud.STATE_UNKNOWN_PLAYER and unknown.raw is None
    absent = provider.compute(fresh_db, binding, hud.PlayerScope(alias="Nobody", site="PokerStars.COM"))
    assert absent.state == hud.STATE_BELOW_SAMPLE and absent.raw is None
    refused = provider.compute(fresh_db, binding, scope, {"board_rank": "A"})
    assert refused.state == hud.STATE_UNSUPPORTED and refused.raw is None

    def failed_query(*_args):
        raise RuntimeError("synthetic query failure")

    monkeypatch.setattr(hud, "run_query", failed_query)
    fresh_provider = hud.AnalyticsStatProvider(registry, use_aggregate_cache=False)
    failed = fresh_provider.compute(fresh_db, binding, scope)
    assert failed.state == hud.STATE_ERROR and failed.raw is None
    assert "synthetic query failure" in failed.reason
