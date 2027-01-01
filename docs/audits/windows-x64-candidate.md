# Windows x64 candidate evidence

## Latest acceptance run for the December 30 candidate

[Run 52856635405](https://github.com/jejellyroll-fr/fpdb-3/actions/runs/52856635405)
passed on Windows build 10.0.26100.0 for the pinned source and archive in
`windows-x64-candidate-20261230.json`. The [sanitized evidence](windows-x64-evidence-52856635405.json)
records recovery, duplicate import, report cache, replay actions, restart,
double restore, tournament restoration and the single-board HUD probe. The
single-board paint was offscreen. The endurance run covered 24 tables and
100,000 prefilled hands with 1,670 submissions and no reported errors.

Interactive launches and physical display scaling at 100%, 125% and 150%
remain unverified. Neither executable provided a file version resource.

For #1751, use one PyInstaller onedir archive for every Windows test. The
candidate record identifies the source checkout, workflow run, archive and
dependency lock. It does not certify the executable or establish archive
provenance by itself. Verify the run's head SHA and artifact name in GitHub
Actions before using the archive.

Download `fpdb-pyinstaller-windows-x64` from the chosen run. Check out the
run's full head SHA in a separate clean checkout. Obtain the executable version from
the extracted executable's Windows file properties. Record the original
archive without repacking it. If the executable has no version resource,
record `unavailable` and note the missing resource in the audit.

```powershell
python tools/windows_candidate_evidence.py --checkout C:\candidate-source --archive candidate.tar.gz --source-sha FULL_SHA --run-url RUN_URL --executable-version VERSION --output candidate.json
```

Run the tool from the checkout containing this script. Replace the example
values with the candidate's checkout path and recorded metadata.

The script records the Windows build when run on Windows. A null build means
the record was captured elsewhere. The output must be a new file.

To test a new candidate, commit its manifest as
`docs/audits/windows-x64-candidate-YYYYMMDD.json` (an optional lowercase
suffix is supported). The Windows candidate smoke workflow can be dispatched
with that repository path. The default is the December 30 candidate.
The workflow checks the artifact metadata, source dependency lock, archive
and executable hashes before testing. The script also accepts
`-CandidateManifest` for a local Windows run. A successful headless run leaves
physical display scaling and interactive GUI checks unverified. The workflow also probes the single-board
HUD read and offscreen paint path using a checksum-pinned fixture. This does
not establish physical visibility on a Windows desktop.

## Financial candidate · 2026-12-30

The [pinned candidate](windows-x64-candidate-20261230.json) uses source
`9caa63adeec81e09c1f9732d485df4dfa80678a0` from
[run 52554766611](https://github.com/jejellyroll-fr/fpdb-3/actions/runs/52554766611),
which contains the financial fixes for #1747, #1748 and #1749. The Windows
build and Windows tests passed. The run has an unrelated database integration
failure, so overall CI is not green. The archive and both executable hashes
were independently computed from the downloaded artifact. The acceptance
results for those bytes are recorded above. Earlier native results apply only
to the December 29 candidate.

Use a disposable Windows profile and database with no live poker client.
Follow the [SQLite recovery guide](../sqlite-backup-and-recovery.md) and
[endurance guide](../sqlite-endurance.md). Keep a verified source backup,
interrupt only a sacrificial copy, restore twice and compare integrity,
counts, annotations, tournaments and caches. Record recovery time.

Using the same extracted archive, check clean and restored profile launches,
import and duplicate import, reports, hand review, replay and restart.
Compare pots, rake, winners, boards and actions against the #1447 controls.
Check #1380 at 100%, 125% and 150% and the separate offline single-board
control in #1339. Record pass, fail or unverified for each step. Keep #1695
usability timings separate and share only sanitized evidence.

### Acceptance status for the December 30 candidate

[Native Windows acceptance run](https://github.com/jejellyroll-fr/fpdb-3/actions/runs/52856635405)
passed on Windows build 10.0.26100.0. Its
[sanitized evidence](windows-x64-evidence-52856635405.json) identifies the
same source SHA, artifact and archive hash as the pinned manifest.
The executable file versions were unavailable.

| Step | Status | Evidence |
| --- | --- | --- |
| Clean launch and restore | Unverified | Interactive GUI launches remain unverified |
| SQLite recovery and integrity | Passed | Interrupted write, two restores and integrity checks |
| Import and duplicate import | Passed | Frozen candidate, disposable WPN fixture |
| Report and hand review | Passed headless | Profit and HUD cache comparison, hand reconstruction |
| Replay and restart | Passed headless | Ordered actions, board and fresh-process replay fingerprint |
| Display scaling at 100%, 125% and 150% | Unverified | Physical display checks remain |
| Offline single-board control | Passed headless | Five cards and offscreen HUD paint |
| Multi-table endurance | Passed | 24 tables, 100,000 prefilled hands, 1,670 submitted, 3 backups, no errors |
| Tournament restore | Passed | 2 tournaments, 5 player links, 2 hands |

The two restores and integrity comparisons took 0.072 seconds in this run.
The endurance measurements are synthetic and do not establish interactive
usability timings. The candidate build's unrelated database integration
failure remains recorded above.

## Candidate built on 2026-12-29

The [Windows x64 build](https://github.com/jejellyroll-fr/fpdb-3/actions/runs/52478959003)
produced the candidate identified in
[the manifest](windows-x64-candidate-20261229.json). The original Actions ZIP
and its tar archive were independently hashed. Both executables have the
x64 PE machine identifier. The build used the Windows Server 2025 runner
image. The executable file version remains unverified until inspected on
Windows.

The Windows candidate smoke workflow downloads the pinned artifact,
checks its provenance and hashes, and runs the existing frozen smoke against
the extracted executable. Its evidence records the runner build and file
versions. This smoke covers bundled assets, deck preferences and HUD loading.
The additional recovery checks are recorded below. Display scaling still
requires the acceptance checks above.

### Native smoke result

The [Windows candidate smoke run](https://github.com/jejellyroll-fr/fpdb-3/actions/runs/52487519475)
passed on Windows Server 2025, build 10.0.26100.0, using the pinned archive
and executable hashes above. The evidence artifact reported no file version
for either executable. This verifies the bundled asset, deck preference and
HUD-loading smoke only.

### Native recovery and replay result

The [Windows recovery run](https://github.com/jejellyroll-fr/fpdb-3/actions/runs/52496293498)
passed on build 10.0.26100.0 with the same archive SHA-256. The sanitized
evidence records successful import, duplicate detection, annotations, report
and cache comparison, replay, interrupted write, double restore and integrity
checks. The recovery probe uses one WPN cash fixture. Subsequent runs cover
multi-table endurance and tournament restoration as recorded below. Executable
file versions were unavailable.

### Windows multi-table endurance · 2026-12-29

[Run 52502171136](https://github.com/jejellyroll-fr/fpdb-3/actions/runs/52502171136)
passed on Windows 10.0.26100.0 using the pinned candidate source
0e33552df89494896f0544ca2bc91a08e571303c and archive SHA-256
a9bb0cbce7711b804cb4075adb02a05031c9452192b4b0ad0f284d03dfdbc88a.
The synthetic SQLite workload used 24 tables, 100,000 prefilled hands,
1,670 submitted hands and 3 backups. No errors were reported. Hand loss,
duplication, player consistency, cache consistency and integrity checks passed.
SQLite 3.45.1 reported 17.567 s elapsed, import p95 0.0216 s and HUD p95
0.0662 s. The run did not verify physical display scaling. Executable
file version resources were unavailable in the evidence.

### Windows tournament restore · 2026-12-29

[Run 52502647032](https://github.com/jejellyroll-fr/fpdb-3/actions/runs/52502647032)
passed using the same pinned candidate and archive. Two tournament fixtures
produced 2 tournaments, 5 tournament-player links and 2 hands. Duplicate
import, double restore and SQLite integrity checks passed. The run also
passed the multi-table endurance checks. Clean and restored GUI launches,
physical display scaling and the offline single-board control remain unverified.

### Recovery probe extensions

The recovery probe also compares the ordered replay actions and starts a fresh
process to reopen the restored database and compare its replay fingerprint.
It records the elapsed time for the two restores and integrity comparisons.
The result from the next Windows candidate smoke run is needed to verify these
additional checks on the pinned executable. A source-level run alone does not
verify native Windows restart or physical display scaling.
