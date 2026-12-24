# Wave 9 — Fixed Limit rights

## Scope and evidence

Audited `fixed_limit_profiles.py`, `fixed_limit_eligibility.py`, `draw_response_advantage.py` and the legal fields of `player_situations.py` at `b783b92872579ad769fe49a14d25528068900dbe`. All examples below are synthetic rule profiles, not PokerStars rules. The production PokerStars.COM 27_3draw profile retains unknown cap, heads-up exception and all-in fraction. A-5 has no inherited 2-7 profile.

## Reproduction and correction

At the baseline, a third player who is all-in remains in the pot but is absent from `responders`. The cap check used `len(responders) == 1` as proof of heads-up and incorrectly granted a synthetic uncapped exception. The new test failed on the baseline. The check now requires exactly two non-folded players for a proven heads-up exception. With one responder and an additional all-in player, an otherwise applicable exception is UNKNOWN because the profile does not specify how to treat that case. An explicit no-exception policy still enforces the cap. A player folding out of a three-player hand can produce an actual two-player hand, but only a profile explicitly granting the exception permits it. The production profile does not grant one.

## Decision-level cases

| Case | Expected under specified inputs | Evidence |
| --- | --- | --- |
| Same pre-action prefix, then fold, call or raise | Identical legal rights before the choice | `test_legal_rights_are_measured_before_the_observed_response` |
| One responder and a third all-in player, cap reached | UNKNOWN if exception scope is unspecified | `test_one_responder_with_all_in_player_is_not_automatically_heads_up` |
| Third player folds | Explicit synthetic heads-up exception can apply | Same test and `test_heads_up_exception_is_applied_when_multiway_action_becomes_heads_up` |
| Unknown cap before first bet | Initial bet remains available when size and responder are known | `test_unknown_cap_and_reopening_do_not_become_a_positive_raise_right` |
| Short all-in with unknown threshold | Call remains known, raise remains UNKNOWN | `test_short_all_in_with_unknown_threshold_keeps_raise_rights_unknown` |
| Two short all-ins with explicit synthetic rules | A faces one full bet since acting, C faces only 0.6 since calling | `test_short_all_ins_use_each_players_last_faced_price_under_explicit_test_rules` |

Existing tests also cover full raises, cap, partial all-in thresholds, stack constraints, side pots and forced posts. An observed fold, call or raise cannot determine the pre-action legal population. Fold vs Pat retains observed responses under its separate contract. Raise Pat vs Draw and Check-Raise Draw Disadvantage require demonstrated raise rights. A synthetic threshold or cap does not certify room rules, and the profile has no explicit policy for accumulating short all-ins or the timing of a heads-up exception. Those questions remain in #1548 and #1549.

## Validation and limits

The new test reproduced one failure before correction. `tests/test_wave9_fixed_limit_rights.py` passes 7 cases after correction. The targeted Fixed Limit, profile, response and player-situation suites also pass. Ruff and diff checks pass. No production profile or historical records were changed. No PT4 data, configuration, workflows or worktrees were accessed.
