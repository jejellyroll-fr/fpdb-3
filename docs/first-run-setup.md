# First-run setup

On a new graphical profile, the setup guide offers an optional appearance
selection, detects installed rooms and lets you add rooms manually. Enter a
screen name and a readable hand history folder for each enabled room. Each
folder must be unique. Detection is a convenience and its suggestions can be
edited before saving.

Select **Import the configured folders after setup** to start the existing
Bulk Import workflow after saving. Its progress and import review remain
available in the Bulk Import tab. Import is opt-in. Room restrictions still
apply, including import-only rooms for which the HUD is disabled.

**Set up later** saves valid choices and defers the guide. Cancel leaves the
profile unchanged. To reopen the guide, start fpdb with `--initialrun`.
Use `-c <profile>` to select a disposable configuration for testing.
Headless and minimized startup do not display the guide.

## Verification

Run the configuration tests and the keyboard tests with a disposable profile:

```sh
python -m pytest -q tests/test_first_run_setup_2055.py tests/qt/test_first_run_setup_keyboard_2055.py
```

For an off-screen Qt run, set `QT_QPA_PLATFORM=offscreen`. This checks the
guide and its import selection. Installed-package detection and time to the
first hand, replay and permitted HUD require native package testing.
