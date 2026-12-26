# Filters

The filter sidebar on the left of the statistics, graph, session and hand screens
([#951](https://github.com/jejellyroll-fr/fpdb-3/issues/951)). It chooses **which hands or tournaments a
screen reads**; the screen itself decides what to show about them.

Screens that use it: Cash Player Stats, Tournament Player Stats, Graph Viewer, Tournament Graph Viewer,
Session Viewer, Hand Viewer, Tournament Hand Viewer and the Opponents report.

## The basics

- **Nothing is read while you edit.** Changing a filter only changes the sidebar. The screen loads when you press
  its button at the bottom (**Refresh Stats**, **Refresh Graph**, **Load Hands**, **Refresh**...). That button and
  **Reset filters** stay in view under the filters, however long the list is.
- A note **Changes not applied: Games, Period** appears above the results when the sidebar no longer matches
  what is shown, naming the filters that are waiting.
- **Reset filters** puts every filter back to "everything"; the hero stays. It does not load anything.
- Only the filters that make sense for the screen are shown. A cash screen has stakes and no buy-ins; a
  tournament screen has buy-ins and no cash stakes.

When the sidebar is narrow or text is enlarged, action buttons can stack and their captions can wrap onto
multiple lines. This also applies to longer translated captions. The buttons retain their full accessible names
and remain available by keyboard. The Session Viewer summary wraps to the results width as well.
The Min # Hands label and field can move onto separate lines when space is limited.

## Choosing several values

Games, currencies, stakes, buy-ins and the other long lists use one compact selector, with the criterion's
name in the column to its left. The closed button says what is chosen -- **All**, **None**, the one value's
name, or **N selected** -- and it ends in a small arrow, because it is a list that opens and not a value
printed on the sidebar.

Click it (or press Space or Enter while it has the keyboard) to open a list with a search box:

- Type to narrow the list. The search looks at the value and its group (a currency, a betting structure),
  and **takes what you type literally**: `$5.50 ($5.00 + $0.50)` is found by `($5.00`, and `.*` matches
  nothing rather than any value.
- **Down** from the search box goes to the first value; tick or untick with Space; **Esc** takes the search
  back first and closes the list on the second press. Reopening the list never keeps an old search.
- **Select all** and **Clear all** act on every value. **Select visible** and **Clear visible** act only on the
  values the search currently shows, so a bulk action never touches rows you cannot see. Hover either pair to
  read which list it means.
- The button's hover and focus states are drawn by the theme; the value shortens with an ellipsis in a narrow
  column or at a larger text size, and the whole list stays in the tooltip and in the accessible name.

What the three states mean:

| Shown | Meaning |
| --- | --- |
| **All** | No restriction. Values that appear after a later import are included. |
| **N selected** / one name | Exactly those values. A later import does not add new ones. |
| **None** | Nothing matches: the report will be empty. It is never read as "All". |

A screen reader announces the criterion and its value together (**Games: 2 selected**) and reads the values
themselves as the description, so which of the four states it is in never depends on a count alone.

Stakes read like `NL2 (BB 0.02)`, grouped by betting structure (No Limit, Pot Limit, Fixed Limit...) and sorted by
big blind. Buy-ins show their total and, when there is a fee, the split (`$5.50 ($5.00 + $0.50)`); they are grouped
by currency and sorted by amount, so the same amount in two currencies is never merged. A tournament whose buy-in was
never read is listed as **Unknown buy-in**, which is not the same as a **Freeroll** (a buy-in of zero).

If a value you selected is no longer in the database, it drops out of the list and the selection is **not**
widened to All.

## Period

**All history**, **Today**, **Last 7 days**, **This month**, **This year** or **Custom** (two dates and a
calendar). Days start at the *day start* hour of your configuration, so "Today" at 02:00 may still be yesterday's
session. The "All history" bounds are not shown as dates.

## What is applied: the chips

Above the results, a chip names each filter that narrows what is loaded: `Games: Omaha`, `Currency: Euro`,
`Stakes: 12 selected`, `Period: Last 7 days`. A filter left at "everything" has no chip.

- Chips describe the **last load**, not your unapplied edits. They stay visible when the sidebar scrolls.
- Click a chip's **×** to put that filter back to "everything" and reload at once.
- The hero is shown as a chip but cannot be removed there.
- Hover a chip for the full list of values behind a count.

## Changes not applied

When the sidebar no longer matches what the results show, the bar says so and **names the criteria that are
waiting**: **Changes not applied: Games, Period**. The names follow the order of the sidebar. This is the line to
read when the sidebar is hidden -- hiding it folds the filters away, not that line, and the chips stay with it.
The flag is cleared by the report's own button, not by an edit that looks like it undid the last one: a load that
failed or is still running leaves the previous results on screen, and an edit is then still an edit.

## Presets

A preset is a named set of filters you can come back to, for example *My PLO grind* (PLO, EUR, 6-max, this
month). The selector sits at the top of the sidebar and holds two lists:

- **Built-in**: the presets fpdb ships with (see [below](#presets-fpdb-ships-with)). They are the same on every
  installation and are not saved anywhere.
- **My presets**: the ones you saved, in this database.

The **⋯** button next to the selector offers:

- **Save current filters as...** (asks before replacing a preset of the same name),
- **Save as a custom copy...** (only on a built-in preset),
- **Update with current filters**, **Preview...**, **Detach from preset**, **Rename...**, **Duplicate**,
  **Delete**.

**Choosing a preset**, and **Preview...**, both say what that preset would do *before* anything is loaded: the
notice under the selector gives one line -- **Will apply: Games, Period**, **Already as saved: Currency**,
**Not available in this report: Number of players**, **N saved values are no longer offered** -- and **Show
details** unfolds the criterion-by-criterion list. A preset that only half applies therefore says so first;
this is how a preset holding a seat range reads on the Graph Viewer, which has no seats control. Choosing sets
the sidebar and **loads nothing**: check it, then press the screen's button.

**No preset**, and **Detach from preset**, are not the same as **Reset filters**. Detaching only forgets which
preset the sidebar came from: every filter stays exactly where it is. **Reset filters**, under the sidebar, puts
the filters themselves back to "everything" (and still leaves the hero alone). Neither of them loads anything.

What a preset keeps:

- the games, currencies, stakes, buy-ins, sites, positions, tournament type, category and limit, tournament
  format, number of players and period;
- **a period such as Last 7 days stays relative**: next month it means the last 7 days of next month. Only a Custom
  period keeps its two dates;
- it does **not** keep the hero (it depends on the profile), the grouping and graph options, or a population
  another screen handed to this one.

Presets are for **cash or tournament screens** (the kind they were saved on), and for **the database** they were
saved in. A preset only appears on screens that read its kind. Filters a preset does not mention are left as they
are.

**Update with current filters**, and saving over a preset of the same name, write only the filters the screen shows.
A preset saved on Ring Player Stats with *2 to 6 players*, updated from the graph viewer (which has no Seats
control), keeps that range: the sidebar then says which criteria it kept as saved. Setting a filter on screen
changes it, an All or None included; a value this database no longer offers keeps its place until a screen that
shows it removes it.

Presets are stored with the rest of your settings in `HUD_config.xml` (attribute `filter_presets` of `<general>`).
If the file holds presets written by a newer fpdb, or presets that cannot be read, fpdb leaves them untouched and
refuses to save over them. A settings file it cannot write leaves the presets as they were, and it says so.

## Presets fpdb ships with

These are starting points, so a new database does not open on an empty list. They are read-only: fpdb never
writes them to your settings, never updates them and never recreates them, so deleting one of your own presets
or restarting fpdb leaves the list exactly as it was. **Save as a custom copy...** is how one becomes yours: the
copy is written under a name you choose, and from then on **Update**, **Rename**, **Duplicate** and **Delete**
apply to the copy. A name already in use is refused rather than replaced.

| Built-in | Sets | Shown on |
| --- | --- | --- |
| **Today** | Period: Today | every screen with a period |
| **Last 7 days** | Period: Last 7 days | every screen with a period |
| **This month** | Period: This month | every screen with a period |
| **No Limit Hold'em** | Games: Hold'em · Stakes: every no limit stake in the database | cash screens |
| **Pot Limit Omaha** | Games: Omaha High · Stakes: every pot limit stake in the database | cash screens |
| **Knockouts this month** | Format: Knockouts only · Period: This month | tournament screens with a format control |

What they select is read from **your** database at the moment you choose them, never baked into the list:

- A stake belongs to one database: `2nl` is a big blind of 0.02 at no limit *here*. The catalogue therefore
  names a betting structure (no limit, pot limit) and the preset selects the stakes you actually have.
- **Six-plus (short deck) Hold'em is not Hold'em here.** The rooms store it under a category of its own
  (`ShortDeck`, `6+ Hold'em`, `Six Plus Hold'em`...), so *No Limit Hold'em* leaves it out: a database holding
  both keeps them apart.
- A period is a name, so **Last 7 days** means the last seven days whenever you use it, counted from your
  configured *day start* hour: at 02:00 with a 04:00 day start, **Today** is still yesterday's session.
- The hero is not part of a preset (it belongs to the profile), and neither is the database.

**A preset that cannot apply to what you have is not offered.** Take a database holding NL2 (BB 0.02) and PLO at
the same blinds, and nothing else: **No Limit Hold'em** selects `holdem` at `2nl`, and **Pot Limit Omaha** selects
`omahahi` at `2pl`. Add a fixed limit stake and nothing changes; remove every no limit stake and **No Limit
Hold'em** leaves the list, rather than being offered as *all stakes*. A preset is never widened to "everything"
to make it apply: a selection whose values are all gone is **None**, never **All**. The same rule holds inside
one choice: choosing a preset that names a field this screen has no control for (a stake on a screen with no
Stakes control) still says **Not available in this report: Stakes** *before* it is applied, and applies the rest.

Mixed games are deliberately absent: fpdb does not hold metadata that reliably tells a mixed-game table from a
Hold'em one, and it does not guess from names (see [Cash and tournaments](#cash-and-tournaments)). The same
reason keeps "MTT" and "SNG" out of the list.

## Hiding the sidebar

To give the results the whole width, **double-click the divider** between the sidebar and the results, or press
**Hide filters** at the left of the applied-filter bar (the same button shows them again). Dragging the divider all
the way to the left does the same. The chips and the **Changes not applied** line stay visible while the sidebar is
hidden, so you can still read what is applied, what is waiting, and remove a chip. The width and the hidden state are
remembered, and shared by every report.

On half a screen you can also keep the filters open in the two hand viewers: they start with the stakes, the
position, the cards and the net result (after the date, for cash hands), and the other columns follow. Drag a header
to change the order. The order you choose is kept, and **Reset columns**, in the menu of the header, brings this one
back.

## Density

**View > Filter density** sets how much room the sidebar takes: **Compact** (default), **Standard** or
**Comfortable**. It only changes spacing and control heights, not colors, and applies to open screens at once.
It is separate from **View > Text size** and from the theme.

## Cash and tournaments

Cash screens filter by stakes (betting structure and big blind); tournament screens by buy-in (with its
currency), category, limit type and, on the tournament statistics and graph, **Format**:

- **All tournaments**, **Knockouts only** or **Freezeouts only**. A tournament whose knockout flag was never read
  counts as a freezeout, as it always has.

fpdb does **not** offer "MTT" or "SNG" filters: it does not hold reliable metadata to tell a scheduled
tournament from a sit & go, or a single-table from a multi-table one (a multi-table sit & go exists), and it does
not guess from names. Those will come when the data does.

## Known limits

- The period presets are the ones listed above (no "Last 30 days" yet), and the built-in list uses those names.
- Stake labels give the big blind only (`NL2 (BB 0.02)`): the stakes query does not read the small blind or the
  currency, so `€0.01/€0.02` cannot be shown yet.
- Research screens and the Results Calendar have their own controls and do not use this sidebar.

For how it is built, see [filter-model.md](filter-model.md).
