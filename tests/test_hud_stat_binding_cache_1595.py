"""HUD cells sharing a query retain their own definition and presentation."""

from types import SimpleNamespace

from fpdb_3_legacy import analytics_definitions as definitions
from fpdb_3_legacy import stat_editor, stat_packs
from fpdb_3_legacy.analytics_query import QueryRow
from fpdb_3_legacy.hud_analytics_stats import STATE_OK, AnalyticsStatBinding, AnalyticsStatProvider, PlayerScope


def test_cached_cells_with_same_query_keep_their_own_labels(monkeypatch):
    registry = definitions.DefinitionRegistry()
    for name, label in (("user.first", "First"), ("user.second", "Second")):
        registry.add(definitions.parse_definition({
            "name": name, "metric": "frequency", "filters": {"street": "preflop"},
            "numerator": {"action_taken": "raises"},
            "display": {"label": label, "format": "percentage", "min_sample": 1},
        }))
    provider = AnalyticsStatProvider(registry, use_aggregate_cache=False)
    calls = []

    def execute(_db, query):
        calls.append(query)
        row = QueryRow({}, 10, 5, 50.0, "bp", frequency_bp=5000)
        return SimpleNamespace(rows=[row]), False

    monkeypatch.setattr(provider, "_execute", execute)
    scope = PlayerScope("Aster", "PokerStars.FR")
    bindings = [AnalyticsStatBinding("cell_a", "user.first"), AnalyticsStatBinding("cell_b", "user.second"),
                AnalyticsStatBinding("cell_c", "user.first")]
    requests = [(binding, scope) for binding in bindings]
    for _ in range(2):
        values = provider.compute_batch(None, requests)
        for binding, label in zip(bindings, ("First", "Second", "First"), strict=True):
            value = values[(*binding.key(), scope.key())]
            assert (value.stat_name, value.definition, value.label, value.state) == (
                binding.stat_name, binding.definition, label, STATE_OK,
            )
    assert len(calls) == 1


def test_missing_or_disabled_pack_never_uses_a_native_cell_with_the_same_name(tmp_path, monkeypatch):
    pack = stat_editor.save_draft({
        "metric": "frequency", "filters": {"street": "preflop"}, "numerator": {"action_taken": "raises"},
        "display": {"label": "Custom", "format": "percentage", "min_sample": 1},
    }, "custom", tmp_path)
    custom = AnalyticsStatBinding("fold_to_cbet_flop", pack.definitions[0].name)
    builtin = AnalyticsStatBinding("builtin", "fold_to_cbet_flop")
    scope = PlayerScope("Aster", "PokerStars.FR")

    def read():
        registry = definitions.load_default_registry(packs_dir=tmp_path)
        provider = AnalyticsStatProvider(registry, use_aggregate_cache=False)
        calls = []

        def execute(_db, query):
            calls.append(query)
            return SimpleNamespace(rows=[QueryRow({}, 10, 5, 50.0, "bp", frequency_bp=5000)]), False

        monkeypatch.setattr(provider, "_execute", execute)
        values = provider.compute_batch(None, [(custom, scope), (builtin, scope)])
        return values[(*custom.key(), scope.key())], values[(*builtin.key(), scope.key())], calls

    custom_value, builtin_value, _ = read()
    assert custom_value.state == builtin_value.state == STATE_OK
    stat_packs.set_enabled(pack.id, False, tmp_path)
    custom_value, builtin_value, calls = read()
    assert custom_value.state == "unknown_definition" and custom_value.text == "-"
    assert builtin_value.state == STATE_OK and len(calls) == 1
    stat_packs.uninstall_pack(pack.id, tmp_path)
    custom_value, builtin_value, calls = read()
    assert custom_value.state == "unknown_definition" and builtin_value.state == STATE_OK and len(calls) == 1
