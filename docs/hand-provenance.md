# Hand provenance contract

The room, network, identifier namespace, text format and version, producer,
and source kind are separate fields. Missing values remain null. An explicit
header supplies a room marker without proving that the text is native. A user
declaration records its own evidence. A contradictory explicit room rejects
the hand. A generic PokerStars-format header can have been rewritten.

The compatibility path preserves the existing PokerStars skin selection for
ordinary imports. Its provenance has no resolved room or namespace and its
kind is unknown. A path or currency may influence legacy skin selection but
cannot establish provenance. No converter is inferred from a header or
filename. The parser exposes reason counts without paths or hand text.

The versioned JSON record is the proposed storage interface for #1613.
Historical rows have unknown provenance unless independently evidenced.
Declared conversions are refused by the PokerStars adapter until the storage
and identifier namespace contract can be applied atomically.

The current integration attaches decisions to parsed PokerStars-format hands
and aggregates reason counts in the importer. Persistence, report and HUD
eligibility for provisional records, other adapters, and the manual declaration
workflow remain open under #2164 and #2168. Existing compatibility imports still
use their legacy statistics behavior until that work lands.

Explicit header markers and unknown-kind declarations do not establish native
origin. The adapter rejects unverified declarations, unsupported or
date-incompatible native declarations, and conversions without lossless
storage. Identifier namespaces are recorded only when explicitly supplied.
Reason counts are committed after a file attempt succeeds and exclude a
trailing hand rewound for retry.
