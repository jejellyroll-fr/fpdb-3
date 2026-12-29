# Triple-draw PAT scope control

`tests/test_draw_pat_round_scope_1637.py` imports a synthetic three-draw hand
and checks nine reconstructed exchanges against the source action numbers.
Each round is evaluated independently with manual and automatic evidence.
Changing only the cause changes voluntary counts while preserving observed
counts and the Research report. Evidence from a different hand, player or
round cannot establish a voluntary PAT.

The check repeats after duplicate import, situations rebuild and reconnect.
The cause evidence is supplied in memory and is synthetic. This test makes no
claim about native room cause detection or persisted cause evidence. The
existing [consumer parity checks](draw-pat-consumer-parity-1637.md) cover the
other SQL engines for their single-draw fixture. The new triple-draw check
currently runs on SQLite only.
