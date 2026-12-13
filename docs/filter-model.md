# Filter domain model (#951)

`fpdb_3_legacy/filter_model/` is the Qt-free model behind the shared filter sidebar. Nothing in it
imports a widget or opens a database; the legacy `Filters` widget is not migrated to it yet.

| Module | Role |
| --- | --- |
| `context.py` | `Scope` (cash/tournament), `StartMechanism`, `TableStructure`, `ReportCapabilities`, and `capabilities_from_display()` which adapts the legacy `display` flags |
| `definitions.py` | `FilterDefinition` registry: stable id, kind, scopes, priority, advanced, display-option, dependencies, options key |
| `state.py` | Immutable `FilterState`; `Selection` (ALL / NONE / SUBSET), `PeriodValue`, `RangeValue`; validation; `reconcile()` |
| `controller.py` | Draft vs applied state, dirty tracking, apply/reset/clear, scope switch, stale-request generations, active-filter chips |
| `legacy.py` | `from_legacy()` / `to_legacy()` between `FilterState` and the `getSites`, `getGames`, `getLimits`... getters |

## Semantics

- **All / none / subset** are distinct. A subset that loses every value on refresh becomes NONE, never ALL.
- **Scope** is cash or tournament. A report gets a scope switch only if it can switch (`scope_switchable`).
  Cash reports never get buy-ins; tournament reports never get stakes.
- **MTT / SNG** are not one enum: scope, start mechanism and table structure are separate, each with `UNKNOWN`.
  `getTourneyFormat()` keeps its contract (`all`, `knockout`, `freezeout`).
- **Display options** (`group_by`, `graph_ops`) are not population predicates and never produce chips.
- **Chips** (`active_filters()`) describe the *applied* state, not unapplied edits.
- **Stale responses**: `apply()` returns a request with a generation; `is_current()` is false for any older one.
- Ids are canonical (values keep currency and variant); state never holds translated labels.

## Legacy getters

The legacy getters return the checked values, so ALL and a full explicit subset look the same there.
`from_legacy()` needs the offered options: everything checked is ALL, nothing checked is NONE.
Date and hero criteria are not bridged yet.

## Not covered yet

Widget wiring, the options provider, preset persistence, and metadata extraction for start mechanism and
table structure (the enums exist, no data source fills them).
