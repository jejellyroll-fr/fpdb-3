# Review collections: candidates for a post-session look

A collection lists the hands a stated rule picked out, so you can look at them
after a session. It is a list of **candidates**, not a verdict: a big pot, a big
loss or a gap from the all-in EV says "worth a look", never "a mistake", and an
all-in EV is not a decision EV. Nothing reads an opponent's hidden cards, calls a
solver, or runs while a hand is being played; it only reads hands already stored.

## Rules (version 1)

| Rule | Picks a hand when | Needs | Default |
| --- | --- | --- | --- |
| `big_pot_bb` | the final pot is at least N big blinds | pot, big blind | 100 |
| `big_loss_bb` | the hero lost at least N big blinds | profit, big blind | 50 |
| `ev_gap_bb` | result and all-in EV differ by at least N big blinds, either way | profit, a **priced** all-in EV, big blind | 20 |

Thresholds are whole numbers of big blinds and **inclusive**. Amounts are
normalized by the hand's own big blind, so cash and tournament hands and
different currencies are comparable; the figures are not converted between
currencies.

Not implemented yet: low SPR, river overbet, facing a 4-bet, rare recorded
situations with a denominator, and tournament ICM / bubble-factor rules.

## Missing data is not a zero

A hand without a usable big blind (missing or zero), without a profit, or whose
all-in EV was never priced is **excluded** from that rule, not matched and not
counted as nought. The result's coverage says how many hands were in scope, how
many each rule could evaluate, and how many it excluded and why.

## Determinism and what a rebuild does

The same data, rule versions, thresholds and scope give the same hand ids in
ascending order. A hand picked by several rules appears once with every reason
(rule, version, observed value, threshold, unit). Building a collection writes
nothing: a rebuild never changes a note, a tag or a review status.

A **live** collection is rebuilt on demand and changes as hands are imported. A
**frozen snapshot** (`freeze` / `thaw`) keeps the rules, scope, hands and
reasons as they were, plus the hands you dismissed. A cancelled build is marked
incomplete so the previous valid collection stays the one shown.

## Promoting candidates

Only the hands you name are bookmarked (`promote`), with source `rule` so they
stay distinguishable from manual favorites. A hand outside the collection is
refused, and an existing bookmark is left exactly as it is.

## Not wired to the interface yet

This is the service layer. There is no screen yet to configure rules, run them in
a background worker, page the results in the Hand Viewer or the Study Explorer, or
promote and dismiss candidates; the filters for manual selections live in the
analytics registry (#979).
