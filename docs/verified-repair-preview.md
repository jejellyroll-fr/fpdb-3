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
certified family reconstructor. The production rule dispatcher supports NLHE squeeze, opener four-bet and
direct C-bet and Check-Raise V2 reconstruction. Check-Raise V2 requires
known legal rights at the first response to the opening wager. Intervening
raises and later back-raises do not become new check-raise opportunities. The integration test compares these independent reconstructions
with saved rows on disposable databases, including corrupted flags and
source actions. The server test covers PostgreSQL, MySQL 8.4 and MariaDB using
the existing disposable SQL configuration and safety checks. The strict
`tests.helpers.repair_certification` runner requires all three server cases to
pass without skips. Other rules remain unsupported and additional family
integration remains necessary.
