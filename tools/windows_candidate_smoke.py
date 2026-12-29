"""Run the frozen smoke and write a result even for a windowed executable."""

import json
import os
from pathlib import Path


def main() -> int:
    result = Path(os.environ["FPDB_CANDIDATE_SMOKE_RESULT"])
    try:
        import frozen_smoke

        status = "passed" if frozen_smoke.main() == 0 else "failed"
    except Exception:
        status = "failed"
    result.write_text(json.dumps({"status": status}), encoding="utf-8")
    return 0 if status == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
