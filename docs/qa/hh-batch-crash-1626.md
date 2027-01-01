# Isolated hand-history batches

## macOS ARM64 packaged verification · 1 January 2027

Built the PyInstaller onedir/windowed application from
`b397b48ea28b54d53ee1f09c29c382b586d50d27` with Python 3.12.14,
PySide6 6.11.1 and PyInstaller 6.22.3. The application code is unchanged
by the test-only commit. The build used the resource and hidden-import
recipe in the PyInstaller CI job, with output outside the checkout.

```sh
python -m tools.hh_wave3_frozen_smoke --bundle /path/to/disposable/fpdb.app
```

The probe ran from a temporary directory with isolated data, home and
temporary directories and without `PYTHONPATH` or `PYTHONHOME`.
It returned

```json
{"cancel":"passed","cleanup":"passed","concurrent_publication":"one_winner_and_private_mapping_preserved","crash_recovery":"owner_killed_and_staging_removed","multifile":"independent_batches_validated_and_saved","parser_probe":"passed","preview":"validated_and_saved","private_mapping":"created_and_reused","publication_guards":"conflict_change_and_retry_passed","status":"passed"}
```

This was a local build without notarization. Windows and Linux packaged
execution were not verified in this run.

The source suite covering interruption before and after archive publication,
package handling and batch isolation passed 126 tests. The archive interruption
test checks cleanup of both private copies and preservation of the complete
published archive when the owner dies after publication.

## Certification scope

The controls below use synthetic histories. Run the Qt controls with
`QT_QPA_PLATFORM=offscreen python -m pytest -o addopts= -q tests/test_hh_batch_qt*.py`.
The test names identify the individual controls in `test_hh_batch_qt.py` and
`test_hh_batch_qt_live.py`. Privacy checks also live in
`test_hh_batch_qt_privacy.py`.

| Control | Test selector |
| --- | --- |
| C01 | `test_c01_live_import_while_worker_collects` |
| C02 | `test_c02_two_batches_finish_in_either_order` |
| C03 | `test_c03_exception_after_collection_is_redacted` |
| C04 | `test_c04_cancel_at_each_phase` |
| C05 | `test_c05_kill_worker_during_partial_write` |
| C06 | `test_c06_inactive_cash_seat_is_masked` |
| C07 | `test_c07_live_error_history_is_unchanged` |
| C08 | `test_c08_no_marker_in_status_or_failure` and `test_real_parser_failure_does_not_expose_any_synthetic_marker` |
| C09 | `test_c09_real_source_worker_dispatch_fails_closed_or_validates` and `test_complete_worker_smoke_from_source` |
| C10 | `test_c10_repeated_success_failure_cancel_and_retry` |
| C11 | `test_c11_collision_leaves_an_independent_live_import_unchanged` |
| C12 | `test_c12_parent_method_identity_across_lifecycle` and `test_c12_method_identity_after_interruption_and_live_import` |

The packaged smoke additionally kills the owner after a real worker reports
progress and checks removal of its private staging directory and lock, and
preservation of the input. Run it with
`python tools/hh_wave3_frozen_smoke.py --bundle PATH_TO_BUNDLE`.
The macOS ARM64 PyInstaller application passed this smoke locally. The
Windows and Linux packaged runs require their respective CI jobs. Check those
jobs on the PR revision before treating those platforms as certified.

The extended local run uses `tests/test_hh_batch_*.py`,
`tests/test_hh_contributor_policy_1628.py`, `tests/test_hh_copy_validation_1629.py`,
`tests/test_hh_scoped_identities_1627.py`, `tests/test_subprocess_launch.py`
and `tests/test_anonymize_hh.py`. No private histories are required.

## Active preview during owner termination

At `11413ceef16d8c778bef461b3fd566a83cfbfc45`, the worker coordinates
orphan cleanup with active preview and publication work. The watchdog requests
cancellation before waiting for that work to stop. If a parser does not
cooperate, the POSIX reaper waits for the worker process to exit before
discarding its private staging. A failed reaper launch leaves the journal for
the next guarded sweep.

The focused isolation, worker-save and frozen-smoke suites passed 149 tests on
macOS ARM64 with Python 3.11.16. Six repeated synthetic owner-kill probes also
passed. A local PyInstaller 6.22.3 application passed the packaged smoke at
the revision above. The build was locally signed and was not notarized.
Windows and Linux packaged execution remain unverified for this revision.
