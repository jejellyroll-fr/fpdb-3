# Local import recovery journal

The recovery journal is an opt-in metadata store in an explicitly supplied,
existing profile directory. Construct `RecoveryJournal(profile, enabled=True)`
to use it. Disabled instances do not open or create files. The journal keeps
the newest 2,000 entries at most, and `clear()` removes its entries.

Capture records only when the parser knows the exact original byte offset and
length. The metadata includes the source namespace, encoding, parser and
version, rejection reason, previous status, and SHA-256 digests of the source
and selected bytes. The local database contains source paths and must remain
private. It contains no history text. New files are created with owner-only
permissions where the operating system supports them.

`verify_record` accepts explicitly selected candidate files for relocation.
It checks both digests before returning bytes. A renamed unchanged file is
reported as relocated, a changed source as modified and an absent source as
missing. Equal filenames or timestamps never establish identity.

This module provides the local storage and verification primitives. Import
capture can be enabled explicitly with
`importer.enable_recovery_journal(profile_directory)` and disabled with
`importer.disable_recovery_journal()`. Capture requires a native declaration
with an explicit ID namespace. It stores only unique, exact byte matches from
the original source, including original newline encoding. Shared-header,
ambiguous, changed and oversized records are skipped. Journal failures do not
interrupt the import.

## Local command-line review

For a single native PokerStars file with an independently verified ID namespace,
the existing bulk importer can opt in to capture. The configured database is
used for the import as usual. Supply an existing private profile directory.

```sh
python -m fpdb_3_legacy.GuiBulkImport -x -C /path/to/config.xml -f /path/to/history.txt \
  --declare-native-room PokerStars.COM --recovery-profile /private/profile \
  --source-namespace stars-com
python -m tools.preview_import_recovery --profile /private/profile --list
python -m tools.preview_import_recovery --profile /private/profile --preview 1 \
  --snapshot /path/to/closed-copy.sqlite --verified-room PokerStars.COM
```

The preview requires a closed SQLite copy and the independently verified native
room for the recorded namespace. It supports the PokerStars NLHE parser and
never applies changes. Use `--source /path/to/relocated.txt` to verify a moved
source. `--expected-revision` checks a previously reviewed revision. Add
`--show-details` only when private hand facts may be printed to the terminal.
The default output omits source paths and hand facts.

The copy must be an existing SQLite file without WAL, journal or shared-memory
sidecars, even empty ones. A sidecar appearing during review invalidates the
preview. For a live database, arrange a separate consistent backup and close
that backup before selecting it. The preview does not create one.

To delete all entries in the selected journal, run
`python -m tools.preview_import_recovery --profile /private/profile --clear`.
The source files remain untouched. Server database previews and a graphical
review interface are not available through this command.

PokerStars capture records a parser revision independently of the application
version. Increment its entry in `recovery_parser_versions.py` when parser
changes affect acceptance or recovered facts. Review requires a newer revision.
Records with an unknown revision cannot establish an upgrade and are refused.
