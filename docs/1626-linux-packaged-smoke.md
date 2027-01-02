# Linux packaged history privacy smoke

On 2027-01-02, the full `hh_build_frozen_smoke` probe passed on Linux
ARM64 in an isolated container. The PyInstaller bundle was built and run
with Qt's offscreen platform. The execution container had no network.
Only synthetic histories were used. The history batch and smoke sources
were compared with development at `c8c2bb9ea` before the run.

The probe reported successful parsing, preview and save, independent
multi-file batches, publication conflict and retry handling, concurrent
publication with the private mapping preserved, cancellation, mapping reuse,
worker termination and staging cleanup, and archive recovery at both
publication boundaries followed by retry.

From a disposable Linux environment with the build dependencies installed,
run the same probe with

```sh
python -m tools.hh_build_frozen_smoke
```

The build emitted warnings about missing Qt X11 libraries. This run covers
offscreen execution and does not establish native desktop rendering or
Windows behavior. The [native workflow](../.github/workflows/history-packaged-native.yml)
provides separate platform checks. Windows packaged acceptance remains open
until a successful native run is recorded.

## XCB run under Xvfb

On 2027-01-02, the ARM64 Linux build passed the same smoke with Qt 6.12.1
and Python 3.12.16. The probe opened the actual hand-history dialog and
reported `qt_platform=xcb` and `dialog=visible`. The build environment
included the Qt XCB libraries, including `libxcb-shape0`. The test container
had no network during build or execution. Only synthetic histories were used.
The source copy excluded PT4 and campaign files, so this is a filtered build.

On a Linux host with Xvfb and the build dependencies installed, run

```sh
xvfb-run -a env FPDB_FROZEN_PROBE_QPA=xcb python -m tools.hh_build_frozen_smoke
```

The option requires the selected Qt platform and a visible dialog. The default
probe remains offscreen. Xvfb covers a virtual X11 display; physical desktop
scaling and Windows packaged acceptance remain unverified.
