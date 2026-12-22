# Mixed Games #1497: final-street call win frequency v1

## Implemented slice

The analytics catalog now includes `stud7_final_street_call_win_frequency_v1` for seven-card Stud High, Stud Eight-or-Better, and Razz. Results group by site, actual game category, and player so same-name players and variants remain attributable. It qualifies a player-hand when `HandsActions` contains a call on stored street index 4 (the seventh-street betting round) and the joined `HandsPlayers` row records `sawShowdown`. The numerator is the subset with `wonAtSD = true`, which is set for a showdown collectee; a positive shared-pot collectee therefore counts as a win. Both sides use distinct hand IDs in the player population, so two calls in the same hand do not duplicate that hand.

This is explicitly a showdown-conditioned win frequency, not the probability of winning after every final-street call. Calls without showdown outcome are excluded from the known denominator. Zero qualifying hands are N/A. A missing action/outcome row cannot be treated as a loss. The name carries rule version v1; metadata tags include `rule:v1`.

The definition is not enabled for Five Card Stud because its final betting-street index has not been independently established in this change. Early all-ins are included only when a final-street call event is actually recorded and the player reaches showdown. Other all-in outcomes are outside this metric's denominator.

## Monetary efficiency

No monetary call-efficiency metric is published. `HandsPlayers.winnings` and `committed` are hand-level totals; the current evidence does not attribute return to an individual call across side pots, returned bets, or shared pots. Do not infer this from `wmsd / call_4`.

## Source and test

`HandsActions` is joined to `HandsPlayers` on `(handId, playerId)`. The analytics engine's `hand_frequency` uses `COUNT(DISTINCT handId)` for both opportunities and winning hands. The native PokerStars seven-card Stud fixture is imported into an isolated SQLite test database; an independent SQL count over the source tables is compared with the public definition in `tests/test_final_street_call_analytics.py`.

Validation executed: `uv run --locked --with pytest --with cachetools python -m pytest -q tests/test_analytics_definitions.py tests/test_final_street_call_analytics.py tests/test_final_street_call_outcomes_wave3.py tests/test_hud_analytics_stats.py` — 142 passed. Tests include sixth-street-only calls, distinct-hand deduplication for duplicated final-call rows, positive-share split control, no-showdown unknown coverage, empty populations, and a synthetic category-gate control. A native PokerStars Hold'em fixture is also imported through the parser; its actual Hold'em hands produce no Stud metric rows. The test passes a metric binding through the HUD provider and confirms the provider reports it unsupported because the definition is grouped by site, game, and player (one HUD cell cannot render that grouped result); the report API resolves the definition. The generic HUD analytics suite separately exercises config binding, prepared-hand integration, and report/HUD equality for a supported one-cell definition. This does not demonstrate a live rendered cell for this grouped definition, certify PostgreSQL/MySQL, establish full-corpus totals, or repair historical data. No production historical counters or the legacy `river_call_efficiency` key were changed.
