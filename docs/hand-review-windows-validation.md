# Validating hand review on the Windows package (#982)

A manual run to do on the packaged `fpdb.exe` before a release: mark the last
completed hand from the HUD, find it with a filter, replay and annotate it,
restart, then lose the database and get the annotations back from a backup.
The behavior is described in [hand-review.md](hand-review.md).

The same scenario runs from source in the CI job of every operating system
(`tests/test_hand_review_certification.py`). What only this run can check is the
package itself: the HUD over a real table, the windows, the messages, Unicode in
notes, file locking and the restart of the executable.

It uses a throwaway data folder, so your real database is never opened. Close
any other fpdb and HUD first.

## 0. Get the package

Build it from `development` (Actions > CI > Run workflow, or the command below)
and unzip the `fpdb-pyinstaller-windows-x64` artifact.

```powershell
gh workflow run ci.yml --ref development
```

In PowerShell, from the unzipped folder that holds `fpdb.exe`:

```powershell
$data = "$env:TEMP\fpdb-validation"
$db = "$data\database\fpdb.db3"
.\fpdb.exe --data-dir $data
```

Write down the commit the package was built from, the Windows version and the
room you play on. Use play-money tables where the room offers them.

## 1. Mark the last hand from the HUD

1. Set up the room's hand-history folder and start auto-import.
2. Open two tables of the same room. Wait until the HUD shows on both and at
   least two hands have finished on each.
3. On table A, right-click the HUD's menu label (`fpdb menu` unless you renamed
   it) to open *HUD configuration*, then click **Mark last hand**.

| Check | Expected |
| --- | --- |
| Message | "Hand N bookmarked", shown after a short "Saving..." |
| N | the hand that had just finished on table A, not table B's |
| Click again | "Hand N was already bookmarked" |
| **Recent...** on table A | table A's hands only, newest first; picking an older one bookmarks it |
| **Recent...** on table B | table B's hands only |

4. Click **Mark last hand** on table B and note its hand number **M**.

If no HUD shows on the room (as reported in #990 for PokerStars.RO), note it
here with the room name the import shows, then mark two hands from the Hand
Viewer's context menu and carry on with step 2: the rest of the run does not
need the HUD.

## 2. Find it, tag it, note it

1. Open the Hand Viewer and choose **Favorites only**.

| Check | Expected |
| --- | --- |
| Hands listed | N and M, with ★ in Flags |
| **All hands** | every imported hand; N and M still show ★ |

2. On hand N: add the tags `Bluff catch` and `river` (context menu), then a
   note with accents and symbols, for example `héros « call » ♠ €12`.
3. On hand M: add the tag `bluff catch` (lower case).

| Check | Expected |
| --- | --- |
| *Manage tags…* | two tags: `Bluff catch` and `river` (the spellings are one tag) |
| Tag filter `Bluff catch` | N and M |
| Tag filter `river` | N only |
| **To review** | N and M |

## 3. Replay and review

1. Double-click hand N to open the Replayer, then unfold the **Review** pane.

| Check | Expected |
| --- | --- |
| Review pane | favorite ticked, the two tags, the note exactly as typed |

2. Tick **Reviewed** and click **Save**. Move to another hand with Up or Down,
   then come back.

| Check | Expected |
| --- | --- |
| Hand N | still Reviewed, note unchanged |
| The other hand | no note, nothing carried over from N |
| Hand Viewer, **Reviewed** | N only |
| Hand Viewer, **To review** | M only |

## 4. Restart

1. Close fpdb and the HUD. Check in Task Manager that no `fpdb.exe` is left.
2. Start `.\fpdb.exe --data-dir $data` again.

| Check | Expected |
| --- | --- |
| Hand Viewer, **Favorites only** | N and M |
| Hand N | both tags, the same note (accents and symbols intact), Reviewed |
| Session Viewer | the *Favorites* and *To review* columns count N and M once each (N is reviewed); a double-click on a count opens those hands |

## 5. Back up, lose the database, restore

This step borrows commands from
[sqlite-windows-validation.md](sqlite-windows-validation.md): define its
`Test-Db` function first (top of that page), with the same `$data` and `$db`.

1. **Database > Back Up Database Now**.
2. In the Hand Viewer, add one more hand to the favorites and note its number
   **K**. It is newer than the backup.
3. Close fpdb and the HUD, then set `$backup` as step 2 of that page shows.
4. Prepare `B.txt`: a hand-history file of the same room whose hands are not
   imported yet (a later session), in a folder of its own.
5. Damage the database with step 3 of that page. `Test-Db` must return **2**.
6. Start `.\fpdb.exe --data-dir $data` and import `B.txt`: the import stops
   with the checks of step 4.1 of that page. Close fpdb.
7. Restore the backup with step 5 of that page: exit code **0**.
8. Start `.\fpdb.exe --data-dir $data` and import `B.txt` again: its hands are
   stored now. Then repeat the checks of step 4 above.

| Check | Expected |
| --- | --- |
| N and M | favorites, with the tags, note and status they had at the backup |
| K | not a favorite: the restore brings back the backup, nothing newer |
| `Test-Db` after closing fpdb | **0** |

The annotation archive ([hand-review-annotations.md](hand-review-annotations.md))
has no menu in the package; the full database backup is the way to keep
annotations there.

## Report

Post the results as a comment on
[#982](https://github.com/jejellyroll-fr/fpdb-3/issues/982):

```text
Package commit:
Windows version:
Room and table type (cash / tournament, play money?):
1 HUD mark:          pass / fail / skipped (why)
2 Find, tag, note:   pass / fail
3 Replay, review:    pass / fail
4 Restart:           pass / fail
5 Backup, restore:   pass / fail
Messages or behavior that differ from this page:
```

## What has been checked so far

From source, `tests/test_hand_review_certification.py` covers steps 1 to 4 and
the backup and restore of step 5. Without a real table, the HUD's per-table
record of the last hand is given to the same code the menu calls; the damage
and the stopped import of step 5 are covered by the SQLite tests of #969, not
together with annotations.

Not checked: anything on the Windows package.

## When done

```powershell
Remove-Item -Recurse -Force $data
```
