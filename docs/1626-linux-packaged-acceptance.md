# Linux ARM64 packaged history smoke

The Linux ARM64 run at `0f2847cd9e4468c1930df5c692772e8105465e0b`
used a native ARM64 Docker environment on an Apple Silicon host. The build
used Python 3.11 on Debian Trixie and the locked build dependencies. The
filtered context excludes paths containing `pt4`, `campaign`, `fixture` or
`regression`. The smoke uses its own synthetic input and runs the bundled
application outside the checkout with networking disabled.

From a checkout with the revision available, on a Linux ARM64 Docker host
or an ARM64 Linux VM with Docker, run

```sh
python3 tools/build_hh_smoke_context.py --revision 0f2847cd9e4468c1930df5c692772e8105465e0b --output /tmp/fpdb-hh-context
docker build -t fpdb-hh-native /tmp/fpdb-hh-context
docker run --rm --network none fpdb-hh-native
```

The output directory must be empty or absent. The context builder reads
tracked files from the specified commit. Docker builds the PyInstaller
application and runs the packaged smoke.

The run returned `status: passed`. Parser, validated preview and save,
multi-file isolation, cancellation, private mapping reuse, rejected
publication and retry, concurrent publication, worker cleanup after owner
termination, and both archive publication interruption boundaries passed.
The source files and previous mapping were checked by the smoke.

This is a filtered, offscreen package. The build reported missing XCB
libraries, so it does not certify a visible Linux desktop. Windows packaging
and native desktop interaction remain separate checks. The output is local
evidence for the stated revision and environment.
