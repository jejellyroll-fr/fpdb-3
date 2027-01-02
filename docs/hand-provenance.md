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
The PokerStars adapter refuses declared conversions until the storage and
identifier namespace contract can be applied atomically.

Integrated adapters attach decisions to parsed hands and aggregate reason
counts in the importer. Provisional hands remain stored
for review and are excluded from import-time statistical caches, cache rebuilds,
HUD notifications and the cash-profit, detailed-player, opponent, session,
position and tournament chip-EV reports. Statistical category, currency and
position filters also exclude them. Historical
rows with null provenance retain their existing statistics behavior. Older
compatibility records with a null resolution flag and a provenance record are
also excluded. Rebuild derived caches to remove previously cached provisional
hands. Other report paths and adapters still require verification under #2164.
Resolving a provisional hand requires rebuilding its
derived statistics. No automatic historical relabelling is performed.

Explicit header markers and unknown-kind declarations do not establish native
origin. The adapter rejects unverified declarations, unsupported or
date-incompatible native declarations, and conversions without lossless
storage. Identifier namespaces are recorded only when explicitly supplied.
Reason counts are committed after a file attempt succeeds and exclude a
trailing hand rewound for retry.

For an original history, select the native room explicitly in the
single-file import dialog or pass `--declare-native-room` to the import CLI.
This records the user's declaration. Undeclared imports remain available for
hand review and do not contribute to statistical caches or live HUD updates.
No historical records are relabelled automatically.

Converters without a source contract retain hands for review as provisional.
They do not contribute to canonical statistics or live HUD publication.

The room must match the format and any explicit room marker. Supported
declarations include PokerStars skins, Full Tilt, PartyPoker, Unibet, KingsClub, Merge, mapped EvenBet and iPoker rooms,
GGPoker, Winamax, BetRivers, CoinPoker, BetOnline Poker, Tiger Gaming and the
mapped WPN rooms. The room choices in the import dialog reflect the available
declarations. BetOnline network headers without a distinct site mapping are
refused. WPN headers do not identify a room, so a declaration is needed to
distinguish rooms sharing the same hand number. A declaration records the
operator's statement and does not independently verify the source.
Merge uses the existing network-level site entry. Its XML header does not identify
an individual skin, and the original hyphenated hand identifier is retained.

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
contains no filenames, player names or hand text. Adapters without provenance
integration do not yet record these decisions, so the count can be lower than
the number of hands encountered. The importer also exposes the same data through
`provenance_report()`.
