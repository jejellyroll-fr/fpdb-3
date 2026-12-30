# Closing PLO4 flop decisions

The local exporter describes a cash PLO4 high decision immediately before the
recorded Hero action. It requires the other remaining players to have no chips
behind, and a full call must produce one pot without an unmatched contribution.
The recorded response does not select the decision. A pending player, a live
opponent stack, an ambiguous amount, or an unsupported hand is refused. This
first version excludes tournaments, multiple boards, cash-outs, bomb and splash
pots, and side pots. It does not estimate EV or infer ranges.

## Format

The schema is `fpdb-3/plo4-closing-flop`, version 1. Amounts are integer
hundredths of the stated currency. `added_cents` is the amount put in by an
action. `to_cents` is the actor's total on that street after the action, or
null for a fold or check. The action index spans preflop and the flop. The
separate `flop_action_index` counts prior flop actions only. Forced posts
are listed separately.

`gross_pot_cents` includes folded money and is measured before the decision,
before rake. `to_call_cents` is the full call. `pot_after_call_cents` is
the gross pot if Hero calls. Seat totals include forced posts and earlier
streets. Street totals exclude antes. Behind amounts are the stacks before
Hero's choice. Only the flop and Hero's four cards are included. Opponent
cards, later streets, results, rake and model assumptions are omitted.

The opaque decision ID is an HMAC of the source identity and decision
location. Keep the key and optional local lookup separate from the public
document. Changing the key changes the IDs. The public example key is for
synthetic fixtures only.

## Local export

Use an existing SQLite database and configuration. Explicit hand IDs narrow the
scope, and the stored Hero must match the supplied name. The database is
opened read-only. Output paths must be new files.

```sh
python -m tools.export_plo4_closing_prefix \
  --database /path/to/authorized.sqlite3 --config /path/to/HUD_config.xml \
  --hand-id 123 --hero LOCAL_HERO --key-file /private/export.key \
  --output /private/prefixes.json --local-map /private/lookup.json
```

Repeat `--hand-id` for additional hands. The key must contain at least 16
secret bytes. The local map is optional and contains database IDs. Review the
coverage and skip reasons before sharing the public document. No network
requests are made.

## Synthetic example

The pinned example is `tests/fixtures/plo4_closing_1282.json`. Its digest and
decision ID are in the adjacent manifest. Regenerate or verify it with

```sh
python -m tools.regenerate_plo4_closing_fixture
python -m tools.regenerate_plo4_closing_fixture --check
```

In the example, BTN faces 20.20 into 109.60 after BB folds. If BB calls
instead, the gross pot is 129.80 with three eligible seats. If BB is still
to act, the decision is refused. The tests cover both branches, paired
responses, later cards and payouts, malformed raise amounts, and reconstruction
from SQLite. An opt-in PostgreSQL test requires a new, empty database named
`fpdb_wave10_1282_*` and the `FPDB_1282_DATABASES=postgresql` and
`FPDB_1282_POSTGRES_{DB,PORT,USER,PASSWORD}` environment variables.
