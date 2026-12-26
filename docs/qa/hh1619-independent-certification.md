# Independent synthetic certification

## Scope and revision

The runner records the checkout revision in its JSON output. Run it in a separate clean disposable worktree containing the integrated Wave 1 controls. The original source is restored after each mutation. No PT4 data or private histories are used.

The selected unmodified baseline passed 155 tests across Stud, Razz, settlement, mixed intake, Draw and Fixed Limit. Four additional independent boundary tests passed. Each of the 20 implemented mutations failed its unmodified-passing test. Two requested mutations have no matching implemented classifier and remain N/A. This is a bounded sample, with no claim of exhaustive coverage.

The runner contains the exact source changes and test selectors. Install the
`test-no-gui` extra for the certification tooling. Git inspection uses Dulwich
without executing Git commands or repository-configured filters. The runner
compares tracked files with their stored Git blobs, rejects untracked and ignored
files, and requires a registered detached worktree at the source revision.
On Windows only, a text blob with LF endings may match its exact uniform
CRLF checkout representation, including legacy encodings. Binary and mixed-ending blobs, root attributes
that prohibit conversion, and paths under nested attribute files receive no
conversion allowance. Mutation anchors follow the checkout's line endings.
Hashes, reported replacements, and restoration preserve the actual bytes.

Each pytest invocation runs in a fresh spawned Python process with a minimal
environment and temporary HOME. On POSIX the parent terminates the worker's
process group after success, timeout or interruption. Windows terminates the
worker only. This is process isolation for trusted repository tests, not an
operating-system sandbox for hostile code.

```text
python tools/certify_hh1619_mutations.py --worktree /path/to/disposable-worktree --output /tmp/hh1619-results.json
```

| Mutation | Expected control and observed failure |
| --- | --- |
| M01 | Forced bring-in excluded from voluntary choices. Mutant reports the poster as a completion. |
| M02 | Short increase remains distinct from completion. Mutant reports completion. |
| M03 | Observed completion cannot prove legality. Mutant changes unknown to true. |
| M04 | Folded doors remain dead evidence. Mutant counts a folded ace as live. |
| M05 | Earlier Razz decisions use only the visible prefix. Mutant includes the next street. |
| M06 | Sixth-street-only call excluded from final-street metric. Mutant emits a row. |
| M07 | Not yet registered in this revision. |
| M08 | A scoop can have separate high and low payments. Mutant marks it partial. |
| M09 | Quarter entitlement uses the fraction of the pot. Mutant marks halves as quarters. |
| M10 | Subtract each refund once. Mutant produces an incorrect residual. |
| M11 | Equal total with swapped seats is rejected. Mutant reports balanced. |
| M12 | A missing discard amount remains unknown. Mutant produces zero/PAT. |
| M13 | An observed PAT without origin evidence stays unknown. Mutant marks it voluntary. |
| M14 | A checked-through round has no check-raise opportunity. Mutant accepts an inconsistent facing label. |
| M15 | A direct raise lacks the initial check. Mutant accepts it as a check-raise. |
| M16 | D3 and D4 compare exactly. Mutant reports equality. |
| M17 | A decision counts once across opponents. Mutant counts three mixed comparisons. |
| M18 | Not yet registered in this revision. |
| M19 | Cash uses cash timing. Mutant selects tournament-field timing. |
| M20 | Draw variants remain separate. Mutant permits pooling. |
| M21 | Timeout evidence must match actor and round. Mutant assigns automatic origin across identities. |
| M22 | Two source names cannot share an alias. Mutant accepts the mapping. |

## Disposable SQL comparison

The opt-in `test_hh1619_live_persistence.py` uses a six-hand synthetic rotation, with six duplicate reimports, independent reconnect, action-by-action source comparison and a rebuilt HudCache comparison. The existing SQLite rotation test also passed. PostgreSQL 16.16 and MariaDB 13.1.2 each passed the new test on isolated loopback servers. Both servers were stopped after testing. The initial PostgreSQL run exposed a case-sensitive cursor-metadata assumption in the test helper, which the final test handles.

The local `mysqld` binary identified itself as MariaDB 13.1.2. The test requires an explicitly marked, campaign-created database and refuses shared or non-loopback databases. The database-integration CI job also runs this test against Oracle MySQL 8.4 and PostgreSQL. Check the job result for the revision being certified. This comparison does not certify native room rules, a complete Draw Research ledger, or every backend path.
