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
`result.conflicts`. Tag colors and descriptions are not overwritten either.
All accepted tag and bookmark writes commit together, or roll back together.
