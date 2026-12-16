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
