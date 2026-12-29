# Verified historical repair previews

`verified_source_assessor` and `verified_source_batch_assessor` connect
`statistical_repair.preview` and `preview_batches` to an independently verified
original history and a rule-specific reconstructor. The batch adapter checks
each source once for all requested rules in a page.

The caller supplies a resolver that authenticates the original history and
attests its completeness. The adapter checks the parsed NLHE hand against
saved site, game, player, stack and action facts before comparing reconstructed
fields. A missing or unverified source remains `replay_required`. Unsupported
betting structures are `unsupported`, and missing source seats or actions
produce `insufficient_evidence`. A saved-row mismatch requires reimport.
Unknown reconstructed values cannot produce a repairable
finding. The reconstructor must return exactly the selected rule's fields for
each player without reading stored statistical flags.

Use a consistent read-only database snapshot. These adapters do not enable
writes, create backups or advance rule markers. The caller must supply a
certified family reconstructor. The test uses parser output as its oracle to
exercise the adapter on a disposable SQLite database, including corrupted
flags and source actions. Server certification and production rule integration
remain necessary.
