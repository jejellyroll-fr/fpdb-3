# Scoped parsing for hand history anonymization

## Decision

Use an optional observer carried by the converter into each Hand instance.
The observer receives an opaque per-instance token and the original seat
attempt before admission, filtering or rejection. Admission remains visible in
the resulting Hand. Tokens do not reference the Hand and do not depend on a
native hand ID. Consumers keep ordered evidence for the duration of a parse
and compare it after masking.

Each anonymizer pass creates a private error handler. It preserves the
importer’s classification and retry decisions while retaining only redacted
codes and local ordinals. FPDB logging is suppressed within the private
execution context. The context is restored on exit, including exceptions.
Ordinary imports keep their existing handler and logging behavior.

The desktop worker boundary from Wave 1 remains necessary. The observer and
private handler also support safe use within one interpreter. Neither adds a
global observer registry, import lock, persistent identity column or Qt
dependency to the new parsing contracts.

## Alternatives

| Criterion | A · Streaming observer | B · Per-hand snapshot | C · Converter instrumentation |
| --- | --- | --- | --- |
| Coverage | Central Hand admission path | Requires capture at the same path | Depends on each converter and late calls |
| Sitting out and order | Captures attempts in order | Preserved if captured before filtering | Depends on instrumentation points |
| Collisions | Visible before deduplication | Visible with ordered attempt storage | Can miss rejected attempts |
| Public API | Optional argument | Optional Hand state | Additional converter wrappers |
| Memory | Consumer chooses retention | Stores attempts on each Hand | Wrapper state per converter |
| CPU | One disabled check and optional callback | Additional allocations when enabled | Varies by converter |
| Testing | Direct event and parser tests | Snapshot and lifecycle tests | Separate coverage for each wrapper |
| Concurrency and reentrancy | Parse-local callback and tokens | Safe with per-instance state | Safe only if wrappers stay local |
| Privacy | Consumer controls lifetime | Evidence may outlive parsing | Wrapper lifetime needs care |
| Standard imports | Disabled by default | Disabled by default | More converter initialization paths |
| Wave 1 and PT4 | Compatible with worker boundary, no PT4 changes | Same process boundary | Higher converter-specific regression risk |

The selected design combines A with a small consumer-owned snapshot where
needed. The parser does not retain a snapshot or a complete Hand for indexing.
Repeated attempts remain visible even if the historical admission logic
rejects them. The anonymizer rejects conflicting seats and accepts reseating
between distinct Hand instances.

## Verification

Run the Wave 2 seat, converter, error, concurrency and anonymizer tests.
The historical hook reproduction runs only in a disposable subprocess.
Private logs use context-local suppression without changing global logging
handlers. Direct third-party output and desktop worker protocol validation
require separate integration coverage.

## Integration

The overlapping anonymizer change must be reconciled with PR 1632 after that
PR is resolved. Preserve its identity, token, hero, duplicate-content and
round-trip checks. The Wave 1 worker and its C01–C12 matrix remain separately
owned. Do not treat same-interpreter tests as worker certification.
