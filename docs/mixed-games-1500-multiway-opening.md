# Draw opening choices in multiway hands

Research now reports opening bets over eligible bet/check choices against two
or more active opponents. Each player decision contributes once. Exact draw
counts determine the category, including separate categories for ties with
some opponents and mixed comparisons. A missing count or unproven betting
right remains unknown. Decisions facing a wager are excluded.

The Research decision summary shows the counts by category. The JSON matrix
also includes the decision references, exact counts, exclusions and minimum
sample state in `multiway_opening_decisions`, `multiway_opening_exclusions`
and `multiway_opening_rates`. Pairwise cells retain their existing meaning.
Results remain separated by variant, rule version, draw round and position.

This work uses the action rights from #1495, scalar evidence from #1499 and
source reconciliation from #1563. The branch includes those changes for
review. Retarget to development after their PRs merge. Native room policies
with unverified caps or reopening rules still leave dependent rights unknown.

Focused validation covers the multiway classifier and Research matrix with
synthetic decisions, plus the existing Draw response and persistence suites.
Native private cases and full historical room policy coverage remain open.
