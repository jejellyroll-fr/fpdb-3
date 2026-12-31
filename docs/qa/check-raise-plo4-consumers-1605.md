# Check-Raise V2 PLO4 consumer controls

The synthetic PokerStars histories exercise flop, turn and river. Each street
covers a fold, a call with a live responder, a legal raise, a caller who is
all-in, and an intervening raise. The expected chance/done pairs are
respectively 0/0, 1/0, 1/1, 0/0 and 0/0.

The test explicitly supplies the standard pot-limit policy for these invented
histories. It checks the imported HandsPlayers row, the incremental HudCache,
HUD values and Research observations before and after a cache rebuild.
Research reports the observed raise separately from the V2 legal pair.

The normal importer does not automatically authorize a PLO4 policy. Direct
responses remain unknown without verified rules. The intervening-raise
sequence is excluded without needing to infer a raise right. Existing
`test_plo_check_raise_policy_1605.py` covers the default, sizing bounds,
short stacks and contradictory action controls.

Run the controls with

```bash
python -m pytest -o addopts= tests/test_plo_check_raise_consumers_1605.py \
  tests/test_plo_check_raise_policy_1605.py tests/test_wave4_check_raise_consumers.py \
  tests/test_wave4_check_raise_null_incremental.py
```

These synthetic controls do not establish room-specific forced-post, pot
or side-pot rules for automatic production authorization.
