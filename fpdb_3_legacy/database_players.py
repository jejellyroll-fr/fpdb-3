"""Player persistence and resolution for the fpdb database.

Split out of Database.py: these methods own the Players table queries, hero
aliases, hero profile resolution, player ID lookups and player insertion.
"""

from __future__ import annotations

import re
import sys
import traceback
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from fpdb_3_legacy.database_lambda_dict import LambdaDict
from fpdb_3_legacy.loggingFpdb import get_logger

log = get_logger("db")
re_char = re.compile("[^a-zA-Z]")


def _site_key(site_name: str) -> str:
    """A site name compared loosely: "PokerStars.FR" and "pokerstars fr" are one key."""
    return site_name.lower().replace(" ", "").replace(".", "").replace("-", "")


# Normalized names from POKERSTARS_SKIN_IDS.
_POKERSTARS_FAMILY = frozenset(
    {
        "pokerstars",
        "pokerstarscom",
        "pokerstarsfr",
        "pokerstarsit",
        "pokerstarses",
        "pokerstarspt",
        "pokerstarseu",
        "pokerstarsde",
        "pokerstarsuk",
        "pokerstarsro",
        "pokerstarsonbetfair",
        "pokerstarsonpaddypower",
        "pokerstarsonsky",
        "pokerstarsonsisal",
        "pokerstarsonsnai",
    }
)


# Alternate names for the same room in the site configuration.
_SITE_NAME_ALIASES = {
    "betonlinepoker": "betonline",
    "bwinpoker": "bwin",
    "bwinfrpoker": "bwinfr",
    "bwinitpoker": "bwinit",
    "bwinespoker": "bwines",
    "bwindepoker": "bwinde",
    "cakepoker": "cake",
    "everygamepoker": "everygame",
    "juicystakespoker": "juicystakes",
    "redstarpoker": "redstar",
    "sportsbettingagpoker": "sportsbettingag",
}


def _same_site_family(first: str, second: str) -> bool:
    """Match a room and its regional skin without accepting arbitrary prefixes."""
    if not first or not second:
        return False
    first = _SITE_NAME_ALIASES.get(first, first)
    second = _SITE_NAME_ALIASES.get(second, second)
    if first == second:
        return True
    if first in _POKERSTARS_FAMILY and second in _POKERSTARS_FAMILY:
        return True
    shorter, longer = sorted((first, second), key=len)
    if not longer.startswith(shorter):
        return False
    suffix = longer[len(shorter) :]
    return (len(suffix) == 2 and suffix.isalpha()) or suffix in {"com", "net"}


INSERT_PLAYER = "INSERT INTO Players (name, siteId, hero, chars) VALUES (%s, %s, %s, %s)"


def _player_row(name: str, site_id: int, hero: bool) -> tuple[str, int, bool, str]:
    """A player's row as INSERT_PLAYER writes it: the name cut to the column, and its index letters."""
    stored_name = name[:32] if name else " "
    if re_char.match(stored_name[0]):
        char = "123"
    elif len(stored_name) == 1 or re_char.match(stored_name[1]):
        char = stored_name[0] + "1"
    else:
        char = stored_name[:2]
    return stored_name, site_id, hero, char.upper()


class DatabasePlayersMixin:
    """Reads and writes player queries, hero profiles, and aliases.

    Mixed into Database.
    """

    # Provided by Database.
    sql: Any
    backend: Any
    config: Any
    connection: Any
    pcache: Any
    MYSQL_INNODB: int
    PGSQL: int

    if TYPE_CHECKING:

        def get_cursor(self, connect: bool = False) -> Any: ...

        def get_site_id(self, site: str) -> Any: ...

        def get_last_insert_id(self, cursor: Any) -> Any: ...

        insert_many_returning_ids: Callable[..., list[Any]]

        def insertOrUpdate(self, type: str, cursor: Any, key: Any, select: Any, insert: Any) -> Any: ...

    def get_player_id(self, config, siteName, playerName):
        c = self.connection.cursor()
        c.execute(self.sql.query["get_player_id"], (playerName, siteName))
        row = c.fetchone()
        if row:
            return row[0]

        ph = self.sql.query.get("placeholder", "%s")
        q1 = "SELECT id FROM Players WHERE name = %s".replace("%s", ph)
        c.execute(q1, (playerName,))
        rows = c.fetchall()
        if len(rows) == 1:
            log.info(
                f"Database.get_player_id: Fallback found unique player ID {rows[0][0]} for '{playerName}' (searched across all sites)"
            )
            return rows[0][0]
        elif len(rows) > 1:
            q2 = """
                SELECT p.id
                FROM Players p
                JOIN Sites s ON p.siteId = s.id
                WHERE p.name = %s
                AND (s.name LIKE %s OR %s LIKE s.name || %s)
            """.replace("%s", ph)
            c.execute(q2, (playerName, siteName + "%", siteName, "%"))
            match_rows = c.fetchall()
            if match_rows:
                log.info(
                    f"Database.get_player_id: Fallback matched site prefix player ID {match_rows[0][0]} for '{playerName}' on site '{siteName}' variant"
                )
                return match_rows[0][0]
            log.info(
                f"Database.get_player_id: Fallback returned first player ID {rows[0][0]} of multiple matches for '{playerName}'"
            )
            return rows[0][0]
        return None

    def get_player_site_id(self, playerId):
        c = self.connection.cursor()
        ph = self.sql.query.get("placeholder", "%s")
        q = "SELECT siteId FROM Players WHERE id = %s".replace("%s", ph)
        c.execute(q, (playerId,))
        row = c.fetchone()
        if row:
            return row[0]
        return None

    def get_player_name_by_id(self, playerId):
        c = self.get_cursor()
        ph = self.sql.query.get("placeholder", "%s")
        q = "SELECT name FROM Players WHERE id = %s".replace("%s", ph)
        c.execute(q, (playerId,))
        row = c.fetchone()
        if row:
            return row[0]
        return None

    def get_player_names(self, config, site_id=None, like_player_name="%"):
        """Fetch player names from players. Use site_id and like_player_name if provided."""
        if site_id is None:
            site_id = -1
        c = self.get_cursor()
        c.execute(
            self.sql.query["get_player_names"],
            (like_player_name, site_id, site_id),
        )
        return c.fetchall()

    def _hero_aliases(self, site_name):
        """Resolve the configured hero aliases for a site, defensively."""
        cfg = self.config
        getter = getattr(cfg, "get_hero_aliases", None)
        if callable(getter):
            return list(getter(site_name) or [])
        site = getattr(cfg, "supported_sites", {}).get(site_name)
        if site is None:
            return []
        screen_name = getattr(site, "screen_name", "")
        return [screen_name] if screen_name else []

    def _resolve_alias_ids(self, site_name, aliases):
        """Resolve exact (siteId, name) matches for a list of aliases."""
        site_res = self.get_site_id(site_name)
        if not site_res:
            return set()
        site_id = site_res[0][0]
        aliases = [a for a in aliases if a]
        if not aliases:
            return set()
        ph = self.sql.query["placeholder"]
        marks = ",".join(["%s"] * len(aliases))
        q = f"SELECT id FROM Players WHERE siteId=%s AND name IN ({marks})".replace("%s", ph)
        c = self.get_cursor()
        c.execute(q, tuple([site_id, *aliases]))
        return {int(r[0]) for r in c.fetchall()}

    def get_hero_player_ids_for_profile(self, profile):
        """Return hero playerIds for a multiroom HeroProfile."""
        ids = set()
        for site_ids in self.get_hero_player_ids_by_site(profile).values():
            ids.update(site_ids)
        return sorted(ids)

    def get_hero_player_ids_by_site(self, profile):
        """Return ``{site_name: [playerId, ...]}`` for a multiroom HeroProfile.

        Each site lists the players its links resolve to; a site none of them resolve
        on is left out.
        """
        if isinstance(profile, str):
            getter = getattr(self.config, "get_hero_profiles", None)
            profile = getter().get(profile) if callable(getter) else None
        if profile is None:
            return {}
        by_site = {}
        for site_name, aliases in profile.aliases_by_site().items():
            site_ids = self._resolve_alias_ids(site_name, aliases)
            # A link imported under a site skin only ("PokerStars" linked, hands under
            # "PokerStars.FR"), as get_player_id resolves a hero selection.
            key = _SITE_NAME_ALIASES.get(_site_key(site_name), _site_key(site_name))
            for alias in aliases:
                # A specific regional link cannot identify a player on a
                # different PokerStars skin solely by their screen name.
                if key in _POKERSTARS_FAMILY and key != "pokerstars":
                    continue
                if not self._resolve_alias_ids(site_name, [alias]):
                    site_ids.update(self._resolve_alias_skin_ids(site_name, alias))
            if site_ids:
                by_site[site_name] = sorted(site_ids)
        return by_site

    def _resolve_alias_skin_ids(self, site_name, alias):
        """The players named *alias* on a skin of *site_name*, or the room a skin belongs to.

        Match normalized room names and regional skins. A name alone stands
        for no one on an unrelated room.
        """
        if not alias or not site_name:
            return set()
        c = self.get_cursor()
        c.execute(self.sql.query["get_players_and_sites_by_name"], (alias,))
        wanted = _site_key(site_name)
        return {
            int(player_id)
            for player_id, stored_site in c.fetchall()
            if _same_site_family(wanted, _site_key(stored_site))
        }

    def get_player_identity(self, player_id):
        """``(site name, player name)`` of a player, or ``None``: who the analytics filters name."""
        c = self.get_cursor()
        c.execute(self.sql.query["get_player_identity"], (player_id,))
        row = c.fetchone()
        return (row[0], row[1]) if row else None

    def _is_data_source(self, site_name) -> bool:
        """Whether *site_name* is a data source (PHH) rather than a configured room."""
        is_source = getattr(self.config, "is_data_source", None)
        return bool(callable(is_source) and is_source(site_name))

    def get_hero_player_ids(self, site_name=None, profile=None):
        """Return every hero playerId for a site (multi-alias aware).

        A data source (PHH) answers with its configured hero aliases only (#423): its
        hero-flagged players are each file's own ``_hero``, not one hero, so they are no
        fallback there.
        """
        if profile is not None:
            return self.get_hero_player_ids_for_profile(profile)

        site_res = self.get_site_id(site_name)
        if not site_res:
            return []
        site_id = site_res[0][0]

        ids = self._resolve_alias_ids(site_name, self._hero_aliases(site_name))

        if not ids and not self._is_data_source(site_name):
            ph = self.sql.query["placeholder"]
            q = "SELECT id FROM Players WHERE siteId=%s AND hero=%s".replace("%s", ph)
            c = self.get_cursor()
            c.execute(q, (site_id, True))
            ids.update(int(r[0]) for r in c.fetchall())

        return sorted(ids)

    def get_selected_player_ids(self, site_name, name):
        """The players a report reads for *name* selected on *site_name*.

        The same players the report filters read (#434). On a configured room the alias
        selected stands for every hero alias configured there -- an old nickname, a
        second account -- or, when none of them is imported yet, the room's
        hero-flagged players. On a data source (PHH) one of its configured hero aliases
        stands for all of them (#423), and any other of its players for that player
        alone. When that resolves to no one, the name selected, resolved variant-aware:
        ``get_player_id`` maps a "PokerStars" selection to the hero's "PokerStars.FR"
        account, so data imported under a site skin still shows.
        """
        if self._stands_for_hero_aliases(site_name, name) and (ids := self.get_hero_player_ids(site_name)):
            return ids
        # Report selections must never fall back to an arbitrary homonym on an
        # unrelated room. The general-purpose get_player_id has a legacy global
        # fallback, which is unsuitable for financial attribution.
        exact = self._resolve_alias_ids(site_name, [name])
        if exact:
            return sorted(exact)
        if self._is_data_source(site_name):
            return []
        # A generic room may refer to a regional skin. An explicitly selected
        # skin must not borrow a sibling skin's player.
        key = _SITE_NAME_ALIASES.get(_site_key(site_name), _site_key(site_name))
        if (key in _POKERSTARS_FAMILY and key != "pokerstars") or key in {"bwinfr", "bwinit", "bwines", "bwinde"}:
            return []
        return sorted(self._resolve_alias_skin_ids(site_name, name))

    def _stands_for_hero_aliases(self, site_name, name) -> bool:
        """Whether *name* on *site_name* stands for every hero alias configured there.

        Mirrors ``Filters._resolves_by_alias``: a configured room always, a data source
        only for one of its configured hero aliases.
        """
        getter = getattr(self.config, "get_supported_sites", None)
        if callable(getter) and site_name in getter():
            return True
        return self._is_data_source(site_name) and name in self._hero_aliases(site_name)

    def getHeroIds(self, pids, sitename):
        try:
            hero_ids = []
            for site in self.config.get_supported_sites():
                aliases = set(self._hero_aliases(site))
                for n, v in list(pids.items()):
                    if sitename == site and n in aliases:
                        hero_ids.append(v)
        except Exception:
            err = traceback.extract_tb(sys.exc_info()[2])[-1]
            log.exception("Error acquiring hero ids")
            log.exception(f"traceback: {err}")
            hero_ids = []
        return hero_ids

    def getSqlPlayerIDs(self, pnames, siteid, hero):
        result = {}
        if self.pcache is None:
            self.pcache = LambdaDict(
                lambda key: self.insertPlayer(key[0], key[1], key[2]),
            )

        if self.backend == self.PGSQL:
            self._load_players(pnames, siteid, hero)
        for player in pnames:
            result[player] = self.pcache[(player, siteid, player == hero)]

        return result

    def _load_players(self, pnames, siteid, hero) -> None:
        """Fill pcache with the players it lacks, in two round trips however many there are (#705).

        What insertPlayer does one player at a time: a stored player keeps their
        id and only ever gains the hero flag, and the others are inserted.
        """
        wanted, rows = self._players_not_cached(pnames, siteid, hero)
        if not wanted:
            return

        c = self.get_cursor()
        c.execute(self.sql.query["players_by_names"], (siteid, list(wanted)))
        for player_id, stored_name, stored_hero in c.fetchall():
            if rows[stored_name][2] and not stored_hero:
                c.execute("UPDATE Players SET hero=%s WHERE id=%s", (True, player_id))
            for key in wanted.pop(stored_name):
                self.pcache[key] = player_id
        if wanted:
            new_rows = [rows[stored_name] for stored_name in wanted]
            ids = self.insert_many_returning_ids(c, INSERT_PLAYER, new_rows)
            for row, player_id in zip(new_rows, ids, strict=True):
                for key in wanted[row[0]]:
                    self.pcache[key] = player_id

    def _players_not_cached(self, pnames, siteid, hero) -> tuple[dict[str, list[Any]], dict[str, tuple[Any, ...]]]:
        """By stored name: the pcache keys still missing, and the row to insert."""
        wanted: dict[str, list[Any]] = {}
        rows: dict[str, tuple[Any, ...]] = {}
        for name in dict.fromkeys(pnames):
            key = (name, siteid, name == hero)
            if key not in self.pcache:
                row = _player_row(name, siteid, name == hero)
                wanted.setdefault(row[0], []).append(key)
                # Two names cut to the same 32 characters are one player, the hero if either is.
                if row[0] not in rows or row[2]:
                    rows[row[0]] = row
        return wanted, rows

    def insertPlayer(self, name, site_id, hero):
        insert_player = INSERT_PLAYER.replace("%s", self.sql.query["placeholder"])
        key = _player_row(name, site_id, hero)

        c = self.get_cursor()
        if self.backend == self.MYSQL_INNODB:
            upsert_player = insert_player + " ON DUPLICATE KEY UPDATE hero=hero OR VALUES(hero), id=LAST_INSERT_ID(id)"
            c.execute(upsert_player, key)
            return self.get_last_insert_id(c)

        q = "SELECT id, name, hero FROM Players WHERE name=%s and siteid=%s"
        q = q.replace("%s", self.sql.query["placeholder"])
        return self.insertOrUpdate("players", c, key, q, insert_player)
