# Hand-review annotations

Favorites, notes, review status and tags belong to the fpdb database profile.
They are separate from player notes, auto-notes, hand records and HUD caches.
They are local data: fpdb does not synchronize these annotations between
database profiles or computers. A full database backup includes them.

## Export an annotation archive

The Qt-free repository API can write a versioned UTF-8 JSON archive. It refuses
to replace an existing file unless `overwrite=True` is passed explicitly.
The archive contains tags and annotations, but no hand histories or hand or
bookmark row ids. The source site id is retained for diagnostics only.

```python
from fpdb_3_legacy.hand_bookmark_archive import export_archive_file
from fpdb_3_legacy.hand_bookmarks import HandBookmarkRepository

# `database` is an open fpdb Database for the profile being backed up.
repository = HandBookmarkRepository(database)
export_archive_file(repository, "hand-review.json")
```

Keep the archive with the backup of the matching hand-history database. It also
contains annotations whose original hand is now missing, so a failed hand repair
does not silently erase the note.

## Restore

Import the histories into the destination database first, then restore the
archive:

```python
from fpdb_3_legacy.hand_bookmark_archive import restore_archive_file

result = restore_archive_file(repository, "hand-review.json")
print(result)
```

A record is matched only when the room name, room code and room hand number all
match exactly. The source database's site id is included for diagnostics but is
not used as a cross-database shortcut. Missing or ambiguous matches appear in
`result.unresolved`; keep the archive and retry after correcting the database
contents. fpdb never guesses a match from a hand number alone.

Existing annotations are never overwritten. An identical record is counted in
`result.unchanged`; a different note, status or tag assignment appears in
`result.conflicts`. Tag colours, descriptions, icons and pins are not overwritten
either. All accepted tag and bookmark writes commit together, or roll back
together.

## Tags: the catalogue, and who owns a definition

A tag is a manual label a person puts on their own hands. It is never a verdict:
nothing in fpdb derives one from a result, an EV difference or a solver, and a
favorite with no tag at all is a complete annotation. Tags are independent of
`Favorite` and `Reviewed`.

A tag has an *ownership scope*. `origin` is `preset` for the catalogue fpdb
offers, `user` for everything written by hand. A preset is identified by its
`presetKey` -- a stable key that is never translated and never displayed -- so
renaming a preset, or running fpdb in another language, leaves every assignment
and every saved filter pointing at the same tag. `iconKey` is one of a bounded set
of semantic icon ids (`tag` is the generic fallback, also used for a key this
build does not know); `sortOrder` gives the catalogue a stable display order;
`pinned` marks a tag for quick actions.

The default catalogue is offered, never imposed:

| key | default name | icon | accent |
| --- | --- | --- | --- |
| `questionable` | Questionable | circle-question | `#d97706` |
| `mistake` | Mistake | warning | `#dc2626` |
| `well_played` | Well played | thumbs-up | `#16a34a` |
| `study` | Study | book-open | `#2563eb` |
| `bluff` | Bluff | lightning | `#7c3aed` |
| `discuss` | Discuss | speech-bubble | `#0891b2` |

`HandBookmarkRepository.ensure_default_tag_presets()` runs on every connection,
through the database migration pass, and is idempotent:

* it creates only the preset keys that are absent, so a new database is born with
  the catalogue and an older one gains it without losing a tag;
* it never touches a preset that already exists -- a renamed, recoloured,
  re-iconed or re-pinned one keeps exactly what the person gave it;
* it never brings back a preset that was hidden or removed. Removing a preset
  hides its row and deletes its assignments, so its id is not recycled and no
  other tag can take its name; the row and the name stay reserved;
* it never takes over a name a person's own tag already holds. The tag is
  reported as a collision and nothing is created. The three answers left to the
  person are `adopt_preset()` (recognise their tag as the preset, keeping its
  name, colour and description), `rename_tag()` (free the name so the preset is
  created on the next pass), or leaving it alone. fpdb never assumes a tag it did
  not create is a system tag.

`reset_tag_presets()` is the explicit counterpart: on request, it makes hidden
presets visible again and creates the missing ones. It still changes nothing
else, and still reports a name collision rather than overwriting.

Tag names are unique after NFKC case-folding, so `Bluff`, `bluff` and `BLUFF `
are one tag. Colours must be `#rrggbb`. Editing a tag's colour, description, icon
or pin never changes its id, its assignments or a saved filter that names it.

## Marking a hand: one picker, three surfaces

The Replayer's review icons, the Hand Viewer's *Edit tags…* dialog and the Hand
Viewer's tag filter are the same widget, so a tag looks and behaves the same
everywhere (`fpdb_3_legacy/tag_widgets.py`, on the words of
`fpdb_3_legacy/tag_presentation.py`):

* a tag is recognised by its **name** and its **semantic icon** (`tag`,
  `circle-question`, `warning`, `thumbs-up`, `book-open`, `lightning`,
  `speech-bubble`), drawn by fpdb itself from a bounded key -- no emoji font, no
  system glyph and no third-party artwork;
* its **accent** only reinforces them. A tag without one borrows the theme's
  accent, and an accent too pale or too dark for the surface it is drawn on keeps
  its hue and moves towards black or white until it reads. Colour is never the
  only meaning: the name and the icon carry it, and a screen reader is given the
  name, the icon's own word and the full selection;
* the catalogue lists the tags fpdb offers first (*Default tags*), then the ones
  written by hand (*Your tags*), each in its stored order, and the search narrows
  them by name, group or description. The search takes what is typed literally,
  so a dot or a star in a tag name matches itself.

In the Replayer the review is **four small icons** at the end of the street
buttons' row -- favorite, tags, note, reviewed -- and takes no height from the
table. The tag icon draws the tags the hand carries, up to three and the rest as
`+N`. The note icon is a blank page without a note and a ruled one with a note; it
opens a small editor over the window, and its tooltip never shows the note. A hand
that is not stored leaves the icons disabled, with the reason in their tooltips,
and a change that could not be saved shows a warning icon that says why.

Every assigning picker offers **New tag**: the name typed there is created and put
on the hand, or on every hand selected in the Hand Viewer, in one action. A list
opens under its control, or above it when the screen has no room below.

Assignment and filtering are two variants of the picker and never mix. **Assign**
adds or removes the one tag that was toggled: it never replaces a mixed
selection wholesale. **Filter** is the Hand Viewer's tag filter, with the
Any/All choice and an explicit *Clear tags* that the filter sidebar offers too.

Tags are saved as they are applied -- there is no OK button and no modal
round-trip in the Replayer -- and so are the favorite and the Reviewed status. The
note is saved when its editor closes, by **Save**, Escape or a click outside; when
that fails it stays a draft, marked by a dot on its icon, and is tried again before
another hand replaces this one. A tag link lives in a bookmark, so tagging a stored hand that is
not a favorite yet **makes it a favorite**; the star fills at once rather than
fpdb asking first. *Clear tags* removes the tag links and keeps the
favorite, its note and its status, and deleting a tag *definition* from the
manager is a different action: it unlinks the tag from every hand, names the
effect in its confirmation, and leaves the hands, their notes and their other
tags intact.

Because a toggle applies to the hand the list was opened for, an open list holds
autoplay: playback pauses when the list opens and resumes when the last hold
ends, so no hand is swapped underneath a pending toggle. The catalogue dialog
the list opens nests inside that same hold, and only the last one to close
releases it. Every way of taking the list away ends the hold -- closing it,
Escape, a click outside, or another hand reaching the Replayer, which closes the
list first. The note editor holds playback in the same way. In the Hand Viewer the
list keeps the hands it was opened on, and a reload that a tag asks for -- a review
filter is on -- waits until the list closes, so several tags fit in one opening. The *Edit tags…* dialog reports what it saved on every close path,
the title bar's X included, so a hand that no longer matches the tag filter
leaves the population as soon as its tags change.

Every state is reachable from the keyboard: the search field, Down to the list,
Space to apply or remove the current tag, and Escape to clear the search before
it closes the list. What the closed control says is the vocabulary the filter
sidebar already uses: the value in the button (`Tags: None`, `Tags: Bluff`,
`Tags: 2 selected`), every value in the tooltip and the accessible description,
and the criterion with its value as the accessible name (`Tags of this hand: 2
selected`). A compact row keeps one line: it spells out its first tags and folds
the rest as `+N`, with the whole list in its tooltip.

## The Annotations column

The cash Hand Viewer shows what a hand *carries* in one compact column next to
the factual **Flags** column (`fpdb_3_legacy/annotation_cell.py`): the favorite
star, up to three tag icons with the rest folded as `+N`, a note-presence mark and
a tick for a reviewed hand. Flags keeps the facts fpdb observed -- AI, SD, RIT,
CO$, Bomb, 2xB -- so a reader can tell a program's observation from their own
annotation. The column is visible by default, hides and reorders like the others,
and its width and order are remembered with the rest of the layout.

The star is shown in exactly one place: in this column while it is visible, and in
the Flags cell when it is hidden, which is what a layout saved before this column
existed expects. The cell draws everything and says everything: its accessible
name and its tooltip name the favorite mark, **every** tag the hand carries -- the
folded ones too -- whether it holds a note and where it is in the review. The note
itself is never read by the query behind the column; it reports presence only, so
it cannot reach a cell, a tooltip or a copy.

A page of annotations is read in two statements whatever number of rows it holds:
the bookmark rows of the hands' id span, then the tag rows of the bookmark ids
found (`HandBookmarkRepository.annotations_for_hand_ids`). Nothing is queried per
row and nothing is queried while painting. A copy, a CSV or a TSV carries the
favorite mark and nothing else, so a tag name or a private note never leaves
through a default export.

Tagging works from the row: select one or several hands, then open the same tag
picker of #1083 in the toolbar or from the context menu, which anchors it at the
hand the menu was opened on. An explicit multi-row selection is tagged in one
action, and a hand that carries a tag in every selected row is the only one shown
as set. A review edit -- a tag assignment, a note, a review status, a favorite
removal -- repaints the rows it touched and nothing else, while a change to the tag
catalogue re-reads the page. Both honour the applied filters, and a page read
started before an edit is dropped rather than applied: `AnnotationGeneration`
marks the hand the edit updated, so what the row shows is never what the database
held a moment ago.

## One review filter, and how it is applied

The four questions a reader asks of their review are four buttons, never a second
selector to keep in step with the first: **All hands**, **Favorites**, **To
review** and **Reviewed** (`fpdb_3_legacy/hand_review_filter.py`, presented by
`review_filter_bar.py`). They are exclusive, they say *Review:* beside themselves,
and they carry their own name and description, so they cannot be confused with the
splash-pot selector that sits in the same row. Everything but **All hands** means
favorite hands: a review is a reason to keep a hand.

The tags narrow inside the state. Choosing **To review** and then a tag asks for the
favorite hands waiting for review that carry that tag; ANY matches a hand carrying
one of the selected tags, ALL a hand carrying every one of them. What each state and
tag asks the database for is the filter's own value
(`ReviewFilter.bookmark_values`), which `build_bookmark_clauses` turns into the
`WHERE` of the population query: the ids are read as a whole and paged afterwards,
so the population is what the query describes rather than what one page happened to
hold.

Choosing tags is editing a draft. Ticking four tags in the picker's list reads
nothing; the closed control's summary says what the draft holds, and the population
is read once, when the list closes, for the filter that was applied (#951). A state
is a single choice and applies at once, clearing the tags applies at once -- it is
its own button, not a tick in a list still being edited -- and a tag deleted from the
catalogue leaves both the draft and the applied filter, with the population read
again for what is left. A filter that silently widened while its rows stayed
narrowed is the failure this rule exists to prevent.

Both hand viewers hold these components. The tournament viewer
(`GuiTourHandViewer.py`) has the same Annotations column -- with the star always in
it, since a tournament hand has no Flags column to carry one -- the same review bar
and the same tag pickers, and its own query narrowed by the same
`build_bookmark_clauses` before it builds a row. The actions a reader can take on a
hand live once, in `hand_annotation_actions.py`: tag it, write its note, mark it
reviewed, favorite it and the menu that offers all four, used by both viewers.
Double-clicking a row, or clicking the chip graph, replays the hands in the order
the table shows, so sorting the table sorts the replayer's Up and Down with it.

## Archive layouts

Layout 2 adds the catalogue metadata of a tag -- icon, preset identity, order and
pin -- to the tag definitions it exports. Layout 1 archives are still imported,
explicitly: their tags carry no catalogue metadata, so each is read as a tag its
author wrote, with the generic icon and no position, never as a preset.

A restored tag is matched to a local one by its preset key first and by its
normalized name second, so restoring a catalogue into a database running another
language lands on the same presets instead of duplicating them under a second
name. A saved filter names a tag id and is never remapped to another tag.
Hidden tags are left out of an archive: they are the presets this database
removed, and carrying them would bring them back into the database the archive is
restored into.
