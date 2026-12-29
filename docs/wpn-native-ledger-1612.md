# WPN native settlement checks

The read-only diagnostic supports the PRR Omaha HiLow cash summary form with
explicit rake and jackpot fee, as observed in the repository's disconnected
2016 fixture. It captures the summary before parsing. The native pot is the
amount paid after charges. The diagnostic adds the two recorded charges to
compare it with the reconstructed contested pot. No fee is inferred.

`compare_wpn_seats` separately compares each recorded net bet and collection
with the parsed seat ledger. It also checks the native win/loss arithmetic.
Missing or ambiguous seat rows cannot certify the seat ledger. Equal totals
can conceal a transfer between seats, which the seat comparison detects.

The tests cover the pinned fixture, a one-cent transfer between winners,
missing and conflicting rows, unsupported headers and CRLF input. The existing
WPN import test independently checks SQL totals, repeat import and reopening.
Other WPN summary forms, historical prevalence and per-pot allocation remain
outside this diagnostic's certification.

Run `python -m pytest -q tests/test_wpn_native_ledger_1612.py tests/test_wpn_disconnect_1747.py tests/test_wpn_dead_blind_1748.py tests/test_native_settlement_evidence_1612.py`.
