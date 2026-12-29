# PartyPoker tournament result audit

The hand converter currently recognizes English placement lines and explicit
EUR or USD prizes. A placement or congratulations line without an amount
leaves the prize unknown. An explicit zero remains zero. The summary stores
these separately as SQL NULL and 0, respectively. Repeated imports can fill an
unknown prize without creating another entry.

The synthetic tests in `tests/test_partypoker_summary.py` cover these cases,
including identical names and tournament numbers at two sites. Tournament
awards are stored in the tournament tables, separately from hand chips.

The audit leaves the following cases open for further work.

- French result lines are not recognized by the current English patterns.
- Re-entry lines do not establish an entry identifier in the hand adapter.
- KO and PKO prize and bounty lines are not parsed by this adapter. No bounty
  amount is inferred from the buy-in.
- The adapter uses a single currency for all prizes and converts amounts to
  hundredths. Mixed currencies and greater source precision need explicit
  handling before they can be supported.
- Conflicting authoritative summaries and manual entries need provenance and
  conflict handling. The shared tournament update path does not currently
  provide a reliable source-priority rule.
- Results-report and reconstruction parity still need dedicated end-to-end
  certification. The current checks cover SQLite tournament rows.

Keep unsupported client formats out of automatic recovery until their
evidence and identity rules have been verified.
