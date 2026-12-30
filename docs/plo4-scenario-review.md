# Local PLO4 scenario review

The initial #1692 implementation projects a selected #1282 decision into the
offline `closing-plo4-prefix/v1` contract and validates a local scenario bundle.
No solver is started, no data is sent, and no annotation is saved.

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

The checks establish consistency, not authenticity of an external result.
The displayed equity and EV are conditional on the supplied model. They do
not identify an opponent's real cards or certify a strategy. A missing result
has no numeric EV.

The Hand Review UI, explicit annotation confirmation and native end-to-end
adapter execution remain to be integrated. The source hand and its review
status are unchanged by this module.

Run the local tests with

```sh
python -m pytest -q tests/test_plo4_scenario_review_1692.py tests/test_plo4_closing_prefix_1282.py
```
