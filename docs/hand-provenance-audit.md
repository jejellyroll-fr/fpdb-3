# Read-only hand provenance audit

Run the tool against an explicitly supplied, closed SQLite snapshot. It uses
SQLite's immutable read-only mode and refuses a nonempty WAL or journal.
Do not point it at a live database. It never creates a backup or opens the
application database by default.
The audit hashes the supplied snapshot before and after review to detect
same-size rewrites even when timestamps are restored. This requires two
sequential reads of the snapshot file.

```sh
python3 tools/audit_hand_provenance.py --database /path/to/snapshot.sqlite --format json
python3 tools/audit_hand_provenance.py --database /path/to/snapshot.sqlite --evidence /path/to/evidence.jsonl
```

Optional evidence is JSONL with one record per internal hand ID. A record
may include `room`, `confidence` (`explicit` or `candidate`) and
`expected_legacy_id`. Use `explicit` only for an independently verified
original and an authoritative room name. Supply the expected legacy ID only
when its mapping is independently known. No raw values are included in output.
Room names are compared without regard to case or surrounding whitespace.
Different skins and generic format names remain distinct, so use the stored
canonical room name when supplying verified evidence.
Evidence must be a regular UTF-8 file with at most 65,536 bytes per line,
including the line ending. Duplicate JSON keys, repeated hand IDs and
nonstandard JSON numbers are refused. Identifier strings retain leading zeros.

Counts describe relationships and possible attribution risks. Repeated IDs
across rooms, public database hero seats, summary-only tournaments, and missing
originals can be legitimate. An ID mismatch alone cannot establish truncation.
Older schemas report unavailable checks. Hands never stored cannot be recovered
from SQL. Other database engines are unsupported by this tool.

For recovery, retain the original database and independently verified histories.
Review conflicts and propose any reimport or repair separately on a disposable
copy. This tool performs no repair, reassignment, deletion, or publication.

## Legacy Full Tilt headers

An explicit Full Tilt header in Stars-format text selects the legacy Full Tilt
room for compatibility. The header alone does not establish a native source or
an ID namespace. The parser counts this as explicit, unresolved evidence.
The provenance storage change excludes unresolved hands from statistics and
live HUD publication. Use the read-only audit and independent evidence before
treating such attribution as verified.
