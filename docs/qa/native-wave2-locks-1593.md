# POSIX interprocess lock lifecycle

## Root cause and reproduction

An unconditional release could operate on an absent descriptor or remove another owner's note. The POSIX path acquired with `flock` and released with `lockf`. A synchronized three-process test reproduced the ownership failure.

## Changes and regression coverage

Release only owned locks, remove the owner note before unlocking, and use matching `flock` operations. Keep the lock file inode stable for waiting processes. Tests cover repeated release, failed acquisition, OS errors, reacquisition and contention among three processes.

When a different user cannot open an existing lock file for writing, the POSIX path opens it read-only without `O_CREAT` and still takes an exclusive local `flock`. Tests cover read-only files and the Linux `protected_regular` rejection of `O_CREAT` in a shared sticky directory. If the file disappears during the fallback, acquisition fails without claiming ownership.

## Validation and limitations

73 focused tests passed on macOS, including real multiprocess contention and Windows/socket contract tests using stand-ins. A platform-independent flock stand-in exercises the POSIX error paths on Windows as well, bringing interlocks to 100% line and branch coverage in the focused run. For #1589, `test_busy_real_lock_preserves_owner_and_manual_retry` in `tests/test_native_autoimport_startup.py` verifies that a refused start leaves the owner intact and a manual retry succeeds after release. That test uses real POSIX locks and Qt signals. Native Windows and Linux execution remains subject to CI. Older running versions can still unlink their lock files, so mixed-version concurrent operation is not fully covered. No causal link to SQLite corruption has been established.

## Compatibility and credits

The shared release guard preserves the platform implementations. [bagage](https://github.com/bagage) identified repeated cleanup in [PokeitCo/fpdb-chaz#24](https://github.com/PokeitCo/fpdb-chaz/pull/24). The ownership race and stable-inode correction were independently developed for fpdb-3. No PT4 data or code is changed.

Related issue [#1593](https://github.com/jejellyroll-fr/fpdb-3/issues/1593).
