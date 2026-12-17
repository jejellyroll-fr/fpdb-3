"""Hand bookmark (favorite hand) and tag-catalogue schema.

A bookmark is a user annotation on a stored hand, kept apart from player
comments, auto-notes and every derived statistic (#973, #974).

``handId`` carries no foreign key on purpose: the bookmark must survive the
repair or rebuild that deletes and re-inserts a hand, and orphans are reported
by ``HandBookmarkRepository.find_orphans`` rather than silently relinked.
``siteId`` and ``siteHandNo`` record the hand's room identity at marking time
for that reconciliation. Ownership scope: the database itself, one bookmark
per stored hand.

A tag has an ownership scope of its own (#1082). ``origin`` says who owns its
definition: ``'preset'`` for the catalogue the application proposes, ``'user'``
for one the person wrote. A preset is identified by ``presetKey``, a stable key
that is never translated and never shown, so renaming or re-wording a preset
leaves every saved filter and assignment intact. ``iconKey`` is a bounded
semantic icon id (NULL for the generic fallback), ``sortOrder`` gives the
catalogue a stable display order, ``pinned`` marks a tag for quick actions and
``hidden`` keeps a preset the person removed: the row stays, so its id is never
handed to another tag and the preset is never resurrected. Columns are added to
an existing database by ``DatabaseMigrationsMixin``, never by recreating the
table.
"""

from __future__ import annotations


def bookmark_schema_queries(db_server: str) -> dict[str, str]:
    """Return backend-specific DDL and indexes for bookmarks, tags and their links."""
    if db_server == "mysql":
        queries = {
            "createHandBookmarksTable": """CREATE TABLE HandBookmarks (
                        id BIGINT UNSIGNED AUTO_INCREMENT NOT NULL, PRIMARY KEY (id),
                        handId BIGINT UNSIGNED NOT NULL,
                        siteId SMALLINT UNSIGNED NOT NULL,
                        siteHandNo BIGINT NOT NULL,
                        note TEXT NOT NULL,
                        reviewStatus VARCHAR(12) NOT NULL DEFAULT 'unreviewed',
                        source VARCHAR(16) NOT NULL DEFAULT 'manual',
                        createdTs DATETIME DEFAULT CURRENT_TIMESTAMP,
                        updatedTs DATETIME DEFAULT CURRENT_TIMESTAMP,
                        UNIQUE KEY hand_bookmark_hand (handId))
                        ENGINE=INNODB DEFAULT CHARSET=utf8mb4""",
            "createHandTagsTable": """CREATE TABLE HandTags (
                        id BIGINT UNSIGNED AUTO_INCREMENT NOT NULL, PRIMARY KEY (id),
                        name VARCHAR(64) NOT NULL,
                        nameKey VARCHAR(64) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin NOT NULL,
                        color VARCHAR(7),
                        description TEXT,
                        origin VARCHAR(8) NOT NULL DEFAULT 'user',
                        presetKey VARCHAR(48) CHARACTER SET utf8mb4 COLLATE utf8mb4_bin,
                        iconKey VARCHAR(32),
                        sortOrder INT NOT NULL DEFAULT 0,
                        pinned BOOLEAN NOT NULL DEFAULT FALSE,
                        hidden BOOLEAN NOT NULL DEFAULT FALSE,
                        createdTs DATETIME DEFAULT CURRENT_TIMESTAMP,
                        UNIQUE KEY hand_tag_name_key (nameKey),
                        UNIQUE KEY handtags_presetkey_idx (presetKey))
                        ENGINE=INNODB DEFAULT CHARSET=utf8mb4""",
            "createHandBookmarkTagsTable": """CREATE TABLE HandBookmarkTags (
                        bookmarkId BIGINT UNSIGNED NOT NULL,
                        tagId BIGINT UNSIGNED NOT NULL,
                        PRIMARY KEY (bookmarkId, tagId))
                        ENGINE=INNODB""",
            "addHandBookmarksSiteIndex": "ALTER TABLE HandBookmarks ADD INDEX handbookmarks_site_idx (siteId, siteHandNo)",
            "addHandBookmarksStatusIndex": "ALTER TABLE HandBookmarks ADD INDEX handbookmarks_status_idx (reviewStatus)",
            "addHandBookmarkTagsTagIndex": "ALTER TABLE HandBookmarkTags ADD INDEX handbookmarktags_tag_idx (tagId)",
            "addHandTagsPresetKeyIndex": "ALTER TABLE HandTags ADD UNIQUE INDEX handtags_presetkey_idx (presetKey)",
        }
        return queries
    if db_server == "postgresql":
        tokens = {
            "<id>": "BIGSERIAL, PRIMARY KEY (id)",
            "<tagid>": "BIGSERIAL, PRIMARY KEY (id)",
            "<ts>": "timestamp without time zone DEFAULT CURRENT_TIMESTAMP",
            "<big>": "BIGINT",
            "<site>": "SMALLINT",
        }
    else:
        tokens = {
            "<id>": "INTEGER PRIMARY KEY",
            # A tag id is a saved filter's identity: SQLite must never hand a deleted id out again.
            "<tagid>": "INTEGER PRIMARY KEY AUTOINCREMENT",
            "<ts>": "timestamp DEFAULT CURRENT_TIMESTAMP",
            "<big>": "INT",
            "<site>": "INT",
        }
    queries = {}
    for name, template in _PORTABLE_TABLES.items():
        ddl = template
        for token, value in tokens.items():
            ddl = ddl.replace(token, value)
        queries[name] = ddl
    queries.update(_PORTABLE_INDEXES)
    return queries


_PORTABLE_TABLES = {
    "createHandBookmarksTable": """CREATE TABLE HandBookmarks (
                        id <id>,
                        handId <big> NOT NULL UNIQUE,
                        siteId <site> NOT NULL,
                        siteHandNo <big> NOT NULL,
                        note TEXT NOT NULL DEFAULT '',
                        reviewStatus VARCHAR(12) NOT NULL DEFAULT 'unreviewed',
                        source VARCHAR(16) NOT NULL DEFAULT 'manual',
                        createdTs <ts>,
                        updatedTs <ts>)""",
    "createHandTagsTable": """CREATE TABLE HandTags (
                        id <tagid>,
                        name VARCHAR(64) NOT NULL,
                        nameKey VARCHAR(64) NOT NULL UNIQUE,
                        color VARCHAR(7),
                        description TEXT,
                        origin VARCHAR(8) NOT NULL DEFAULT 'user',
                        presetKey VARCHAR(48),
                        iconKey VARCHAR(32),
                        sortOrder INT NOT NULL DEFAULT 0,
                        pinned BOOLEAN NOT NULL DEFAULT FALSE,
                        hidden BOOLEAN NOT NULL DEFAULT FALSE,
                        createdTs <ts>)""",
    "createHandBookmarkTagsTable": """CREATE TABLE HandBookmarkTags (
                        bookmarkId <big> NOT NULL,
                        tagId <big> NOT NULL,
                        PRIMARY KEY (bookmarkId, tagId))""",
}

_PORTABLE_INDEXES = {
    "addHandBookmarksSiteIndex": "CREATE INDEX handbookmarks_site_idx ON HandBookmarks (siteId, siteHandNo)",
    "addHandBookmarksStatusIndex": "CREATE INDEX handbookmarks_status_idx ON HandBookmarks (reviewStatus)",
    "addHandBookmarkTagsTagIndex": "CREATE INDEX handbookmarktags_tag_idx ON HandBookmarkTags (tagId)",
    # Unique over a nullable column: every backend allows any number of NULLs, so user
    # tags (no preset identity) never collide with each other or with a preset.
    "addHandTagsPresetKeyIndex": "CREATE UNIQUE INDEX handtags_presetkey_idx ON HandTags (presetKey)",
}
