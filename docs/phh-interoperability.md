# PHH export and semantic round trips

PHH is an optional interchange format around fpdb's canonical hand model. The exporter only
emits a variant when the hand can be represented without losing its game rules or action
amounts. It does not replace the room parsers or `Hand` hierarchy.

## Supported mappings

The capability table is built from the same mappings used by the PHH importer:

| PHH variant | fpdb game | Limit |
| --- | --- | --- |
| `FT`, `NT`, `NS` | Hold'em, including short deck | Fixed, no limit |
| `PO`, `FO/8` | Omaha, Omaha Hi/Lo | Pot, fixed |
| `F7S`, `F7S/8`, `FR` | Seven-card Stud, Stud Hi/Lo, Razz | Fixed |
| `N2L1D`, `F2L3D`, `FB` | 2-7 Single Draw, 2-7 Triple Draw, Badugi | No limit, fixed |

Unsupported categories return a specific reason. This includes OFC, five/six-card Omaha,
Irish, Fusion, five-card Stud/Draw, ace-to-five draw, and mixed games without a lossless PHH
mapping. Tournament hands, run-it-twice boards, and hands with a separately recorded rake
are also refused until the importer and PHH mapping can preserve those details.

Action amounts that PHH's betting forms cannot express are refused the same way. The
exporter writes every check or call as a bare `cc`, which the importer reads as matching
the street's posted level (capped by the player's remaining stack), and every bet, raise
or completion as `cbr <total>`, which must exceed that level and, no/pot limit, raise by
at least the minimum. A native action outside those forms — calling a full big blind when
the posted big blind is a short all-in, say — would reimport as a different hand, so the
capability check walks the hand's betting, mirrors the importer's level and stack state,
and refuses the first inexpressible action with its street, player and amounts.

The PHH specification's current optional-field list has no separate rake amount; it defines
`winnings` as the post-rake collected values. See the [PHH field specification](https://phh.readthedocs.io/en/stable/spec.html)
and [optional fields](https://phh.readthedocs.io/en/stable/optional.html).

## Library and CLI

The reusable API accepts any fpdb `Hand` object whose game passes the capability check:

```python
from fpdb_3_legacy.phh_export import export_hand_to_phh, phh_export_capability

capability = phh_export_capability(hand)
if not capability.lossless:
    raise ValueError(capability.reason)
payload = export_hand_to_phh(hand)
```

For a single PHH hand, the CLI imports it into fpdb's model and writes a new PHH document:

```bash
python -m fpdb_3_legacy.phh_export input.phh output.phh
```

The exporter writes game fields, player order and stacks, forced posts, ordered actions,
cards, draw/discard events, table and time metadata, and winnings. It derives side pots from
the canonical contributions and contenders rather than serializing fpdb's internal objects.
PHH-imported Hands retain a detached copy of their source fields so interchange-only
annotations survive a PHH → fpdb → PHH pass.

## Semantic comparison

`canonical_hand_semantics()` compares the model fields across a round trip, not the serialized
TOML text. It covers game family and limit, seats and starting stacks, button, street actions
and amounts, dealt and discarded cards, boards, shown/mucked state, total and side pots,
returned chips, collected winnings, rake when absent/zero, and available tournament/cash
metadata. `compare_hand_semantics()` returns the first differing field with expected and
actual values; action mismatches include the street and player.

The PHH importer currently refuses tournament hands, so tournament round trips are not
advertised as supported here. The corpus runner integration belongs to #384 and remains a
separate follow-up.
