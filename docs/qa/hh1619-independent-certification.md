# Independent synthetic certification

## Scope and revision

The runner records the checkout revision in its JSON output. Run it in a separate clean disposable worktree containing the integrated Wave 1 controls. The original source is restored after each mutation. No PT4 data or private histories are used.

The runner checks each unmodified baseline before applying a mutation. A kill
requires the expected business assertion in the same collected test, a
complete structured report and a verified restoration. M07 covers prior
Stud all-in eligibility. M18 distinguishes a bet from a real raise in Draw
PAT transitions. Run the command below on a clean, detached linked worktree
at the same revision as the source. No private histories or PT4 data are used.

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
| M07 | A prior all-in player has no later Stud decision. The mutant emits a seventh-street call. |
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
| M18 | A bet alone does not expose a PAT to a raise. The mutant counts a bet as raise pressure. |
| M19 | Cash uses cash timing. Mutant selects tournament-field timing. |
| M20 | Draw variants remain separate. Mutant permits pooling. |
| M21 | Timeout evidence must match actor and round. Mutant assigns automatic origin across identities. |
| M22 | Two source names cannot share an alias. Mutant accepts the mapping. |

Stud eligibility changes the global `situations` extractor version from 1 to 2.
Existing databases retain their old derived rows until the situations are
rebuilt from stored actions. Run a whole-database situations rebuild with
`AnalyticsRebuilder` to mark the subsystem current. A hand-scoped rebuild
updates those hands only and leaves the subsystem stale. This rebuild covers
all variants because the extractor version is shared.

## Disposable SQL comparison

The opt-in `test_hh1619_live_persistence.py` uses a six-hand synthetic rotation, with six duplicate reimports, independent reconnect, action-by-action source comparison and a rebuilt HudCache comparison. The existing SQLite rotation test also passed. PostgreSQL 16.16 and MariaDB 13.1.2 each passed the new test on isolated loopback servers. Both servers were stopped after testing. The initial PostgreSQL run exposed a case-sensitive cursor-metadata assumption in the test helper, which the final test handles.

The local `mysqld` binary identified itself as MariaDB 13.1.2. The test requires an explicitly marked, campaign-created database and refuses shared or non-loopback databases. The database-integration CI job also runs this test against Oracle MySQL 8.4 and PostgreSQL. Check the job result for the revision being certified. This comparison does not certify native room rules, a complete Draw Research ledger, or every backend path.

## Draw SQL differential export

Provision fresh marked databases as shown in the database-integration job.
The optional exporter compares synthetic source rows, decision ledgers,
transitions, aggregates and filters. It records exact server versions and
per-decision fingerprints, and writes detailed differences.

```text
python -m tools.hh1619_sql_export --output NEW_DIRECTORY --backends sqlite,postgresql,mysql
```

The MySQL driver may connect to MariaDB in a local test. The export identifies
the server from its reported version. A separate fresh marked database is
required for each exercise. In the 2026-12-25 synthetic comparison, SQLite
3.53.1, PostgreSQL 16.16, MariaDB 13.1.2 and Oracle MySQL 8.4.13 produced
identical canonical exports. The two MySQL-protocol servers were provisioned
separately. The hosted MySQL job requires Oracle MySQL 8.4. The current loader
has no batch mode, so batch fallback is outside this check.

## Native evidence boundary

The requested named native hand could not be independently located and verified
in the authorized corpus. The transition regression uses a synthetic hand and
does not establish native evidence. Actor-ambiguous hands remain excluded from
actor-dependent certification. The private evidence register records the
qualification and collection gaps without publishing hand identifiers.
