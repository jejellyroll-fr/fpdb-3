# Mixed Games #1499: scalar draw decision definitions

## Rule `draw_exchange_count_v1`

The definitions `pat_n`, `d1_n`, `d2_n`, `d3p_n`, `d3_n`, `d4_n`,
`d5_n`, `avg_draw_n` and `unknown_draw_n` use explicit `stands pat` and
`discards` action rows from draw games, numbered by the existing
`draw_number` dimension. The suffix `n` is the draw round; the D prefix names
the number of cards exchanged.

For `pat_n`, `d1_n`, `d2_n`, `d3p_n`, `d3_n`, `d4_n`, and `d5_n`, the
denominator is an explicit draw decision in round n with a known exchange
count. The numerator is respectively 0, 1, 2, 3 or more, exactly 3, exactly 4,
or exactly 5 exchanged cards. `d3p_n` includes every known legal count from 3
through 5. The buckets PAT, D1, D2 and D3+ are disjoint and exhaustive for
known counts from 0 through 5.

`avg_draw_n` is the arithmetic mean of known exchanged-card counts in the
round. PAT contributes zero. `unknown_draw_n` counts explicit decisions whose
exchange count is absent or invalid; it is not included in the frequency or
mean denominator. No decision row means no result (N/A), while a returned
frequency with no numerator events is zero percent. The grouped
`draw_decision_distribution` definition remains unchanged and is the source
for replay drill-down and grouped research views.

Compatible games are those stored with `G.base = 'draw'` and an explicit
draw action stream. Rounds without action rows return no result; this means
single-draw games do not produce second/third-round observations. The query
does not yet encode per-variant maximum exchange or exact round capability in
the catalog, and no new custom-pack or live HUD integration test is claimed.

Example: for known PAT, D1, D2 and D4 plus one unknown decision in a game
allowing four-card exchanges, PAT/D1/D2/D3+ are each 1/4, mean is 1.75, and
unknown coverage is one. Counterexample: an absent second-draw row is not PAT
and does not enter a second-round denominator.

Only an explicit `stands pat` row supplies PAT. A `discards` row with a zero,
negative, absent or invalid count is unknown; zero is never promoted to PAT
from a count field. The values are read from imported `HandsActions` rows and the existing draw
ordinal. No historical columns or migrations are added. Existing data with a
missing `numDiscarded` remains unknown; these definitions do not infer PAT
from an absent or zero default outside the explicit stand-pat action.
