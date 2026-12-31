"""PKR table messages must not become separate hand histories."""

import re
from pathlib import Path

from fpdb_3_legacy.PkrToFpdb import Pkr
from tests.test_phenom_converter import make_legacy_config

ROOT = Path(__file__).resolve().parents[1]


def test_rebuy_between_and_within_hands_does_not_split():
    first = "Table #12 - Example\nStarting Hand #101\nPlayer1 calls $1"
    second = "Table #12 - Example\nStarting Hand #102\nPlayer2 folds"
    text = first + "\n\nPlayer1 rebuys $5\n\nPlayer2 rebuys $2\n\n" + second
    parts = re.split(Pkr.re_SplitHands, text)
    assert len(parts) == 2
    assert "Player2 rebuys $2" in parts[0]
    assert parts[1] == second


def test_bulk_history_with_rebuys_only_reports_the_truncated_prefix(tmp_path):
    source = ROOT / "regression-test-files/cash/PKR/Flop/NLHE-10max-USD-0.02-0.04-201206.txt"
    converter = Pkr(config=make_legacy_config(tmp_path), in_path=str(source), autostart=True)
    assert len(converter.getProcessedHands()) == 47
    # The fixture begins with the end of a hand whose header is absent.
    assert converter.numPartial == 1
    assert converter.numErrors == 0
