# Side-pot self-money classification (#1277)

## Proposed convention

Preserve the room's recorded award unless independently reconciled commitments,
seat attribution and source labels establish an unmatched return. Never change
an explicitly recorded return into a second credit. A side-pot label alone is
insufficient. Apply any proven exception at the native parser boundary and check
the SQL reload and PHH round trip. Historical counter changes belong to #1457.

The new comparison helper is diagnostic only. It reports a candidate for a
balanced ledger with no existing return, a unique largest commitment and a
side award to that seat covering the excess only when the caller supplies
independent source-action evidence for that seat and amount. Without it the
result is insufficient and proposed totals remain unchanged. The caller must
establish that the inputs include all comparable debits and exclude common or
external money. The result records the residual, convention and source.
It does not authorize an automatic rewrite of a hand.

## Controls

| Control | Recorded view | Candidate view |
| --- | --- | --- |
| PartyPoker short blind, cents | 5 gross, 5 awarded, 0 returned, 0 rake | 2 contested, 2 awarded, 3 returned, 0 rake |
| Everest explicit PUSH, source cents | 1,150 gross, 650 awarded, 500 returned, 0 rake | Unchanged |
| Three-player genuine side award, synthetic units | 500 gross, 500 awarded, 0 returned | Unchanged |

In the PartyPoker control, Hero's net is −1 cent and Player5's is +1 cent in
both views. The native parser already recognizes this specific short-blind
case. The comparison test disables that exception only inside the test to
reconstruct the room-labelled view. The existing native reload and PHH tests
remain the authority for that exception.

The historical 34 flips reported in #1264 were round-trip outcomes. Their exact
case manifest was not provided here, so this slice does not certify all 34 or
authorize a cross-room migration. In particular, the pre-existing Merge Stud
0.04 imbalance must be investigated separately from classification. Continue
format-specific measurements with #1612 before expanding parser behavior.
