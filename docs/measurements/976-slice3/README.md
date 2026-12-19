# #976 slice-3 measurement artifacts

**Verdict: NOT CERTIFIED.** Bounded-query, exact-ID, zero-paint-query and
privacy gates pass. The declared latency budget fails on 12 of 21 applicable
rows. Visual audits fail. Local PostgreSQL/MySQL integration is NOT VERIFIED.

- `runs/<run>/combined/`: raw combined CSVs, summaries and run manifests.
- `runs/<run>/sections/`: raw per-section CSVs and manifests plus deterministic
  `measurements.json.gz`. `compression-manifest.json` records each original
  byte count and SHA-256, so compression can be verified without trusting this
  package's summaries.
- `comparisons/`: every baseline/candidate/control comparison, including all
  latency exceedances and candidate-only rows.
- `fixture/`: generator manifest and schema. The 265 MB synthetic database is
  deliberately excluded; seed 976 and the committed generator reproduce it.
- `logs/`: targeted, static, full-suite and red-on-base output actually read.
- `artifact-manifest.json`: path, byte count and SHA-256 for every curated file.
- `exclusions.json`: working databases, smoke/superseded captures and failed
  single-process runs excluded from this curated package.

The report generator and independent hard-gate/import probes are included.
Wall-clock measurements are evidence artifacts, not correctness-suite tests.
