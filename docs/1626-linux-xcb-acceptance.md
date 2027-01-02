# Linux ARM64 packaged history acceptance

The Linux ARM64 run at `6cc7038daec73a645675b07eb3b8d041e695c912`
used Debian Trixie, Python 3.11 and a native ARM64 Docker environment.
The packaged application ran with the XCB Qt platform on Xvfb. The probe
checked that the history dialog became visible. Networking was disabled
during the smoke.

The probe returned `status: passed`, `qt_platform: xcb` and
`dialog: visible`. Parsing, preview and save, multi-file isolation,
cancellation, private mapping reuse, rejected publication and retry,
concurrent publication, worker cleanup after owner termination, and both
archive interruption boundaries passed.

## Reproduce

From a checkout containing the revision, on an ARM64 Docker host

```sh
python3 tools/build_hh_xcb_smoke_context.py --revision 6cc7038daec73a645675b07eb3b8d041e695c912 --output /tmp/fpdb-hh-xcb-context
docker build -t fpdb-hh-native /tmp/fpdb-hh-xcb-context
docker run --rm --network none -e FPDB_FROZEN_PROBE_QPA=xcb fpdb-hh-native sh -c '
  Xvfb :99 -screen 0 1280x1024x24 -nolisten tcp & server=$!
  trap "kill $server 2>/dev/null || true" EXIT
  for i in $(seq 1 100); do test -S /tmp/.X11-unix/X99 && break; sleep 0.1; done
  test -S /tmp/.X11-unix/X99 || exit 1
  export DISPLAY=:99
  python -m tools.hh_build_frozen_smoke
'
```

The output directory must be empty or absent. The context contains tracked
files from the selected commit and excludes paths containing `pt4`,
`campaign`, `fixture` or `regression`. The Dockerfile comes from the
checkout running the context builder. The smoke uses synthetic inputs.

Xvfb verifies Qt visibility on a virtual X server. Physical desktop behavior
and native Windows packaging remain separate checks.
