# Longitudinal Study 2.0 · FPDB-3

Design references for the local, post-session Qt panel. The design is in French. [Read the seven-page UX audit](audit-fr.pdf) · [Download the interactive HTML](prototype.html?raw=true) and open it locally · [Current isolated Qt rendering](before-qt.png).

## What the player can check

Switch from all stakes to NL10 and look at the change in October. Then inspect session 8 with the mouse or arrow keys. The two calendars and two scopes are precomputed examples. The prototype starts with an illustrative result. Real paired calculations and exports still require explicit consent under the existing contract.

| Synthetic cash series | September A | October B | B − A | 95% interval of B − A |
|---|---:|---:|---:|---:|
| All stakes, bb/100 | 3.20 | 6.40 | +3.20 | [−4.7317, 11.0917] |
| NL10 only, bb/100 | 3.20 | 3.00 | −0.20 | [−8.74, 7.725] |

These observations do not establish improvement, decline or a reason to move up. The full-period example compares 10,000 hands over 20 sessions with 12,000 over 24. October includes 4,000 NL25 hands. The intervals resample sessions within each window. Dependence across windows is not modeled.

## Reproduce the numerical examples

[Compact synthetic series](fixture.json) · [Expected view data](reference.json). Both are design fixtures. No player histories or real accounts. No new application schema.

1. For each of the 44 sessions, expand `net_bb` in order. Each item represents one synthetic HandRow for the same fictitious player, cash Hold'em, EUR. Use consecutive synthetic hand IDs starting at 1 across all sessions. The first timestamp is `start`, then add 10 seconds per item. Big blind amount in cents is `bb_minor`. Realized profit in cents is `net_bb[i] * bb_minor`. Rake is 1 cent per hand, reported separately.
2. Only indices present as string keys in `ev_bb_at_zero_based_index` have calculated EV. Multiply the stored example value by the blind amount, set the calculation flag for those indices only. For unpriced rows the placeholder equals realized profit and the calculation flag is false. These EV inputs are fictitious.
3. Compare September and October 2026 using inclusive start, exclusive next-day midnight end. In array order, the four reference cases are full months all stakes, full months NL10, first 15 days all stakes, first 15 days NL10. Filter before aggregation. NL10 has a 10-cent blind. Values come from the FPDB report, paired interval and session functions with a synthetic series reader. The `maxes` array is peak hand ordinal, cumulative bb at peak, trough hand ordinal and cumulative bb at trough. The `dd` display starts at zero and keeps the deepest negative excursion in each successive 50-hand block.
4. The Qt 6.12.1 Fusion offscreen baseline uses an isolated panel with a substitute theme, currency formatter and in-memory reader. The screen proposals were exercised in Chromium. Neither is native application acceptance. Re-test on the integrated build. Reuse the [current tests](https://github.com/jejellyroll-fr/fpdb-3/blob/e957d063276bcf102cf3be8995ca189d1d8d4d66/tests/qt/test_gui_longitudinal_study.py) and [documentation](https://github.com/jejellyroll-fr/fpdb-3/blob/e957d063276bcf102cf3be8995ca189d1d8d4d66/docs/research-longitudinal.md).

## Proposed screens

### Compare winrates and uncertainty

![Compare winrates and uncertainty](overview.png)

### Select periods for one player

![Select periods for one player](periods.png)

### Inspect a session

![Inspect a session](sessions.png)

### Trace peak to trough

![Trace peak to trough](drawdown.png)

### Check stakes and EV coverage

![Check stakes and EV coverage](stakes-ev.png)

