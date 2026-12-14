"""Hand bookmark (favorite hand) schema.

A bookmark is a user annotation on a stored hand, kept apart from player
comments, auto-notes and every derived statistic (#973, #974).

``handId`` carries no foreign key on purpose: the bookmark must survive the
repair or rebuild that deletes and re-inserts a hand, and orphans are reported
by ``HandBookmarkRepository.find_orphans`` rather than silently relinked.
``siteId`` and ``siteHandNo`` record the hand's room identity at marking time
for that reconciliation. Ownership scope: the database itself, one bookmark
per stored hand.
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
                        createdTs DATETIME DEFAULT CURRENT_TIMESTAMP,
                        UNIQUE KEY hand_tag_name_key (nameKey))
                        ENGINE=INNODB DEFAULT CHARSET=utf8mb4""",
            "createHandBookmarkTagsTable": """CREATE TABLE HandBookmarkTags (
                        bookmarkId BIGINT UNSIGNED NOT NULL,
                        tagId BIGINT UNSIGNED NOT NULL,
                        PRIMARY KEY (bookmarkId, tagId))
                        ENGINE=INNODB""",
            "addHandBookmarksSiteIndex": "ALTER TABLE HandBookmarks ADD INDEX handbookmarks_site_idx (siteId, siteHandNo)",
            "addHandBookmarksStatusIndex": "ALTER TABLE HandBookmarks ADD INDEX handbookmarks_status_idx (reviewStatus)",
            "addHandBookmarkTagsTagIndex": "ALTER TABLE HandBookmarkTags ADD INDEX handbookmarktags_tag_idx (tagId)",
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
}
