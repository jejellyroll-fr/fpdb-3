# Winamax tournament identity and blind accounting

## Root cause and reproduction

The table marker required adjacency to the tournament number. The small-blind expression could backtrack and match an out-of-position post twice. Three native controls and synthetic reorderings reproduce the player-level discrepancy.

## Changes and regression coverage

Accept horizontal whitespace before the table marker and reject malformed headers with a parser diagnostic. Match complete blind lines and account only the chips actually posted for short combined and dead blinds. Tests assert individual contributions and pot state.

The header corpus contains 57 blocks in the regression histories and 9 in the Expresso fixture. All 66 originals and 198 generated whitespace variants pass. Generated variants and blind reorderings are synthetic.

## Validation and limitations

362 focused tests passed on macOS, with 315 tests passing in the selected Wave 1 integration suite. SQLite tests check header identity, deduplication, HUD lookup and per-player stored blind contributions in the reconstructed replay. Platform validation remains subject to CI.

## Compatibility and credits

The Wave 1 five-card compatibility tests pass in temporary integration. Shared `Hand.addBlind` changes are limited to short actual posts and have intersite regression coverage. [UgoM](https://github.com/UgoM) proposed related Winamax changes in [PokeitCo/fpdb-chaz#17](https://github.com/PokeitCo/fpdb-chaz/pull/17). The reordered fixtures and per-player diagnosis are specific to fpdb-3. No PT4 data or code is changed.

Related issues [#1590](https://github.com/jejellyroll-fr/fpdb-3/issues/1590) and [#1591](https://github.com/jejellyroll-fr/fpdb-3/issues/1591).
