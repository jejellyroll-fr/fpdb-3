# Offline PFR replay comparison

Run `python -m tools.pt4_pfr_replay --before BEFORE.csv --after AFTER.csv --output NEW.json`
on fresh exports from two disposable FPDB databases built from the same
authorized histories. The output must be a new file. Inputs contain private
identities and must remain local. The command creates a random HMAC key in
memory and emits only pseudonymous change identifiers. Identifiers cannot be
joined across independent invocations.

The comparison requires unique site, hand, and player identities and equal
populations. It checks raw VPIP, PFR, and 3Bet event and opportunity flags.
Null remains distinct from zero. It reports PFR opportunity changes and counts
all other raw changes. It does not retrieve PT4 data, reconstruct legal rights,
or certify that a particular change is correct. Validate those separately with
original actions and a matching native snapshot.

The optional native capture diagnostic writes identity-bearing differences only
to a new private local file. It requires POSIX owner-only file permissions.
On Windows it returns PRIVATE_DIAGNOSTICS_UNAVAILABLE before prompting for
credentials until an owner-only ACL implementation is available. Aggregate-only
comparison remains available. Keep all diagnostic files outside Git.
