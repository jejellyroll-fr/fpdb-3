# Local PLO4 scenario review

The initial #1692 implementation projects a selected #1282 decision into the
offline `closing-plo4-prefix/v1` contract and validates a local scenario bundle.
No solver is started and no data is sent.

```sh
PYTHONPATH=. python tools/project_plo4_scenario_prefix.py \
  --export /private/path/decisions.json --decision OPAQUE_ID \
  --output /private/path/prefix.json
```

The output is a new private file. The projection preserves folded contributions
and uses big blinds as rational amounts. Supply this exact prefix to the
external #785 adapter with a separately prepared model. Its trace must bind
the prefix digest, model digest and model revision.

The local bundle is a JSON object with `schema` set to
`fpdb-plo4-review-bundle/v1` and `model`, `trace` and `result` taken from the
offline model and adapter output. `load_scenario` checks the current local
decision, model conditioning, card collisions, result context, amounts and
coverage. It refuses stale, malformed, oversized or unpriced inputs. Keep the
bundle private because it contains modeled holdings.

When assembling the bundle at evaluation time, record `model_sha256` and
`prefix_sha256` in the result using the canonical digests of the inputs
actually supplied to the adapter. Unbound results are rejected. Preserve
these fields with the result when moving it between local files. Coverage
must agree with the validated joint deals and their total weight.

The checks establish consistency, not authenticity of an external result.
The displayed equity and EV are conditional on the supplied model. They do
not identify an opponent's real cards or certify a strategy. A missing result
has no numeric EV.

In the Replayer, choose **PLO4 scenario…**, select the local bundle and the
same key used for the #1282 export. The Replayer seeks to the verified action
and previews the finding. Confirm to append it to the private note, or cancel
to return to the previous frame. Existing notes, tags and review status are
preserved. A changed hand, file or note is rejected before saving.

The native evaluator must be run separately on the projected prefix and an
explicit model. The optional cross-project test uses a local poker-eval
checkout and its built `pe-plo4-flop-call-ev` binary.

Run the local tests with

```sh
python -m pytest -q tests/test_plo4_scenario_review_1692.py tests/test_plo4_closing_prefix_1282.py
QT_QPA_PLATFORM=offscreen python -m pytest -q -m "" tests/qt/test_plo4_scenario_replayer_1692.py
FPDB_1692_POKER_EVAL_ROOT=/path/to/poker-eval \
FPDB_1692_POKER_EVAL_BINARY=/path/to/pe-plo4-flop-call-ev \
  python -m pytest -q tests/test_plo4_scenario_native_1692.py
```

To exercise the real Replayer and bookmark persistence on disposable SQL
servers, install the corresponding server binaries and Python drivers, then run

```sh
QT_QPA_PLATFORM=offscreen FPDB_1692_TEST_ENGINES=postgresql,mariadb,mysql \
  python -m pytest -q -m "" tests/qt/test_plo4_scenario_replayer_1692.py
```

The server helper requires a non-root POSIX account. The servers must be available on `PATH`. MySQL must be version 8.4. The
optional `FPDB_1692_MYSQL_BINARY` selects its local executable. Each server
uses a fresh temporary data directory and random credentials. The test checks
cancel and confirmation against an existing note, status and tag. It uses a
synthetic scenario bundle and does not run the external evaluator.

The combined run passed on macOS ARM64 with SQLite, PostgreSQL 16.16,
MariaDB 13.1.2 and MySQL 8.4.13 using Qt offscreen. Physical display behavior
remains unverified by this test.

The optional native evaluator test also checks two synthetic opponent models
against the same observed prefix. A Cocoa Replayer test opens the actual
confirmation dialog for both signs, cancels one and saves the other. It checks
that an abstained result produces no finding. Run both with the local evaluator
configured as above and `QT_QPA_PLATFORM=cocoa` on macOS.

On macOS ARM64, using poker-eval revision
`bf74bbee153bb3a87e793141aee8a5213db43e83`, the synthetic models produced
approximately +46.8438 BB and −7.8242 BB. Both dialogs were inspected locally.
The external evaluator remains optional and the result depends on the models.

The offscreen native scenario and Replayer checks can also be run together
against all four disposable SQL engines. The native tests verify the model
revision and digest in the preview and saved finding, alongside the two EV
signs and an abstention. The SQL servers are optional for the standalone native
test. Set `FPDB_1692_MYSQL_BINARY` when the MySQL 8.4 executable is not on `PATH`.

```sh
QT_QPA_PLATFORM=offscreen FPDB_1692_TEST_ENGINES=postgresql,mariadb,mysql \
FPDB_1692_POKER_EVAL_ROOT=/path/to/pinned/poker-eval \
FPDB_1692_POKER_EVAL_BINARY=/path/to/pe-plo4-flop-call-ev \
  python -m pytest -q -m "" tests/test_plo4_scenario_native_1692.py \
  tests/qt/test_plo4_scenario_replayer_1692.py
```
