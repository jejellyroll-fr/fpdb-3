"""List, clear or preview an explicitly selected local recovery journal."""

import argparse
import json
import shutil
import sqlite3
import sys
import tempfile
from dataclasses import asdict
from pathlib import Path

from fpdb_3_legacy.hand_provenance import SourceDeclaration, SourceKind, native_room_names
from fpdb_3_legacy.import_recovery_journal import RecoveryJournal
from fpdb_3_legacy.import_recovery_preview import preview_recovery
from fpdb_3_legacy.import_recovery_snapshot import recovery_snapshot
from fpdb_3_legacy.import_recovery_stars import stars_recovery_parser
from fpdb_3_legacy.recovery_parser_versions import parser_version

TEMPLATE = Path(__file__).resolve().parents[1] / "HUD_config.xml.example"


def _preview(args, records):
    from fpdb_3_legacy.Configuration import Config

    record = next((item for item in records if item.id == args.preview), None)
    if record is None or not args.snapshot or args.verified_room not in native_room_names():
        raise ValueError("An existing record, snapshot and verified native room are required")
    with tempfile.TemporaryDirectory(prefix="fpdb-recovery-config-") as directory:
        config_path = Path(directory) / "HUD_config.xml"
        shutil.copyfile(TEMPLATE, config_path)
        config = Config(file=str(config_path))
        declaration = SourceDeclaration(args.verified_room, SourceKind.NATIVE, id_namespace=record.namespace)
        parser = stars_recovery_parser(config, declaration)
        revisions = []
        with recovery_snapshot(args.snapshot, config, namespace=record.namespace, room=args.verified_room) as lookup:
            def read_identity(*identity):
                matches = lookup(*identity)
                revisions.extend(item.revision for item in matches)
                return matches

            result = preview_recovery(record, parser, read_identity, parser_name="PokerStars",
                                      parser_version=parser_version("PokerStars"), candidates=args.source,
                                      expected_revision=args.expected_revision)
    output = {"status": result.status, "source_status": result.source_status, "revisions": revisions}
    if args.show_details:
        output.update(old=asdict(result.old) if result.old else None, new=asdict(result.new) if result.new else None)
    return output


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", required=True, type=Path, help="Existing private journal directory")
    operation = parser.add_mutually_exclusive_group(required=True)
    operation.add_argument("--list", action="store_true")
    operation.add_argument("--clear", action="store_true", help="Delete all entries in this journal")
    operation.add_argument("--preview", type=int, metavar="ID")
    parser.add_argument("--snapshot", type=Path, help="Explicit closed SQLite snapshot")
    parser.add_argument("--verified-room", help="Native room independently verified for this namespace")
    parser.add_argument("--source", type=Path, action="append", default=[], help="Explicit relocated source file")
    parser.add_argument("--expected-revision", help="Previously reviewed stored revision")
    parser.add_argument("--show-details", action="store_true", help="Print private hand facts to this terminal")
    args = parser.parse_args(argv)
    try:
        if not args.profile.is_dir():
            raise ValueError("Profile directory does not exist")
        journal = RecoveryJournal(args.profile, enabled=True)
        if args.clear:
            journal.clear()
            result = {"status": "cleared"}
        else:
            records = journal.records()
            if args.list:
                result = [{"id": r.id, "namespace": r.namespace, "parser": r.parser,
                           "parser_version": r.parser_version, "reason": r.reason,
                           "prior_status": r.prior_status} for r in records]
            else:
                result = _preview(args, records)
    except (OSError, sqlite3.Error, ValueError, RuntimeError):
        print("Recovery review failed. Check the explicit profile, record, snapshot and room.", file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
