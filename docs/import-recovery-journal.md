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
capture and the recovery review interface require a parser with verified byte
boundaries. It performs no hand import, repair, publication or database writes
outside the explicitly enabled journal.
