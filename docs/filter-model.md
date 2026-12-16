# Filter domain model (#951)

`fpdb_3_legacy/filter_model/` is the Qt-free model behind the shared filter sidebar (user guide: [filters.md](filters.md)).
Nothing in it imports a widget or opens a database. The legacy `Filters` widget does not run on it yet: it keeps its
check boxes as the source of truth and bridges to the model (`capture_state`, `apply_state`, `describe_population`).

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
Hero is not bridged; the period is bridged by `Filters.capture_state` / `apply_state` rather than `from_legacy`.

## Not covered yet

`filter_options.py` turns stored stake and buy-in keys into labels, groups and order (keys are unchanged, so presets and queries keep working). Not covered: small blind and currency in stake labels, metadata extraction for start mechanism and
table structure (the enums exist, no data source fills them), visual regression
captures, and moving the check boxes themselves out of `Filters`.

## Applied-filter chips

`Filters.create_active_bar(apply_button)` returns an `ActiveFilterBar` for a report. The chips describe the
population **applied** by the report's apply button (`Filters.mark_applied()` for loads that bypass it), never
unapplied edits; a "Changes not applied" note shows when the sidebar differs. Removing a chip resets that criterion
to its default and runs the same apply button, so chips, pending state and results stay in step. The hero chip is
shown but not removable. A criterion at its default (everything offered) has no chip; nothing selected shows as
"none", never as All; a long selection shows a count with the full list in the tooltip. Values hidden by the hero
cascade are not "offered" and do not count as a narrowed selection. Pilots: Cash Player Stats and Tournament Player Stats.

## Sticky Apply and density

`Filters.build_sidebar()` returns the sidebar a report mounts: the filters scroll, and the report's button(s) plus
**Reset filters** sit in a footer under them, so a long list never pushes Apply out of view. Reset puts every
criterion back to its default (the hero stays) and loads nothing. Pilots: Cash and Tournament Player Stats; other
reports keep the buttons at the end of the panel.

The density (Compact / Standard / Comfortable, `fpdb_3_legacy/filter_density.py`) is independent of the theme and of the
text size: it only changes control padding, secondary-button and list-row heights, and section spacing, in logical
pixels (Compact controls are 28 px high). It is saved as `general/filter_density`, chosen in **View > Filter density**, and
applies to open sidebars at once. Compact is the default.

## Presets

`filter_presets.py` (Qt-free) stores named presets as one JSON document in `<general filter_presets>`:
`{"version": 1, "presets": [{id, name, scope, database, criteria}]}`.

- **Canonical ids only**: `criteria` holds ids and modes (`all` / `none` / `subset` + values), never labels, SQL or code.
  Hero and display options (grouping, graph series) are not saved.
- **Relative periods**: a period is a #942 preset name (`last7`, `this_month`...) and is recomputed when applied; only
  Custom keeps its two dates.
- **Scope**: cash or tournament; a preset is offered only to reports that read its scope. Names are unique per scope
  (case-insensitive); a preset belongs to the database it was saved in.
- **Version safety**: older documents go through `_MIGRATIONS`; a newer or unreadable document is left untouched and
  saving is refused with a message instead of overwriting it.
- **Applying** (`Filters.apply_state`) sets the sidebar as an unapplied edit (nothing is queried) and leaves criteria the
  preset does not mention as they are. What it could not set is shown under the selector: criteria this report has no
  control for, saved values no longer offered (with the list in the tooltip), saved criteria that could not be read.
- The selector (`Presets` display flag) offers Save as, Update, Rename, Duplicate and Delete; replacing a name asks first.
  Pilots: Cash and Tournament Player Stats.

## Reports using the shared features

Cash and Tournament Player Stats, Graph Viewer, Tournament Graph Viewer, Session Viewer, Hand Viewer, Tournament
Hand Viewer and the Opponents report all mount `Filters.build_sidebar()` (sticky Apply/Reset), show the applied-filter
chips (`create_active_bar(apply_button=N)` with the button that loads the report) and offer presets (`Presets` flag).
Each calls `mark_applied()` when it loads, so an automatic first load or a drill-down also sets the chips.
`tests/test_filter_report_wiring.py` checks this wiring for every report. Reports not listed (research screens, the
results calendar) do not use `Filters` yet.

## Collapsing the sidebar

`filter_sidebar_collapse.SidebarCollapse` finds the `QSplitter` the sidebar is added to, toggles on a handle
double-click or from the applied-filter bar's button, and stores `{"width", "collapsed"}` through
`Config.get/set_table_layout("filter_sidebar")`: one layout shared by every report.

## Visual regression

Pixel baselines would only pass on the platform that made them (fonts differ), so the automated check measures
geometry: `tests/qt/test_filter_sidebar_layout_regression.py` builds the cash and tournament sidebars at each density
and at 240 and 320 px, and checks that nothing is wider than the sidebar, there is no sideways scrolling, Apply and
Reset are fully in view, controls are at least 20 px tall, none overlap, and denser settings are never taller.
`tools/render_filter_sidebar.py --out DIR` writes the pictures for a human to look at (throwaway database and a copy
of the configuration).

## The controller in the widget

`Filters.controller` is a `FilterController` built from the report's display flags. The check boxes stay where the
edits happen; the controller owns what the widgets only used to imply:

- the **draft** is the widgets' `capture_state()`, taken with `replace_draft` (invalid or foreign values are left out
  and reported, since the widget can be caught mid-edit);
- the **applied** state is frozen by `apply()` when the report's button runs (or `mark_applied()` for an automatic
  load), and `last_request` is the `ApplyRequest` of that load;
- **pending changes** are `controller.is_dirty` plus a changed hero (the hero is not part of the state);
- `Filters.is_current_request(request)` is false once a newer apply has happened, so a report's background load can
  drop a response that is no longer the latest. The reports do not use it yet.

The chips still come from `describe_population()`: they need the labels, which the state does not carry.
