# Five-bet attribution evidence

For #1450, pre-action facts are tracked in #1448, labelled decisions in #1456 and
the first example in #1604. #616 tracks PT4 comparison. This change preserves
the existing opener exclusion for FoldTo4B. No new PT4 difference is asserted
without matched PT4 evidence.

The following synthetic fixtures were parsed with `DerivedStats` on baseline
`60620e774af69001db1375e8496460b92cc0f660` and with the correction. Each pair is
`street0_FoldTo4BChance / street0_FoldTo4BDone`. Positions identify actors.

| Fixture | Actor | Baseline | Corrected |
|---|---|---|---|
| 99000000145 deep opener 5-bet | CO | 0/0 | 0/0 |
| 99000000145 | BTN | 1/1 | 0/0 |
| 99000000145 | SB | 1/1 | 0/0 |
| 99000000145 | BB | 1/1 | 1/1 |
| 99000000147 all-in opener 5-bet | CO | 0/0 | 0/0 |
| 99000000147 | BTN | 1/1 | 0/0 |
| 99000000147 | SB | 1/1 | 0/0 |
| 99000000147 | BB | 1/1 | 1/1 |
| 99000000146 side pot | CO | 0/0 | 0/0 |
| 99000000146 | BTN | 1/1 | 1/1 |
| 99000000146 | SB | 0/0 | 0/0 |
| 99000000146 | BB | 0/0 | 0/0 |
| 99000000148 other-player 5-bet | CO | 0/0 | 0/0 |
| 99000000148 | BTN | 1/0 | 1/0 |
| 99000000148 | SB | 0/0 | 0/0 |
| 99000000148 | BB | 1/1 | 1/1 |

BB folds facing the cold 4-bet before the opener's 5-bet in the first two
fixtures. The side-pot control retains a legal cold 4-bet and a genuine BTN
fold to it after SB is all-in. The other-player control preserves BTN's
opportunity to raise over the 4-bet. Tests also check SQLite hand rows, HUD
and position caches, cache reconstruction and the HUD reader.

Run `python -m pytest -q tests/test_issue_1450_five_bet_level.py` for the
corrected controls. The baseline values above were obtained by loading
`calc34BetStreet0` from the baseline source with `git show` and applying it
to the same parser and fixture inputs. No private histories were used.
