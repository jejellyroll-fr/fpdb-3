"""writeHand export text must not depend on PYTHONHASHSEED (#1230 class).

Hand.writeHand joined sets when writing a draw hero's kept/new cards and the
hero's discards — the draw-round ``Dealt to`` lines and actionString's
discards bracket — so the exported text's card order varied with the hash
seed (measured on the pre-fix code: four distinct export digests across four
seeds for one triple-draw hand). The joins now sort; these tests sweep seeds
in subprocesses and pin both one identical export and the sorted card order.
"""

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FIXTURE = "regression-test-files/cash/KingsClub/Draw/2-7 Triple Draw Lowball-FL-USD-40-80-202101.txt"

PROBE = (
    "import sys, hashlib; sys.path.insert(0, '.')\n"
    "from io import StringIO\n"
    "from fpdb_3_legacy.Configuration import Config\n"
    "from fpdb_3_legacy.KingsClubToFpdb import KingsClub\n"
    f"p = KingsClub(config=Config(), in_path={FIXTURE!r}, autostart=True)\n"
    "hand = list(p.getProcessedHands())[0]\n"
    "out = StringIO()\n"
    "hand.writeHand(out)\n"
    "text = out.getvalue()\n"
    "print(hashlib.sha256(text.encode()).hexdigest())\n"
    "print('\\n'.join(line for line in text.splitlines() if line.startswith('Dealt to Hero [')))\n"
)


def _export_under_seed(seed: str) -> tuple[str, str]:
    """The export digest and the hero's dealt-to lines under one hash seed."""
    env = dict(
        os.environ,
        PYTHONHASHSEED=seed,
        PYTHONPATH=str(ROOT) + os.pathsep + os.environ.get("PYTHONPATH", ""),
    )
    # nosemgrep: python.lang.security.audit.dangerous-subprocess-use-audit.dangerous-subprocess-use-audit
    result = subprocess.run(  # nosec B603 - fixed argv, no shell
        [sys.executable, "-c", PROBE],
        capture_output=True,
        text=True,
        env=env,
        cwd=ROOT,
        check=True,
    )
    digest, _, dealt = result.stdout.partition("\n")
    return digest, dealt


def test_writehand_export_is_identical_across_hash_seeds() -> None:
    exports = {_export_under_seed(seed) for seed in ("0", "1", "2", "3", "42")}
    assert len(exports) == 1, f"writeHand output depends on the hash seed: {exports}"


def test_draw_hero_card_brackets_are_sorted() -> None:
    """The kept/new card brackets come out in sorted order, not set order."""
    _, dealt = _export_under_seed("0")
    assert "Dealt to Hero [4c 6h 8h] [3c 6c]" in dealt
    assert "Dealt to Hero [3c 4c 6h 8h] [2c]" in dealt
