# Wave 10 execution report

## Verdict

The cumulative branch contains tested Mixed Games changes. Production room
rules and several native and visual claims remain unverified. The campaign is
not production certified. See the [execution manifest](wave10-execution-manifest.json)
for the exact revisions and [merge report](wave10-merge-report.md) for merge status.

## Evidence

- [Agent results](wave10-agent-status.md) describe the ten missions and limits.
- [Rule evidence](wave10-rule-evidence.md) and [room capabilities](wave10-room-capabilities.csv)
  distinguish official claims from unknown rules and disabled candidates.
- [Native corpus](wave10-native-corpus.csv) inventories tracked Draw and Stud
  candidates. It records only two independently verified native hands.
- [Decision ledger](wave10-decision-ledger.csv) and [statistical diff](wave10-statistical-diff.csv)
  reconcile 20 post-draw decisions and 42 metric/round comparisons.
- [Statistical certification](wave10-statistical-certification.md) and
  [mutation report](wave10-mutation-report.md) document L2 synthetic and scoped
  L3 native results, with 25 targeted mutations killed.
- [Database parity](wave10-database-parity.md), [performance](wave10-performance-report.md),
  [visual QA](wave10-visual-qa.md) and [non-regression](wave10-nonregression.md)
  describe the tested environments and gaps.
- [PT4 isolation](wave10-pt4-isolation.md) records the non-interference controls.

## Corpus limits

The prior Wave 4 issue comment reports 214 rows, including 118 Wave 1 paths.
The exact historical path list was not available in the checked-in documents.
The current reproducible inventory selects tracked Draw, Stud, Mixed and Badugi
paths and records file hashes. It is not a reconstruction of those exact 214
rows. Blank decision and opportunity counts mean unverified. Counts of files
do not establish counts of hands or decisions.

## Remaining work

Complete applicable CI and reviews, merge only eligible PRs and verify the
merged revisions. Obtain applicable native rule and cause evidence before
activating room profiles or voluntary PAT rates. Verify MySQL, live HUD,
replay draw animation and production-scale performance separately.
