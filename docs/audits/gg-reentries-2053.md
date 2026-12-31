# GGPoker re-entry historical preview

The preview for #2053 compares stored GGPoker entries with independently reviewed
summary evidence. It opens a closed, standalone SQLite copy in read-only mode.
It does not import, repair, or update anything. Do not point it at a live database.
Use only a copy authorized for this purpose. SQLite sidecars cause the tool to
refuse the snapshot. The file is fingerprinted before and after the preview.

Run from the repository root with a reviewed evidence file and the copy.

```sh
python -m tools.audit_gg_reentries_2053 --snapshot /path/to/copy.sqlite --evidence /path/to/reviewed.json
```

The JSON file is an array of observations. This example uses synthetic values.

```json
[
  {
    "tournament": "900000034",
    "player": "Hero",
    "paid_entries": 3,
    "buyin": 1000,
    "fee": 100,
    "currency": "USD",
    "prize": 3000,
    "prize_currency": "USD",
    "rank": 2,
    "standard_entries_only": true
  }
]
```

Amounts are integer minor units. `paid_entries` includes the initial entry.
Use null for unknown values. Set `standard_entries_only` to true only when the
source establishes that there are no additional costs or awards such as rebuys,
add-ons or bounties. The preview excludes financial deltas for incompatible or
unknown currencies, incomplete evidence, and stored knockout results. It compares
the aggregate prize once per tournament and player. Repeated identical evidence
is counted once, and conflicting evidence or ambiguous stored entries remain
unresolved. A stored unnumbered legacy row is treated as one stored row.

The report contains tournament IDs and a deterministic hash of each player name.
These identifiers can still be sensitive. Keep the report and evidence private.
Only the supplied observations are assessed, so counts do not estimate the full
database's affected population. No changes to PT4 baselines are made.
