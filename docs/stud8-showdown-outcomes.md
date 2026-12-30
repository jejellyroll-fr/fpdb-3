# Stud8 showdown outcomes

The read-only functions in `stud8_showdown_outcomes` classify explicitly
evidenced Stud Eight-or-Better awards. `stud8_hand_showdown` checks the
parsed hand's native pot layers, eligibility, charges and collected amounts.
`stud8_showdown` accepts a separately established ledger. Both require
component evidence for each contested pot/board slice. Aggregate payouts or
retrospectively evaluated cards alone cannot establish the recorded sides.

The report retains the supplied pot slices, their evidence sources and the
classification status. Unknown components remain unknown. Uncontested pots,
refunds and zero-value slices do not create showdown opportunities. A failed
ledger reconciliation produces no statistics.

`summarize_stud8` takes one selected player's seat per distinct room/hand
identity. A hand is eligible only when all of that seat's contested slices
are resolved. A scoop wins every such slice outright. High-only and low-only
describe hands whose awards consist exclusively of that component. A no-low
scoop is counted once as a scoop and separately in `stud8_scoop_no_low`.
`stud8_quartered` overlaps the other counts when at least one slice has an
exact one-quarter entitlement before odd-chip rounding.

The report does not write winnings, EV, W$SD or HUD data. Source-specific
capture of component evidence and display integration remain separate work.
