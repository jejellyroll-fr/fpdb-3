# Matched preflop frequencies

`research_matched_frequency` provides a post-session comparison for the PLO4
cash six-player opportunities exported by #1280. `observed_from_export` checks
the document hash and decision identity. Its caller supplies independently
verified legal actions and rake through `rules_for`. The callback receives only
the action prefix and pre-action facts. Unsupported rules must be refused.

`compare_matched_frequency` accepts normalized reference rows from a future
provider adapter. The manifest, action identity, prefix, variant, stack, rake,
position and legal actions must match. Only complete exact strategies from the
requested generation contribute to the comparison. Duplicate or foreign rows
are rejected. Missing and incompatible rows remain visible with a reason.

Each decision has weight one. The overall observed rate uses all eligible
decisions. The matched observed rate and expected rate use the same subset.
Expected count is the sum of the target action probabilities. With two raises
and reference probabilities 0.2 and 0.8, the matched delta is 50 percentage
points. With no matches, the delta is unavailable. `field_frequency` pools
observed non-Hero decisions on the supplied public scope without inferring
opponent cards. Its population can differ from the matched Hero subset.

The provider return-file adapter, bounded database selection and Study Explorer
navigation remain to be integrated with PreflopAdvisor #139. No live HUD or
stored results are changed by this API.
