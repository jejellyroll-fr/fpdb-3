"""Indented PokerStars archive exports retain the same player identities."""

from pathlib import Path

from fpdb_3_legacy.Configuration import Config
from fpdb_3_legacy.PokerStarsToFpdb import PokerStars
from tests.helpers.parser_regression import file_snapshot
from tests.test_pokerstars_internal_blank_lines import HAND


def test_indented_archive_matches_unindented_history(tmp_path):
    config = Config(file=str(Path(__file__).resolve().parents[1] / "HUD_config.xml.example"))
    snapshots = []
    for name, text in (
        ("plain", HAND),
        ("archive", "".join(" " + line for line in HAND.splitlines(keepends=True))),
    ):
        source = tmp_path / (name + ".txt")
        source.write_text(text, encoding="utf-8")
        parser = PokerStars(config, in_path=str(source), autostart=False)
        parser.start()
        assert parser.numErrors == parser.numPartial == 0
        snapshots.append(file_snapshot(parser.getProcessedHands()))
    assert len(snapshots[0]) == 1
    assert snapshots[0] == snapshots[1]
