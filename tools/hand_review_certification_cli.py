"""Run the Hand Review certification harness (#976)."""

from __future__ import annotations

import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from tools.hand_review_certification.cli import main  # noqa: E402  # pylint: disable=wrong-import-position

if __name__ == "__main__":
    raise SystemExit(main())
