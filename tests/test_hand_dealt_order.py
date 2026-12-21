"""Hold'em/Omaha ``Dealt to`` groups are stable across hash seeds (#1394)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = "tests/fixtures/hands/betclic/plo_cash_2026.txt"


def test_dealt_and_shown_only_lines_follow_seat_order_across_hash_seeds() -> None:
    """Keep the groups separate, omit duplicates and retain only recorded cards."""
    code = (
        "import copy, io, json\n"
        "from fpdb_3_legacy.BetclicToFpdb import Betclic\n"
        "from fpdb_3_legacy.Configuration import Config\n"
        f"hand = Betclic(config=Config(), in_path={FIXTURE!r}, autostart=True).getProcessedHands()[0]\n"
        "def export(value):\n"
        "    out = io.StringIO(); value.writeHand(out); return out.getvalue()\n"
        "grouped = copy.deepcopy(hand)\n"
        "grouped.hero = ''\n"
        "grouped.shown.add('Villain2')\n"
        "grouped.holecards['PREFLOP']['Villain2'] = [None, ['As', 'Kd']]\n"
        "single = copy.deepcopy(grouped)\n"
        "single.dealt = {'Hero'}\n"
        "single.shown = {'Villain1'}\n"
        "single.holecards['PREFLOP']['Villain1'] = [None, ['Qs', 'Jd']]\n"
        "print(json.dumps([export(hand), export(grouped), export(single)]))\n"
    )
    exports: list[list[str]] = []
    for seed in ("0", "1", "2", "3", "42"):
        env = {
            **os.environ,
            "PYTHONHASHSEED": seed,
            "LC_ALL": "C.UTF-8",
            "TZ": "UTC",
            "PYTHONPATH": str(ROOT) + os.pathsep + os.environ.get("PYTHONPATH", ""),
        }
        # nosemgrep: python.lang.security.audit.dangerous-subprocess-use-audit.dangerous-subprocess-use-audit
        result = subprocess.run(  # nosec B603 - fixed argv, no shell
            [sys.executable, "-c", code],
            cwd=ROOT,
            env=env,
            capture_output=True,
            text=True,
            check=True,
            timeout=120,
        )
        exports.append(json.loads(result.stdout))

    assert all(value == exports[0] for value in exports[1:]), "full hand output changed with hash seed"
    base_lines = [line for line in exports[0][0].splitlines() if line.startswith("Dealt to ")]
    assert base_lines == [
        "Dealt to Hero [4c 4d Kh 3c]",
        "Dealt to Villain3 [Ah Ks 4s 3h]",
        "Dealt to Villain4 [2c Kc Td As]",
    ]

    grouped_lines = [line for line in exports[0][1].splitlines() if line.startswith("Dealt to ")]
    assert grouped_lines == [
        "Dealt to Hero [4c 4d Kh 3c]",
        "Dealt to Villain3 [Ah Ks 4s 3h]",
        "Dealt to Villain4 [2c Kc Td As]",
        "Dealt to Villain2 [As Kd]",
    ]
    assert len({line.split(" [", 1)[0] for line in grouped_lines}) == len(grouped_lines)

    single_lines = [line for line in exports[0][2].splitlines() if line.startswith("Dealt to ")]
    assert single_lines == ["Dealt to Hero [4c 4d Kh 3c]", "Dealt to Villain1 [Qs Jd]"]

    # Seat, action, collection and amount output from the real fixture stays intact.
    assert "Villain1: posts small blind €0.02\n" in exports[0][0]
    assert "Villain2: posts big blind €0.05\n" in exports[0][0]
    assert "Villain4 collected €0.76 from pot\n" in exports[0][0]
    assert "Total pot €0.80 | Rake €0.04\n" in exports[0][0]
