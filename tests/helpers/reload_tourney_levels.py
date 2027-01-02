"""Check tournament levels through a fresh SQLite process."""

import sys
from pathlib import Path

from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.Hand import hand_factory
from tests.helpers.analytics_golden import build_config


def main():
    config = build_config(Path(sys.argv[1]), config_file=sys.argv[2])
    db = Database(config)
    try:
        assert [hand_factory(int(i), config, db).level for i in sys.argv[3:]] == ["6", "VII"]
    finally:
        db.disconnect()


if __name__ == "__main__":
    main()
