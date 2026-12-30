"""Export an explicit set of stored hands from a read-only local SQLite database."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sqlite3
from pathlib import Path

from fpdb_3_legacy.Configuration import Config
from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.Hand import hand_factory
from fpdb_3_legacy.plo4_closing_prefix import export_closing_prefixes, prefix_bytes
from fpdb_3_legacy.SQL import Sql


def _write_private_new(path: Path, data: bytes) -> None:
    """Never overwrite a source or an existing export."""
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as stream:
        stream.write(data)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, required=True)
    parser.add_argument("--config", type=Path, required=True, help="existing FPDB configuration XML")
    parser.add_argument("--hand-id", type=int, action="append", required=True, help="explicit database ID, repeatable")
    parser.add_argument("--hero", required=True, help="local player name")
    parser.add_argument("--key-file", type=Path, required=True, help="local secret of at least 16 bytes")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--local-map", type=Path, help="optional private decision-to-database-ID mapping")
    args = parser.parse_args(argv)
    key = args.key_file.read_bytes()
    if len(key) < 16:
        parser.error("the key file must contain at least 16 bytes")
    config = Config(file=str(args.config.resolve(strict=True)))
    db = Database(config, sql=Sql(db_server="sqlite"), autoconnect=False)
    db.backend = Database.SQLITE
    db.connection = sqlite3.connect(args.database.resolve(strict=True).as_uri() + "?mode=ro", uri=True)
    try:
        document, lookup = export_closing_prefixes(
            args.hand_id, lambda hid: hand_factory(hid, config, db), hero=args.hero, key=key,
        )
    finally:
        db.connection.close()
    data = prefix_bytes(document)
    _write_private_new(args.output, data)
    if args.local_map:
        _write_private_new(args.local_map, (json.dumps(lookup, sort_keys=True) + "\n").encode())
    print(f"Exported {document['coverage']['exported']} decisions; SHA-256 {hashlib.sha256(data).hexdigest()}")
    print("Skipped " + json.dumps(document["coverage"]["skipped"], sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
