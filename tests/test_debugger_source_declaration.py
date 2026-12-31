"""The debugger must reproduce the explicit source used by bulk import."""

import json

import pytest

from fpdb_3_legacy.hand_provenance import SourceDeclaration, SourceKind
from fpdb_3_legacy.parser_debug import debug_parse_file, debug_parse_text
from tests.test_stars_room_boundaries_2163 import history
from tools import parser_debugger


@pytest.mark.parametrize("room", ["GGPoker", "BetPlay"])
@pytest.mark.parametrize("trace", [False, True])
def test_declared_generic_history_is_debugged_like_import(tmp_path, legacy_config, room, trace):
    source = tmp_path / "synthetic.txt"
    text = history("Poker", 9001)
    if room == "BetPlay":
        from tests.test_evenbet_2216 import export

        text = export("Poker", 9001)
    source.write_text(text, encoding="utf-8")
    declaration = SourceDeclaration(room, SourceKind.NATIVE)
    report = debug_parse_file(source, legacy_config, trace_lines=trace, source_declaration=declaration)
    pasted = debug_parse_text(text, legacy_config, trace_lines=trace, source_declaration=declaration)
    assert report.detection.declared_room == room
    assert report.detection.declared_kind == "native"
    assert [hand.status for hand in report.hands] == ["ok"]
    assert [hand.status for hand in pasted.hands] == ["ok"]
    if trace:
        assert report.hands[0].lines


def test_cli_accepts_explicit_native_room(tmp_path, legacy_config, capsys):
    from pathlib import Path

    source = tmp_path / "synthetic.txt"
    source.write_text(history("Poker", 9001), encoding="utf-8")
    config = Path(__file__).resolve().parents[1] / "HUD_config.xml.example"
    assert parser_debugger.main([
        str(source), "--config", str(config), "--declare-native-room", "GGPoker", "--json", "--no-trace",
    ]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["detection"]["declared_room"] == "GGPoker"
    assert report["verdict"] == "ok"
