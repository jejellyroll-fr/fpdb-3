# Packaged multi-file batch smoke · #1626

The macOS ARM64 PyInstaller application was built from source revision
`59ad63871b21cdc5ed5d35fe5928af9348695cdc` with the smoke probe from
`8b5447d022fbc6adf1f927ac2fe4197676b37caa`. The probe is copied into the
disposable bundle for the duration of the test. The app code is unchanged by
the probe commit. Python 3.13.13, PySide6 6.12.1 and PyInstaller 6.22.3 were used.

The smoke starts two independent real workers, validates and publishes a
two-file batch and a separate one-file batch, checks masking and original
bytes, and verifies private directory cleanup. Each private mapping must
contain exactly its own identities, with distinct aliases and matching
per-file published names. The existing parser, preview
and cancellation probes also run. All inputs are synthetic.

The command

```sh
python tools/hh_wave3_frozen_smoke.py --bundle /path/to/disposable/fpdb.app
```

returned

```json
{"cancel":"passed","cleanup":"passed","multifile":"independent_batches_validated_and_saved","parser_probe":"passed","preview":"validated_and_saved","status":"passed"}
```

The PyInstaller build follows the resource and hidden-import recipe in
[the Qt certification report](../hh-anonymization-qt-certification.md#paquets).
The local build is not a signed distribution. Windows and Linux packaged
multi-file execution remain unverified. CI runs the same smoke after building.

## macOS ARM64 · 30 December 2026

The application code at `7e58eaafaaa2460dee7b3233bc5bff999ab58ede`
was built with Python 3.11.16, PySide6 6.12.1 and PyInstaller 6.22.3.
The PyInstaller onedir/windowed recipe in the [Qt report](../hh-anonymization-qt-certification.md#paquets)
was used with the macOS icon and the output directories outside the checkout.
The build emitted warnings about optional OpenGL, a psycopg binary submodule
and a Linux libc lookup. The resulting unsigned `fpdb.app` passed

```sh
python tools/hh_wave3_frozen_smoke.py --bundle /path/to/disposable/fpdb.app
```

```json
{"cancel":"passed","cleanup":"passed","multifile":"independent_batches_validated_and_saved","parser_probe":"passed","preview":"validated_and_saved","status":"passed"}
```

The probe ran from a temporary directory with `PYTHONPATH` and
`PYTHONHOME` removed and isolated data, home and temporary directories.
This result covers the macOS application at the code revision above.
Windows and Linux packaged execution still require their own results.

## macOS ARM64 · 31 December 2026

The application at `212d4c15a4061c645ca7069573356215d43a0b1f` was rebuilt
with Python 3.11.16, PySide6 6.12.1 and PyInstaller 6.22.3 using the
onedir/windowed recipe in the Qt certification report. This was a local
unsigned distribution build.

The packaged smoke passed on synthetic inputs. It exercised independent
multi-file batches, cancellation, private mapping reuse, publication
conflict and source-change rejection followed by retry, and cleanup after
the owner process was killed.

```json
{"cancel":"passed","cleanup":"passed","crash_recovery":"owner_killed_and_staging_removed","multifile":"independent_batches_validated_and_saved","parser_probe":"passed","preview":"validated_and_saved","private_mapping":"created_and_reused","publication_guards":"conflict_change_and_retry_passed","status":"passed"}
```

The command was `python tools/hh_wave3_frozen_smoke.py --bundle PATH_TO_BUNDLE`.
Windows and Linux packaged results remain unverified for this revision.

## macOS ARM64 · concurrent publication

Source revision `2be11deefa0506a0dec65934ddeea18b92a07e46` was built
locally with Python 3.11.16, PySide6 6.12.1 and PyInstaller 6.22.3 on
macOS 27.0.1 ARM64. The onedir/windowed build used the CI resource and
hidden-import recipe with output directories outside the checkout. The app
was locally signed by PyInstaller and was not a notarized distribution.

The following command passed with synthetic inputs.

```sh
python tools/hh_wave3_frozen_smoke.py --bundle /path/to/disposable/fpdb.app
```

```json
{"cancel":"passed","cleanup":"passed","concurrent_publication":"one_winner_and_private_mapping_preserved","crash_recovery":"owner_killed_and_staging_removed","multifile":"independent_batches_validated_and_saved","parser_probe":"passed","preview":"validated_and_saved","private_mapping":"created_and_reused","publication_guards":"conflict_change_and_retry_passed","status":"passed"}
```

The concurrent publication probe verified that one save won and the private
mapping remained intact. The probe ran with isolated data, home and temporary
directories and without `PYTHONPATH` or `PYTHONHOME`. Windows and Linux
packaged runs remain unverified for this revision.
