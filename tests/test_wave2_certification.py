"""Independent controls for the Wave 2 migration and its historical defect."""

import ast
import multiprocessing
from pathlib import Path
from types import SimpleNamespace

import pytest

from fpdb_3_legacy import anonymize_hh
from fpdb_3_legacy.ImprovedErrorHandler import ScopedParseErrorHandler, get_improved_error_handler
from tests.test_wave2_seat_observation import TEXT

ROOT = Path(__file__).resolve().parents[1]


def test_no_production_addplayer_replacement():
    paths = [* (ROOT / "fpdb_3_legacy").rglob("*.py"), * (ROOT / "tools").rglob("*.py")]
    for path in paths:
        if any("pt4" in part.lower() or "pokertracker" in part.lower() for part in path.relative_to(ROOT).parts):
            continue
        tree = ast.parse(path.read_text(encoding="utf-8-sig"))
        for node in ast.walk(tree):
            if isinstance(node, (ast.Assign, ast.AnnAssign, ast.AugAssign)):
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                assert not any(isinstance(target, ast.Attribute) and target.attr == "addPlayer" for target in targets), path
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "setattr":
                assert not (len(node.args) > 1 and isinstance(node.args[1], ast.Constant)
                            and node.args[1].value == "addPlayer"), path



def test_historical_overlap_reproduced_in_isolated_process():
    # Reproduce the old save/install/restore sequence in a disposable interpreter.
    from tests.helpers.wave2_historical_hook import reproduce_historical_hook

    process = multiprocessing.get_context("spawn").Process(target=reproduce_historical_hook)
    process.start()
    process.join(15)
    if process.is_alive():
        process.terminate()
        process.join(5)
        pytest.fail("historical reproduction timed out")
    assert process.exitcode == 0


def test_seat_reassignment_in_reparse_is_rejected(tmp_path, monkeypatch):
    source = tmp_path / "synthetic.txt"
    source.write_text(TEXT, encoding="utf-8")
    work = tmp_path / "work"
    work.mkdir()
    anon = anonymize_hh.Anonymizer("PokerStars", anonymize_hh.Mapping(), work)
    parsed = anon.collect(source, None)
    original_parse = anonymize_hh._parse

    def altered(*args, **kwargs):
        result = original_parse(*args, **kwargs)
        result.seat_evidence[0][0] = (99, result.seat_evidence[0][0][1])
        return result

    monkeypatch.setattr(anonymize_hh, "_parse", altered)
    with pytest.raises(ValueError, match="no longer parses"):
        anon.anonymize(source, work / "output.txt", parsed)


def test_private_handler_never_clears_live_history(monkeypatch):
    from fpdb_3_legacy import ImprovedErrorHandler as handlers

    live = handlers.ImprovedErrorHandler()
    live.record_error("synthetic-live", "error", "incomplete", "synthetic")
    monkeypatch.setattr(handlers, "_error_handler_instance", live)
    before = live.get_error_statistics("synthetic-live")
    private = ScopedParseErrorHandler()
    private.record_error("synthetic-live", "error", "timeout", "synthetic")
    private.cleanup_file_history("synthetic-live")
    assert get_improved_error_handler() is live
    assert live.get_error_statistics("synthetic-live") == before


def test_observation_order_controls_aliases(tmp_path):
    def converter(*, seat_observer, **_kwargs):
        token = object()
        seat_observer(token, 2, "SyntheticZ", "10", None, False)
        seat_observer(token, 1, "SyntheticA", "10", None, False)
        return SimpleNamespace(numErrors=0, numPartial=0, getProcessedHands=lambda: [])

    parsed = anonymize_hh._parse(converter, None, tmp_path / "synthetic.txt")
    mapping = anonymize_hh.Mapping()
    for name in parsed.seated:
        mapping.add_name(name)
    assert mapping.names == {"SyntheticZ": "alice", "SyntheticA": "bob"}
