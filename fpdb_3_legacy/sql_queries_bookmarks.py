"""Statements of the hand bookmark repository (#973, #974, #1082).

A bookmark is *live* while the hand stored under its ``handId`` is still the hand
it was made on (same room and room hand number). Hand ids are reused when a repair
deletes the newest hands, so every read and write of a bookmark by hand goes through
the live test; a bookmark that fails it is an orphan, reported and never relinked.

A tag row is read whole, in one fixed column order that
:func:`fpdb_3_legacy.hand_bookmarks._tag_from_row` unpacks: the catalogue columns
of #1082 are part of every read, so no caller can see a tag without its icon,
preset identity, order, pin or hidden flag. Each statement spells that list out
in full rather than sharing a fragment: a query is never assembled from parts,
which keeps every statement a literal a reviewer can read on its own.
"""

from __future__ import annotations


def bookmark_queries() -> dict[str, str]:
    """Return every statement the repository runs, with ``%s`` placeholders."""
    return {
        "bookmark_hand_identity": """SELECT h.id, g.siteId, h.siteHandNo
            FROM Hands h INNER JOIN Gametypes g ON (g.id = h.gametypeId) WHERE h.id = %s""",
        "bookmark_find_live_id": """SELECT b.id FROM HandBookmarks b
            WHERE b.handId = %s AND EXISTS (SELECT 1 FROM Hands h INNER JOIN Gametypes g ON (g.id = h.gametypeId)
                WHERE h.id = b.handId AND g.siteId = b.siteId AND h.siteHandNo = b.siteHandNo)""",
        "bookmark_find_any_id": "SELECT b.id FROM HandBookmarks b WHERE b.handId = %s",
        "bookmark_insert": """INSERT INTO HandBookmarks (handId, siteId, siteHandNo, note, reviewStatus, source)
            VALUES (%s, %s, %s, %s, %s, %s)""",
        "bookmark_delete_links": "DELETE FROM HandBookmarkTags WHERE bookmarkId = %s",
        "bookmark_delete": "DELETE FROM HandBookmarks WHERE id = %s",
        "bookmark_select_one": """SELECT b.id, b.handId, b.siteId, b.siteHandNo, b.note, b.reviewStatus, b.source,
                   b.createdTs, b.updatedTs
            FROM HandBookmarks b WHERE b.handId = %s AND EXISTS (SELECT 1 FROM Hands h INNER JOIN Gametypes g ON (g.id = h.gametypeId)
                WHERE h.id = b.handId AND g.siteId = b.siteId AND h.siteHandNo = b.siteHandNo)""",
        "bookmark_select_live": """SELECT b.id, b.handId, b.siteId, b.siteHandNo, b.note, b.reviewStatus, b.source,
                   b.createdTs, b.updatedTs
            FROM HandBookmarks b WHERE
            EXISTS (SELECT 1 FROM Hands h INNER JOIN Gametypes g ON (g.id = h.gametypeId)
                WHERE h.id = b.handId AND g.siteId = b.siteId AND h.siteHandNo = b.siteHandNo) ORDER BY b.id""",
        "bookmark_select_live_by_status": """SELECT b.id, b.handId, b.siteId, b.siteHandNo, b.note, b.reviewStatus,
                   b.source, b.createdTs, b.updatedTs
            FROM HandBookmarks b WHERE b.reviewStatus = %s
            AND EXISTS (SELECT 1 FROM Hands h INNER JOIN Gametypes g ON (g.id = h.gametypeId)
                WHERE h.id = b.handId AND g.siteId = b.siteId AND h.siteHandNo = b.siteHandNo) ORDER BY b.id""",
        "bookmark_select_orphans": """SELECT b.id, b.handId, b.siteId, b.siteHandNo, b.note, b.reviewStatus,
                   b.source, b.createdTs, b.updatedTs
            FROM HandBookmarks b WHERE NOT
            EXISTS (SELECT 1 FROM Hands h INNER JOIN Gametypes g ON (g.id = h.gametypeId)
                WHERE h.id = b.handId AND g.siteId = b.siteId AND h.siteHandNo = b.siteHandNo) ORDER BY b.id""",
        "bookmark_export_all": """SELECT b.id, b.handId, b.siteId, b.siteHandNo, b.note, b.reviewStatus,
                   b.source, b.createdTs, b.updatedTs, s.name, s.code
            FROM HandBookmarks b LEFT JOIN Sites s ON s.id = b.siteId ORDER BY b.id""",
        "bookmark_export_hand_identity": """SELECT h.id, g.siteId FROM Hands h
            INNER JOIN Gametypes g ON g.id = h.gametypeId
            INNER JOIN Sites s ON s.id = g.siteId
            WHERE s.name = %s AND s.code = %s AND h.siteHandNo = %s
            ORDER BY h.id""",
        "bookmark_select_by_id": """SELECT b.id, b.handId, b.siteId, b.siteHandNo, b.note,
                   b.reviewStatus, b.source, b.createdTs, b.updatedTs
            FROM HandBookmarks b WHERE b.id = %s""",
        "bookmark_marked_in_range": """SELECT b.handId FROM HandBookmarks b
            WHERE b.handId BETWEEN %s AND %s AND EXISTS (SELECT 1 FROM Hands h INNER JOIN Gametypes g ON (g.id = h.gametypeId)
                WHERE h.id = b.handId AND g.siteId = b.siteId AND h.siteHandNo = b.siteHandNo)""",
        "bookmark_tags_of_one": """SELECT t.name FROM HandBookmarkTags bt
            INNER JOIN HandTags t ON (t.id = bt.tagId) WHERE bt.bookmarkId = %s ORDER BY t.nameKey""",
        "bookmark_tag_ids_of_one": "SELECT tagId FROM HandBookmarkTags WHERE bookmarkId = %s",
        "bookmark_tags_of_all": """SELECT bt.bookmarkId, t.name FROM HandBookmarkTags bt
            INNER JOIN HandTags t ON (t.id = bt.tagId) ORDER BY t.nameKey""",
        "bookmark_set_note": "UPDATE HandBookmarks SET note = %s, updatedTs = CURRENT_TIMESTAMP WHERE id = %s",
        "bookmark_set_note_if_unchanged": """UPDATE HandBookmarks SET note = %s, updatedTs = CURRENT_TIMESTAMP
            WHERE id = %s AND COALESCE(note, '') = %s""",
        "bookmark_set_status": """UPDATE HandBookmarks SET reviewStatus = %s, updatedTs = CURRENT_TIMESTAMP
            WHERE id = %s""",
        "bookmark_set_note_and_status": """UPDATE HandBookmarks SET note = %s, reviewStatus = %s,
                   updatedTs = CURRENT_TIMESTAMP WHERE id = %s""",
        "bookmark_is_orphan": """SELECT b.id FROM HandBookmarks b WHERE b.id = %s AND NOT
            EXISTS (SELECT 1 FROM Hands h INNER JOIN Gametypes g ON (g.id = h.gametypeId)
                WHERE h.id = b.handId AND g.siteId = b.siteId AND h.siteHandNo = b.siteHandNo)""",
        # Exact ids avoid reading bookmarks between sparse page rows. The list marker is
        # expanded to bound placeholders by HandBookmarkRepository._run (#1341).
        "bookmark_ids_for_hand_ids": """SELECT b.id, b.handId FROM HandBookmarks b
            WHERE b.handId IN (<ids>) AND EXISTS (SELECT 1 FROM Hands h INNER JOIN Gametypes g ON (g.id = h.gametypeId)
                WHERE h.id = b.handId AND g.siteId = b.siteId AND h.siteHandNo = b.siteHandNo)""",
        # A page's bookmark facts and tag metadata are read together. Only whether a note
        # exists is selected, never the note itself. The left joins retain bookmarks with
        # no tags and avoid an extra round trip for every page (#976, #1341).
        "bookmark_annotations_for_ids": """SELECT b.id, b.handId,
                   CASE WHEN b.note IS NULL OR b.note = '' THEN 0 ELSE 1 END, b.reviewStatus,
                   t.id, t.name, t.color, t.description, t.iconKey, t.presetKey, t.origin,
                   t.sortOrder, t.pinned, t.hidden
            FROM HandBookmarks b
            LEFT JOIN HandBookmarkTags bt ON (bt.bookmarkId = b.id)
            LEFT JOIN HandTags t ON (t.id = bt.tagId)
            WHERE b.handId IN (<ids>) AND EXISTS (SELECT 1 FROM Hands h INNER JOIN Gametypes g ON (g.id = h.gametypeId)
                WHERE h.id = b.handId AND g.siteId = b.siteId AND h.siteHandNo = b.siteHandNo)
            ORDER BY b.id, t.sortOrder, t.nameKey""",
        "tag_rows_of_bookmark_ids": """SELECT bt.bookmarkId, t.id, t.name, t.color, t.description, t.iconKey,
                   t.presetKey, t.origin, t.sortOrder, t.pinned, t.hidden
            FROM HandBookmarkTags bt INNER JOIN HandTags t ON (t.id = bt.tagId)
            WHERE bt.bookmarkId IN (<ids>) ORDER BY t.sortOrder, t.nameKey""",
        "tag_find_by_key": """SELECT id, name, color, description, iconKey, presetKey, origin, sortOrder, pinned, hidden
            FROM HandTags WHERE nameKey = %s""",
        "tag_find_by_preset": """SELECT id, name, color, description, iconKey, presetKey, origin, sortOrder, pinned,
                   hidden FROM HandTags WHERE presetKey = %s""",
        "tag_find_by_id": """SELECT id, name, color, description, iconKey, presetKey, origin, sortOrder, pinned, hidden
            FROM HandTags WHERE id = %s""",
        "tag_list": """SELECT id, name, color, description, iconKey, presetKey, origin, sortOrder, pinned, hidden
            FROM HandTags ORDER BY sortOrder, nameKey""",
        "tag_preset_keys": "SELECT presetKey FROM HandTags WHERE presetKey IS NOT NULL",
        "tag_insert": """INSERT INTO HandTags (name, nameKey, color, description, origin, presetKey, iconKey,
                   sortOrder, pinned, hidden) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
        "tag_rename": "UPDATE HandTags SET name = %s, nameKey = %s WHERE id = %s",
        "tag_set_metadata": """UPDATE HandTags SET color = %s, description = %s, iconKey = %s, sortOrder = %s,
                   pinned = %s, hidden = %s WHERE id = %s""",
        "tag_set_sort_order": "UPDATE HandTags SET sortOrder = %s WHERE id = %s",
        "tag_adopt_preset": """UPDATE HandTags SET origin = %s, presetKey = %s, iconKey = %s, sortOrder = %s
            WHERE id = %s""",
        "tag_delete_links": "DELETE FROM HandBookmarkTags WHERE tagId = %s",
        "tag_delete": "DELETE FROM HandTags WHERE id = %s",
        "tag_link_exists": "SELECT 1 FROM HandBookmarkTags WHERE bookmarkId = %s AND tagId = %s",
        "tag_link_insert": "INSERT INTO HandBookmarkTags (bookmarkId, tagId) VALUES (%s, %s)",
        "tag_link_delete": "DELETE FROM HandBookmarkTags WHERE bookmarkId = %s AND tagId = %s",
    }
