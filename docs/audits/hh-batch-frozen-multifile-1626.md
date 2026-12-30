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
