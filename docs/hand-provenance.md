# Hand provenance contract

The room, network, identifier namespace, text format and version, producer,
and source kind are separate fields. Missing values remain null. An explicit
header supplies a room marker without proving that the text is native. A user
declaration records its own evidence. A contradictory explicit room rejects
the hand. A generic PokerStars-format header can have been rewritten.

The compatibility path preserves the existing PokerStars skin selection for
reviewing ordinary imports. Its provenance has no resolved room or namespace
and its kind is unknown. A path or currency may influence legacy skin selection
but cannot establish provenance. No converter is inferred from a header or
filename. The parser exposes reason counts without paths or hand text.

The versioned JSON record is stored in `Hands.sourceProvenance` alongside
`sourceResolved`. Both columns are nullable and added by the schema migration.
Historical rows have unknown provenance unless independently evidenced.
Declared conversions are refused by the PokerStars adapter until the storage
and identifier namespace contract can be applied atomically.

The current integration attaches decisions to parsed PokerStars-format hands
and aggregates reason counts in the importer. Provisional hands remain stored
for review and are excluded from import-time statistical caches, cache rebuilds,
HUD notifications and the cash-profit, detailed-player, opponent, session,
position and tournament chip-EV reports. Statistical category, currency and
position filters also exclude them. Historical
rows with null provenance retain their existing statistics behavior. Older
compatibility records with a null resolution flag and a provenance record are
also excluded. Rebuild derived caches to remove previously cached provisional
hands. Other
report paths, other adapters and the manual declaration workflow remain open
under #2164 and #2168. Resolving a provisional hand requires rebuilding its
derived statistics. No automatic historical relabelling is performed.

Explicit header markers and unknown-kind declarations do not establish native
origin. The adapter rejects unverified declarations, unsupported or
date-incompatible native declarations, and conversions without lossless
storage. Identifier namespaces are recorded only when explicitly supplied.
Reason counts are committed after a file attempt succeeds and exclude a
trailing hand rewound for retry.

For an original PokerStars history, select the native room explicitly in the
single-file import dialog or pass `--declare-native-room` to the import CLI.
This records the user's declaration. Undeclared imports remain available for
hand review and do not contribute to statistical caches or live HUD updates.
No historical records are relabelled automatically.

For Auto Import, stop the importer and use **Declare a native PokerStars
history folder** to confirm a configured room and its folder for the current
session. The declaration applies to matching hand histories as they arrive.
Keep converted histories in a separate folder. Changing the configured path or
introducing overlapping watched folders revokes the declaration. Restarting
the application requires a new declaration. Tournament summaries and other
text formats are not covered.

Study Explorer analytics, hand and decision drill-downs, and aggregate caches
exclude unresolved provenance. Historical rows with no provenance remain
eligible. Databases without the provenance columns retain the historical
behavior until migration. The analytics cache version changes when this
eligibility rule changes so older aggregates are rebuilt.

The headless import accepts `--provenance-json` to print an additional JSON
line containing a versioned `hand_provenance` summary. Its `by_reason` counts
cover recorded source decisions for that run, including refused hands.
`unresolved` counts decisions without a supported declaration. The summary
contains no filenames, player names or hand text. Other adapters do not yet
record these decisions, so the count can be lower than the number of hands
encountered. The importer also exposes the same data through
`provenance_report()`.
