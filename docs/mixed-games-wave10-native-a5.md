# Wave 10 native A-5 decision evidence

The two repository histories below are historical observations. They do not
establish current room rules or voluntary PAT intent. No production rule profile
is activated by this work. The test oracle is in
`tests/test_wave10_native_a5.py`. Expected facts are transcribed from the source
actions and checked independently of the classifiers.

| Source | SHA-256 | Scope |
| --- | --- | --- |
| KingsClub 37581342, 2020-10-26 | `4d273633337489bb4d243793509499bbcd0ca2918fb679eb33a8bbf2967fd77d` | One FL cash hand, six dealt players, eight draw events, twelve post-draw betting decisions |
| Merge 33997611-33, 2011-05-03 | `fbb2d1b34c9a67d544544785d001d7fc9133dc48d79bd1b8e4adc2c02ead92be` | One FL cash hand, four dealt players, six draw events, eight post-draw betting decisions |

The files are the existing KingsClub and Merge A-5 Triple Draw regression
fixtures. SHA-256 is computed after converting CRLF to LF, so checkout
line endings do not change the pinned identity. The Merge source ID contains
a hyphen. The current parser stores its normalized numeric identifier
`3399761133`. Database primary keys are
checked independently of site IDs.

## Decision ledger

| Source and round | Raw evidence | Expected interpretation |
| --- | --- | --- |
| KingsClub 1 | Hero D1, Player2 D2, Player3 PAT; Player3 bets and Hero calls | Hero has one decision and two pairs, one fewer and one more |
| KingsClub 2 | Hero D1, Player2 D1, Player3 PAT; Player3 bets and Hero raises | One tie and one more for Hero, with no inference of legal raise rights |
| KingsClub 3 | Hero PAT, Player3 D1; Player3 checks, Hero bets, Player3 folds | Observed Fold vs Pat 1/1 for Player3 |
| Merge 1 | Hero D2, Player3 D1, check/check | One more for Hero |
| Merge 2 | Hero D1, Player3 D1, check/bet/call | Equal counts |
| Merge 3 | Hero D1, Player3 DRAW text=0, check/bet/call | Explicit XML zero is distinguishable in the source from a missing event, but the persisted discard row does not establish an explicit stand-pat choice. Retain unknown |

The seven metrics are checked per round without an invented room profile.
All four opening metrics and both legal raise metrics have zero known
opportunities on these unprofiled histories. Unknown and unsupported counts
are checked separately in the test. The sole observed Fold vs Pat event is the
KingsClub final-round fold. A recorded raise does not establish its legality.

The integration tests import each source into a disposable SQLite database,
check stored actions and site/database identities, reconstruct through the
hand factory, reconcile Research ledger counts and pairwise matrices, reimport,
and rebuild the HUD cache. Tests also cover missing events, wrong rounds,
opponents, duplicate evidence, invalid counts and Single Draw. Existing
2-7 and non-Draw regression tests remain separate controls. The separate replay test reconstructs each hand from SQLite, computes its
stats and builds the corpus replay timeline. It also checks null, zero and
positive bounty values. A pre-existing SQL NULL conversion in Hand.select
was corrected for reconstructed hands. The replay builder reports
`draw_action_not_modelled` and `variant_not_positional:a5_3draw` for these
fixtures, so draw animation and positional replay remain unverified.
PostgreSQL and MariaDB parity is tested separately on the broader corpus.
Interactive navigation requires separate visual verification.

The replay test compares the ordered post-draw betting actions with the raw
source sequences. KingsClub produces 42 frames with 8 draw-action diagnostics
and 42 positional diagnostics. Merge produces 26 frames with 6 draw-action
diagnostics and 26 positional diagnostics. The draw events themselves are not
represented as replay decisions. Negative controls also inject a prior-round
observation and a source action beyond the decision boundary.

## Reproduction

Run `uv run --frozen --extra test pytest -q tests/test_wave10_native_a5.py tests/test_wave10_replay_bounty.py`.
The historical examples provide native decision evidence, not proof of
current room caps, reopen policies, or production certification.

## Decision-level comparison

[The long-form diff](wave10-a5-decision-diff.csv) contains 140 rows,
one for each of the 20 source decisions and seven metrics. Expected states
and contributions come from the independently annotated
[wide ledger](wave10-decision-ledger.csv). Actual reasons are reported
separately. The `analysis_key` is the local key 1 in an in-memory analysis of
each fixture. The disposable database integration test independently checks
the assigned key against the normalized site ID, including reimport and cache
rebuild. The diff also compares source-annotated seats, chips added, raise-to
amounts in cents, and draw counts. Source hashes are checked after CRLF-to-LF
normalization before parsing. Normalized IDs are compared with independently
recorded values.

The focused tests were run on base revision
`3d1df3615e23f3b902860e416a22f18184efdb78` with the changes in this review
applied. The command above returned `30 passed in 2.76s` in the local Python
3.11 environment. CI verifies the resulting revision separately.

Regenerate from the repository root with

`uv run --frozen --extra test python -m tools.wave10_statistical_diff --output /tmp/wave10-rates.csv --decision-diff-output /tmp/wave10-a5-decision-diff.csv`

The tool stops at the first differing decision or metric. Compare the output
with the published CSV. Room-specific legality remains unknown.

## SQLite decision oracle after reload

`tests/test_native_a5_sql_oracle_1557.py` checks the 140 decision/metric
comparisons for the two pinned A-5 hands after fresh import, independent
duplicate import and HUD cache rebuild. It compares each reconstructed result
with the published, independently annotated CSV while excluding the local
database key. It checks 84 KingsClub and 56 Merge rows, and a one-unit stored
wager mutation must fail the source comparison. This test covers the decision
ledger after reload. Research matrices and replay timelines have separate
integration tests and are not compared to the CSV here. This test uses
disposable SQLite only. Server parity remains covered by the separate opt-in
backend suite.

## Replay decision parity after SQLite import

`tests/qt/test_native_a5_decision_parity_1557.py` opens the two native hands
in the Qt Replayer after import. It checks all 20 betting decisions against
the source ledger, including the actor, street, facing player, action and
displayed wager. A raise is displayed as the raise-to amount. The pre-action
frame must exclude the action itself and expose no response. Its price and
facing player are compared with the canonical decision context. Draw events
visible in the replay and canonical draw counts are checked against the
source annotations. An unknown Merge draw count remains unknown.

This covers the two pinned SQLite hands and the Qt timeline. It does not
establish current room betting rules or parity on server databases.
