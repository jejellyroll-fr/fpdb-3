# SwC timestamp evidence

Modern SwCPoker headers in the checked corpus explicitly say UTC. The previous
reader treated every header as Eastern, shifting winter UTC hands five hours
forward and summer hands four hours forward. The new reader stores aware UTC
timestamps for explicit UTC, GMT and ET headers. Missing or unknown modern
zones and ambiguous or nonexistent Eastern daylight-saving times are rejected.

The 2013 format has no zone in its observed headers. Its existing Eastern
interpretation is retained for compatibility. The original zone cannot be
established from those headers alone.

| Corpus hand | Expected UTC |
| --- | --- |
| 305151477 | 2026-11-08 17:10:02 |
| 305151389 | 2026-11-08 17:05:41 |
| 305151201 | 2026-11-08 16:56:19 |
| 305152125 | 2026-11-08 17:30:23 |

Tests cover import, reload, duplicate import, ordering, winter and summer ET
controls, DST transitions, host timezone independence and session grouping.
Stored timestamps represent UTC. Daily currency conversion should derive its
date from that UTC instant and the explicitly chosen rate-date timezone.
Calendar display dates likewise require the configured display timezone.

## Assess a database copy

For a consistent SQLite copy, run

```sh
python -m fpdb_3_legacy.swc_time_audit /path/to/copy.sqlite3 --display-zone America/New_York
```

Add `--histories /path/to/original-swc.txt` for each available export when
the database has no archive. Conflicting headers remain unverifiable.

The tool opens the copy read-only. It reports affected, unaffected and
unverifiable hands. An affected hand requires a unique matching archived
header and a stored timestamp matching the old Eastern interpretation of an
explicit UTC or GMT time. Other mismatches remain unverifiable. Missing or conflicting
archives and legacy headers without explicit zones cannot establish a correction.

Calendar counts compare the stored and evidenced dates in the selected zone.
Session boundary counts compare 30-minute gaps and currency changes per player
using only SwC hands with complete evidence. Players with incomplete evidence
are skipped. These are indicative boundaries, and do not rebuild stored
sessions or account for other rooms.

No automatic correction is performed. Reimporting a duplicate does not repair
an existing timestamp. Many installations have no RawHands archive, so a
historical assessment may require the original room exports.

The counteraudit matrix identifies TZ-01 through TZ-06 and HIST-01 through
HIST-08. Identical repeated headers are one piece of evidence. Different
headers for the same hand remain unverifiable, regardless of archive order
or a matching export. A header for another hand cannot establish a time.
The historical tests verify byte-for-byte preservation of the SQLite copy.
Daily reporting rates use the UTC date of the stored instant.

The import/reload cases SWC-00 through SWC-03 cover winter and summer UTC
and ET. SWC-04 through SWC-07 correspond, in order, to the four corpus
hands in the table above. The session test covers the 30-minute threshold
and a currency change.
