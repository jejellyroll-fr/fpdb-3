# Truncated WPN and PokerStars histories

The controls in `tests/test_truncated_history_1754.py` use bundled regression
histories. Each is paired with a copy cut immediately before the summary.
No live import policy was changed. The results describe these examples only.

| Format | Result without summary | Evidence needed before considering recovery |
| --- | --- | --- |
| WPN cash | Rejected | Explicit collections and independently evidenced rake and jackpot fees |
| WPN legacy tournament | Rejected | Completed action stream and independent chip totals |
| PokerStars walk | Rejected | Winner identity and completion evidence |
| PokerStars KO / PKO | Rejected | Chip ledger plus independently reported bounty and prize evidence |
| PokerStars side pot | Rejected | Eligible winners, pot allocation and a single uncalled-bet return |
| PokerStars cash | Rejected | Complete actions, collections and any applicable charges |

The WPN disconnect example from #1747 also requires the seat summary to
establish the amount of an otherwise amountless action. Missing or conflicting
evidence must not be filled from the pot residual. Unknown cards remain unknown.
An interrupted write can end after a collection line, so a balanced ledger alone
does not establish completion.

The tests cover a one-cent change, missing collections and actions, duplicated
refunds, missing showdown evidence and ambiguous bounty lines. These variants
remain rejected. Complete controls reconcile contributions after returns with
collections and documented charges. SQLite comparisons check hand, player,
action and available pot fields after a rejected copy, a complete copy and a
duplicate import. Some formats do not populate `HandsPots`; the comparison
preserves that absence. The legacy fixture is normalized for the file
importer because its export separates every line with a blank line.

Upstream proposals [#156](https://github.com/PokeitCo/fpdb-chaz/pull/156) and
[#157](https://github.com/PokeitCo/fpdb-chaz/pull/157) motivate the audit.
No summary-free variant was accepted in this sample. A broader recovery rule
would need an independently verifiable completion signal and format-specific
tests before enabling it.

## WPN cash jackpot fees

The modern cash and PLO8 controls include a separate `JP Fee` in the summary.
The displayed total may be net of charges. The cash check reconciles the
action ledger with independently reported awards, rake and jackpot fee.
Removing or changing the fee by a cent rejects the hand. A subsequent complete
copy imports once and a duplicate creates no additional payout.

`tests/test_wpn_jackpot_evidence_1754.py` checks both parser and SQLite
persistence paths. Summary-free copies remain rejected.

The run-it-twice cash control also reconciles both boards against the action
ledger. Malformed or duplicate fee totals are rejected. The existing
`test_truncated_history_1754.py` controls separately cover tournament chips,
walks, KO and PKO evidence, side pots with returns, and missing showdown data.
Those controls retain their original format-specific import policies.
