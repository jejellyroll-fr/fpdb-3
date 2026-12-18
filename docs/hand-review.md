# Hand review: favorites, tags, notes and status

Mark a hand while you play, find it after the session, replay and annotate it,
then keep track of what you have reviewed. This page describes what is
implemented; nothing here is a solver, a strategy checker or an automatic hand
selector. Tracking epic: [#973](https://github.com/jejellyroll-fr/fpdb-3/issues/973).

## What an annotation is

A **favorite** is one row per stored hand with:

- a private **note** (free text, Unicode);
- a **review status**, *To review* or *Reviewed*, independent of the tags: a
  reviewed hand stays a favorite;
- any number of **tags** you define (case and spacing insensitive: `Bluff`,
  `bluff ` and `BLUFF` are one tag). A favorite without a tag is valid.

Annotations live in their own tables (`HandBookmarks`, `HandTags`,
`HandBookmarkTags`). They are **not** player notes and **not** AutoNotes, and
they never touch a hand, a statistic or a HUD cache row: marking, tagging or
reviewing a hand changes no number in any report. This is checked by
`tests/test_hand_review_certification.py`.

Notes are private. They are written only to your database and to an explicit
annotation archive you create yourself; hand sharing does not include them.

## Where to use it

| Where | What you can do |
| --- | --- |
| **HUD table menu** (right-click the table's HUD label) | **Mark last hand**; **Recent...** to pick one of that table's last 20 hands |
| **Hand Viewer** | ★ in the Flags column; context menu *Add to / Remove from favorites*, tags, note, *Mark as reviewed / to review*; the same actions on *Selected hands (N)* or *All matching results (M)*; favorite filter (*All*, *Favorites only*, *To review*, *Reviewed*) and tag filter (any / all); *Manage tags…*; export of selected favorites for [PreflopAdvisor](hand-review-solver.md) |
| **Replayer** | Folded **Review** pane under the table: favorite toggle, tags, note, Reviewed |
| **Session Viewer** | *Favorites* and *To review* columns; double-click either cell to open just those hands in the Hand Viewer |
| **Research** | *Manual review* filters: favorite, review status, any or all of some tags |

### Mark last hand (HUD)

"Last hand" means the **last completed hand the HUD has applied for that
table**, read at the moment you click. It is fixed at the click: if the next
hand arrives while the write is queued, the hand you clicked on is the one
marked. It never uses another table's hand or a global "latest hand". The write
runs on its own database connection, and success is shown only once it is
committed.

Messages you may see: *bookmarked*, *already bookmarked* (marking twice is
safe), *No completed hand to bookmark yet*, *That hand is not in the database
(yet)*, or *Could not bookmark the hand; nothing was saved*. A hand that is not
stored never gets a bookmark.

The control reads nothing from the poker client and interacts with no room
software. Rooms are listed in `hud_room_policy.NO_LIVE_BOOKMARK`; a room added
there shows the button disabled with the reason. The list is empty today.
Review of the room rules is in [hud-room-compatibility.md](hud-room-compatibility.md).
**Recent...** lists only that table's own completed hands, newest first, and
each entry is bound to its hand when the menu opens: a hand that arrives while
the menu is open cannot change what a click marks. Fast-fold tables are not
recorded, and quick tag selection from the HUD is not supported yet.

### Several hands at once (Hand Viewer)

The context menu's *Selected hands (N)* and *All matching results (M)* add or
remove favorites, add or remove a tag (adding a tag also makes the hand a
favorite) and set the review status. The list of hands is taken when you pick
the action. Each hand is its own transaction: cancelling or a failure keeps
what was already saved, and the report separates updated, unchanged, failed and
not attempted hands. Removing favorites, acting on all matching results, and
batches over 200 hands ask first.

### Replayer review icons

Four small icons sit at the right of the street buttons: the star (favorite), the
tags, the note and the reviewed tick. Hover one to read what it holds or does. The
tag icon opens the tag list, where **New tag** creates a tag and puts it on the hand.
The star, the tags and the tick save immediately; the note is saved when you leave its
small editor. If that fails, a warning icon says why, the note is kept, and before you
move to another hand or close the window you choose between discarding it and staying
on the hand. A note is never applied to another hand. Playback waits while the list or
the note is open. Removing a favorite that has a note or tags asks first, because that
deletes them. A replay that is not a stored hand (for example OFC) leaves the icons
disabled, and their tooltips say why.

### Session counts

Counts use the exact hand ids of each session, after your hero, site and date
filters. A hand counts once however many tags it has. *To review* counts
favorites whose status is To review.

## Cash, tournaments and rooms

Favorites follow the stored hand (its internal id), so cash and tournament
hands in any imported variant work the same. A bookmark also records the room
and the room's hand number, because room numbers are not unique across rooms;
the same number in two rooms is two different hands.

## Backup, restore and re-import

- A **full database backup** includes annotations.
- Annotations are **local to the fpdb database profile**; there is no sync.
- Re-importing history does not delete annotations. Rebuilding a database from
  scratch does, unless you exported them first.
- The portable [annotation archive](hand-review-annotations.md) restores a
  note, tags and status only when room name, room code and hand number match
  exactly. Missing or ambiguous hands are reported as unresolved and are never
  guessed; an annotation that differs from the one already there is reported
  as a conflict, never overwritten. It has no menu yet: it is a Python call,
  so on the packaged Windows build use a full database backup instead.

## What this is not

- Not an error detector: nothing says a hand is a mistake. A big loss, or a gap
  between results and all-in EV, is not proof of a strategic error.
- Not a replacement for AutoNotes, which describe opponents' behavior.
- [Review collections](hand-review-collections.md) (big pot, big loss, EV gap)
  are candidates picked by a stated rule after the session, kept apart from the
  favorites you chose yourself.

## Not done yet

- Configurable keyboard shortcuts for *Mark last hand* and quick tags (#978).
- Marking or reviewing the source hands of a Study Explorer or Research result
  from there, and tag pickers in the Research selectors (#979).
- A menu for the annotation archive.

## Certification status

Automated, on SQLite, by `tests/test_hand_review_certification.py`, which runs
in the CI job of every operating system (Linux, macOS, Windows) from source:

- cash and tournament hands from three rooms in one database;
- *Mark last hand* as the table menu does it: the hand is the clicked table's,
  read at the click, and stays that hand when the next one arrives before the
  write; marking twice is safe; a table with no hand yet says so;
- tags, a Unicode note and the review status, then the Hand Viewer's own query
  with its favorite and tag filters;
- a restart (the database closed and reopened) keeps all of it; session counts
  count each hand once;
- a failed write keeps the earlier annotations; bad ids and statuses are
  refused; deleting a tag keeps the hand and its note;
- an archive exported, the database rebuilt from the histories, the archive
  restored: exact matches come back, a hand that was not re-imported is
  reported as unresolved, and a second restore changes nothing;
- a full database backup restored over a later database (the #969 recovery
  path) brings back the annotations made before the backup, and drops the
  later one;
- every step compares every row of Hands, HandsPlayers, HandsActions, HudCache,
  Players, Tourneys and TourneysPlayers: annotating changes none of them.

To check by hand on the packaged build before a release:
[hand-review-windows-validation.md](hand-review-windows-validation.md).

Not yet measured or attached, so not claimed: PostgreSQL and MySQL runs of the
end-to-end scenario (the schema is covered by the existing backend integration
tests), HUD/import latency against the #680 baseline, a run on the packaged
builds, and screenshots of the new screens.
