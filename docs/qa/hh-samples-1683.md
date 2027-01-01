# Hand-history sample package smoke

Build the application using the platform's normal PyInstaller build. Run the
probe against a disposable bundle, since the launcher temporarily adds a
module to its resources. On macOS, use the generated `fpdb.app` bundle.

```sh
python tools/hh_samples_frozen_smoke.py --bundle dist/fpdb.app
```

The probe launches outside the checkout with isolated home, application data
and temporary directories. It opens the actual sample dialog, validates the
HORSE and 8-Game examples, blocks the ambiguous example, loads and masks a
synthetic local file, then resets the dialog. It checks that the source is
unchanged and that no database file appears in the application data directory.
The probe emits a summary without source paths or history text.

The macOS ARM64 PyInstaller 6.22.3 build passed locally at development
`7032d6b3c`, with Python 3.11.16 and Qt 6.12.1. The probe ran with Qt's
offscreen platform. Windows and Linux packages remain unverified. Network
traffic and physical desktop scaling were not measured by this probe.
