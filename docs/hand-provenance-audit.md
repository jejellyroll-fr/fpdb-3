# Read-only hand provenance audit

Run the tool against an explicitly supplied, closed SQLite snapshot. It uses
SQLite's immutable read-only mode and refuses WAL, journal or shared-memory
sidecars, including empty files and symlinks. Supply a closed standalone
snapshot. A live database may have uncheckpointed changes that immutable
mode cannot see.
Empty files and files without a SQLite header are refused. A valid older
snapshot without hand tables reports the relevant checks as unavailable.
Do not point it at a live database. It never creates a backup or opens the
application database by default.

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
The audit refuses results if the snapshot or evidence file changes during
the run. Supply a closed snapshot and a stable evidence file for each audit.

Counts describe relationships and possible attribution risks. Repeated IDs
across rooms, public database hero seats, summary-only tournaments, and missing
originals can be legitimate. An ID mismatch alone cannot establish truncation.
Older schemas report unavailable checks. Hands never stored cannot be recovered
from SQL. Other database engines are unsupported by this tool.

Report version 3 also counts stored provenance as historical unknown, resolved,
unresolved or invalid. Invalid includes malformed or duplicate-key JSON,
oversized records and disagreement with the resolved flag. These counts check
the storage contract and do not independently verify the declared room.
The room comparison counts consistent declarations, mismatches for review,
unverifiable site links and ambiguous joins. It excludes invalid and unresolved
records. A mismatch can reflect a room alias and requires independent evidence.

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

## Declared converted histories

For supported PokerStars-format exports, the manual import preview accepts a
converted history when the original room is supported, the original ID
namespace is supplied, and the user attests that the IDs are the original room’s
hand IDs. The original network may also be supplied when known. Use a stable
namespace for the original room’s ID system. The stored
provenance retains the converted source kind, network, optional converter, namespace and
hand ID. An explicit conflicting header or an ID the legacy numeric schema
cannot represent is refused. The attestation records the user’s declaration and
does not independently verify the converter or the original history.
