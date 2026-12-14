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
| **HUD table menu** (right-click the table's HUD label) | **Mark last hand** |
| **Hand Viewer** | ★ in the Flags column; context menu *Add to / Remove from favorites*, tags, note, *Mark as reviewed / to review*; favorite filter (*All*, *Favorites only*, *To review*, *Reviewed*) and tag filter (any / all); *Manage tags…* |
| **Replayer** | Folded **Review** pane under the table: favorite toggle, tags, note, Reviewed |
| **Session Viewer** | *Favorites* and *To review* columns; double-click either cell to open just those hands in the Hand Viewer |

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
Fast-fold tables and quick tag selection from the HUD are not supported yet.

### Replayer review pane

Marking and tags save immediately. The note and Reviewed status are a draft
saved with **Save**. Before you move to another hand or close the window, the
draft is saved to the hand it was typed for; if that fails you choose between
discarding it and staying on the hand. A draft is never applied to another
hand. Removing a favorite that has a note or tags asks first, because that
deletes them. A replay that is not a stored hand (for example OFC) explains why
it cannot be annotated.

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
- The portable annotation archive (a separate change, #1043) restores a note,
  tags and status only when room name, room code and hand number match exactly.
  Missing or ambiguous hands are reported as unresolved and are never guessed.

## What this is not

- Not an error detector: nothing says a hand is a mistake. A big loss, or a gap
  between results and all-in EV, is not proof of a strategic error.
- Not a replacement for AutoNotes, which describe opponents' behavior.

## Not done yet

Recent completed hands and shortcuts (#978), Research and Study Explorer
cohorts (#979), post-session smart collections (#980) and the PreflopAdvisor
handoff (#981) are separate work.

## Certification status

Automated (SQLite): import of cash and tournament hands from three rooms,
mark, tag, note, filtered list, restart, reviewed state, failed write, bad
input, tag deletion, no change to statistics.

Not yet measured or attached, so not claimed: PostgreSQL and MySQL runs of the
end-to-end scenario (the schema is covered by the existing backend integration
tests), HUD/import latency against the #680 baseline, other desktop platforms,
and screenshots of the new screens.
