"""Import one local Poker Mavens tournament history into a configured database."""

import argparse
from pathlib import Path
from types import SimpleNamespace

from fpdb_3_legacy.poker_mavens_import import import_mavens_file


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("history", type=Path)
    parser.add_argument("--config", type=Path, required=True, help="Existing fpdb configuration XML")
    parser.add_argument("--server-scope", required=True, help="Stable identifier for the source server")
    parser.add_argument("--timezone", required=True, help="IANA time zone used by the source server")
    parser.add_argument("--buyin-currency", required=True, help="Tournament buy-in currency")
    parser.add_argument("--max-seats", type=int, choices=range(2, 11), required=True)
    parser.add_argument("--declare-native", action="store_true", help="Declare this an original native history")
    args = parser.parse_args(argv)
    if not args.history.is_file() or not args.config.is_file():
        parser.error("History and configuration must be existing files")

    from fpdb_3_legacy.Configuration import Config
    from fpdb_3_legacy.Database import Database

    config = Config(file=str(args.config))
    db = Database(config)
    try:
        if db.wrongDbVersion:
            parser.error("Upgrade the configured database before importing")
        result = import_mavens_file(
            SimpleNamespace(config=config, database=db),
            args.history,
            server_scope=args.server_scope,
            server_timezone=args.timezone,
            buyin_currency=args.buyin_currency,
            max_seats=args.max_seats,
            native_declared=args.declare_native,
        )
    finally:
        db.disconnect()
    print(f"Stored {result.stored}; duplicates {result.duplicates}; conflicts {result.conflicts}; invalid {result.invalid}; "
          f"unsupported {result.unsupported}")
    return int(bool(result.conflicts or result.invalid or result.unsupported))


if __name__ == "__main__":
    raise SystemExit(main())
