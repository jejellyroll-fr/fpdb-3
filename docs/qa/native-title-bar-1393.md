# Native title bar certification (#1393)

## macOS packaged build

Run observed on 2026-12-21 on an Apple Silicon Mac.

| Field | Observation |
| --- | --- |
| App version | FPDB 3.11.1 |
| Packaging | PyOxidizer |
| Git checkout | No; Help → Version reports a packaged or exported build |
| OS | macOS 27.0.1, arm64 |
| Help → Version | Shows `FPDB 3.11.1` and the packaging/environment report |
| Native window title | `Free Poker DB 3` |
| Visible title bar | `Free Poker DB 3` |
| Display scaling | Not recorded |

**Verdict: fail for build identity in the title.** The app's Version page identifies
3.11.1, but neither visible title string carries the version or release channel.
This establishes a finding for this installed PyOxidizer artifact. It does not
identify the source commit used to package it.

The app showed a configuration-version notice before opening. Help → Version
reported an active SQLite connection.

## `development` source checks

The source currently constructs one title from the app name and resolved build
identity, then assigns it to the native window and the drawn title bar. The
local automated checks passed:

- `rtk uv run pytest -m qt tests/test_main_window_title_bar.py tests/test_version_info.py tests/test_build_provenance.py tests/qt/test_gui_version_info.py -q` — 19 passed
- Ruff passed on the title, provenance, and version-info files

These are offscreen and unit checks. They do not certify a native `development`
checkout window.

## Remaining platform evidence

| Platform/build | Verdict |
| --- | --- |
| macOS packaged 3.11.1 / PyOxidizer | Fail: title omits version and channel |
| macOS `development` checkout | Unverified natively |
| Windows stable and development | Unverified |
| Linux stable and development | Unverified |

No scaling or paired screenshots were captured in this run. Keep #1393 open for
the remaining native sessions and evidence.
