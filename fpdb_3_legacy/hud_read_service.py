"""Database-only preparation for HUD updates.

The Qt HUD process used to interleave database reads and widget mutations on
the main thread.  This module provides the other half of that boundary: it
loads every value the GUI update path can ask for and exposes an in-memory
database facade while the result is applied.
"""

from __future__ import annotations

import contextlib
import copy
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from fpdb_3_legacy import Card, Database, Hand, latency_profile
from fpdb_3_legacy.db_reconnect import is_connection_lost
from fpdb_3_legacy.hud_diagnostics import hand_trace_key
from fpdb_3_legacy.loggingFpdb import get_logger, hud_trace, hud_trace_enabled
from fpdb_3_legacy.table_info import TableInfo

log = get_logger("hud_read_service")


def _hud_trace_enabled() -> bool:
    try:
        return hud_trace_enabled()
    except Exception:
        log.debug("HUD read diagnostic trace could not be written", exc_info=True)
        return False


def _safe_hud_trace(message: str, *args) -> None:
    """Optional diagnostics must not turn a successful HUD read into a failure."""
    try:
        hud_trace(message, *args)
    except Exception:
        log.debug("HUD read diagnostic trace could not be written", exc_info=True)


def _hand_key(value: Any) -> str:
    return str(value)


def _lookup(mapping: dict[str, Any], hand_id: Any, default: Any = None) -> Any:
    return mapping.get(_hand_key(hand_id), default)


def _snapshot_hand(prepared: HudPreparedHand) -> HudPreparedHand:
    """Detach mutable payloads without trying to deepcopy the opaque Hand."""
    return HudPreparedHand(
        hand_id=prepared.hand_id,
        table_info=prepared.table_info,
        site_hand_no=prepared.site_hand_no,
        stat_dict=copy.deepcopy(prepared.stat_dict),
        positions=copy.deepcopy(prepared.positions),
        seat_players=copy.deepcopy(prepared.seat_players),
        table_stats=copy.deepcopy(prepared.table_stats),
        cards=copy.deepcopy(prepared.cards),
        boards=copy.deepcopy(prepared.boards),
        hand_instance=prepared.hand_instance,
        winners=copy.deepcopy(prepared.winners),
        actions=copy.deepcopy(prepared.actions),
        analytics_values=copy.deepcopy(prepared.analytics_values),
        loaded_fields=prepared.loaded_fields,
    )


def hud_temp_key(table_info: tuple) -> str:
    """Return the table identity used by ``HudMain.hud_dict``."""
    info = TableInfo.coerce(table_info)
    table_name, game_type = info.table_name, info.game_type
    tour_number, tab_number = info.tour_number, info.tab_number
    if game_type != "tour":
        return table_name
    try:
        suffix = tab_number.rsplit(" ", 1)[-1]
    except (AttributeError, ValueError):
        return table_name
    return f"{tour_number} Table {suffix}"


def _new_table_params(request: HudBatchReadRequest, info: TableInfo) -> dict[str, Any]:
    """Defaults, plus the scope a replaced table of the same MTT was using."""
    if info.game_type != "tour":
        return request.hud_params
    scope = request.tournament_hud_params.get(str(info.tour_number))
    if not scope:
        return request.hud_params
    return {**request.hud_params, **scope}


def hud_poker_game(poker_game: str) -> str:
    """Map imported game names to HUD layout names."""
    return {"fusion": "holdem"}.get(poker_game, poker_game)


@dataclass(frozen=True)
class HudTableReadContext:
    """Read parameters captured from one already-visible HUD."""

    temp_key: str
    last_hand_id: str
    hud_params: dict[str, Any]
    poker_game: str
    game_type: str
    site_id: int
    num_seats: int
    needs_mucked_data: bool = False


@dataclass(frozen=True)
class HudBatchReadRequest:
    """Everything the worker needs without dereferencing a Qt object."""

    sequence: int
    hand_ids: tuple[str, ...]
    hud_params: dict[str, Any]
    tables: tuple[HudTableReadContext, ...] = ()
    # Scope filters a tournament HUD carried before its table was replaced,
    # keyed by tournament number. A new MTT table has no visible HUD yet, so
    # without these its first statistics would use the global defaults (#924).
    tournament_hud_params: dict[str, dict[str, Any]] = field(default_factory=dict)
    # When the Qt thread queued this request, so the worker can report how long
    # it waited behind earlier work (#680).
    submitted_at: float = field(default_factory=time.monotonic)


@dataclass
class HudPreparedHand:
    """All database-derived state needed to paint one new hand."""

    hand_id: str
    table_info: tuple | None = None
    site_hand_no: str | None = None
    """The site's own hand id, which the Winamax log also speaks."""

    stat_dict: dict[Any, Any] = field(default_factory=dict)
    positions: dict[Any, Any] = field(default_factory=dict)
    seat_players: dict[Any, Any] = field(default_factory=dict)
    table_stats: dict[str, Any] = field(default_factory=dict)
    cards: dict[str, Any] = field(default_factory=dict)
    boards: list[tuple[Any, ...]] = field(default_factory=list)
    hand_instance: Any = None
    winners: dict[Any, Any] = field(default_factory=dict)
    actions: list[Any] = field(default_factory=list)
    """Analytics-backed cell values of this hand (#335), ``{player_id: {stat_name: value}}``.

    Empty for every profile that has no analytics-backed cell, which is the
    shipped default, so the read path is unchanged unless a configuration asks
    for it.
    """
    analytics_values: dict[Any, dict[str, Any]] = field(default_factory=dict)
    loaded_fields: frozenset[str] = frozenset()


@dataclass
class HudBatchSnapshot:
    """A completed worker result, safe for the Qt thread to consume."""

    sequence: int
    requested_hand_ids: tuple[str, ...]
    primary_order: tuple[str, ...]
    hands: dict[str, HudPreparedHand]
    site_rows: dict[str, Any]
    player_ids: dict[tuple[str, str], int | None]
    hero: dict[int, str]
    hero_ids: dict[int, int]
    failed_hand_ids: tuple[str, ...] = ()
    revision: int = 0
    final: bool = True
    identity_only: bool = False


class _NullConnection:
    def rollback(self) -> None:
        """The worker already ended the real transaction."""

    def close(self) -> None:
        """There is no connection on the Qt side."""


def mark_players_with_notes(database: Any, *stat_dicts: dict) -> None:
    """Record on each player's stats whether they have notes.

    The note cell of a seat shows this. Reading it here, on the worker, is what
    keeps that cell from opening a connection on the Qt thread for every seat of
    every table on every refresh, which froze the HUD on a remote database (#680).
    """
    rows = [
        (player, stats) for stat_dict in stat_dicts for player, stats in stat_dict.items() if isinstance(player, int)
    ]
    with_notes = database.players_with_notes([player for player, _stats in rows])
    for player, stats in rows:
        stats["has_notes"] = player in with_notes


class HudReplayDatabase:
    """Serve a worker snapshot through the legacy Database read API."""

    def __init__(self, snapshot: HudBatchSnapshot, backend: int) -> None:
        self.snapshot = snapshot
        self.backend = backend
        self.connection = _NullConnection()

    def _prepared(self, hand_id: Any) -> HudPreparedHand | None:
        return _lookup(self.snapshot.hands, hand_id)

    def _read(self, hand_id: Any, field_name: str, default: Any) -> Any:
        prepared = self._prepared(hand_id)
        if prepared is None or field_name not in prepared.loaded_fields:
            if not self.snapshot.identity_only:
                log.debug(
                    "HUD replay miss: field=%s hand=%s sequence=%s revision=%s",
                    field_name,
                    hand_id,
                    self.snapshot.sequence,
                    self.snapshot.revision,
                )
            return copy.deepcopy(default)
        return copy.deepcopy(getattr(prepared, field_name))

    def init_hud_stat_vars(self, _hud_days: int, _hero_days: int) -> None:
        return None

    def get_site_id(self, site: str) -> Any:
        if site not in self.snapshot.site_rows and not self.snapshot.identity_only:
            log.debug("HUD replay miss: site=%s", site)
        return self.snapshot.site_rows.get(site)

    def get_player_id(self, _config: Any, site: str, screen_name: str) -> int | None:
        if (site, screen_name) not in self.snapshot.player_ids and not self.snapshot.identity_only:
            log.debug("HUD replay miss: player site=%s screen_name=%s", site, screen_name)
        return self.snapshot.player_ids.get((site, screen_name))

    def get_table_info(self, hand_id: Any) -> tuple | None:
        return self._read(hand_id, "table_info", None)

    def get_stats_from_hand(self, hand_id: Any, *_args: Any, **_kwargs: Any) -> dict:
        return self._read(hand_id, "stat_dict", {})

    def get_stats_from_hands(self, hand_ids: list[Any], *_args: Any, **_kwargs: Any) -> dict:
        return {hand_id: self._read(hand_id, "stat_dict", {}) for hand_id in hand_ids}

    def get_seat_players(self, hand_id: Any) -> dict:
        return self._read(hand_id, "seat_players", {})

    def get_hand_positions(self, hand_id: Any) -> dict:
        return self._read(hand_id, "positions", {})

    def get_table_min_stack_bb(self, hand_id: Any) -> Any:
        table_stats = self._read(hand_id, "table_stats", {})
        return table_stats.get("live_min_stack_bb")

    def get_cards(self, hand_id: Any) -> dict:
        cards = self._read(hand_id, "cards", {})
        cards.pop("common", None)
        return cards

    def get_common_cards(self, hand_id: Any) -> dict:
        cards = self._read(hand_id, "cards", {})
        return {"common": cards.get("common", [])}

    def get_winners_from_hand(self, hand_id: Any) -> dict:
        return self._read(hand_id, "winners", {})

    def get_action_from_hand(self, hand_id: Any) -> list:
        return self._read(hand_id, "actions", [])


class HudReadService:
    """Load HUD batches on a connection owned by the calling worker thread."""

    def __init__(
        self,
        config: Any,
        database: Database.Database,
        hand_factory: Callable[..., Any] = Hand.hand_factory,
    ) -> None:
        self.config = config
        self.database = database
        self.hand_factory = hand_factory
        self._hero_cache: (
            tuple[
                dict[str, Any],
                dict[tuple[str, str], int | None],
                dict[int, str],
                dict[int, int],
            ]
            | None
        ) = None
        # Rotation offset for the optional secondary-refresh cap (#680 P2).
        self._secondary_offset = 0
        # Analytics-backed HUD cells (#335): resolved lazily, and only when the
        # configuration declares any, so a profile without them pays nothing.
        # The provider outlives one batch on purpose -- its cache is what makes
        # two refreshes of the same villain cost one query, not two.
        self._analytics_bindings: tuple[Any, ...] | None = None
        self._analytics_provider: Any = None

    def _analytics(self) -> tuple[Any, tuple[Any, ...]]:
        """The provider and the analytics cells this configuration declares.

        A configuration that cannot be walked -- a mock, or a document with no
        stats -- yields no bindings and therefore no provider, and the read path
        behaves exactly as it did before #335.
        """
        if self._analytics_bindings is None:
            from fpdb_3_legacy import hud_analytics_stats

            try:
                self._analytics_bindings = hud_analytics_stats.bindings_from_config(self.config)
            except Exception:  # noqa: BLE001 - a HUD with no analytics cells is the normal case
                log.debug("Could not read analytics-backed HUD cells from the configuration", exc_info=True)
                self._analytics_bindings = ()
            if self._analytics_bindings and self._analytics_provider is None:
                self._analytics_provider = hud_analytics_stats.AnalyticsStatProvider()
        return self._analytics_provider, self._analytics_bindings

    @staticmethod
    def _site_name(prepared: HudPreparedHand) -> str:
        """The room this hand was played on, for the identity filter.

        A seat is asked about as a ``(site, screen name)`` pair, so the site has
        to travel with the query: the same screen name on two rooms is two
        different people. The table info already carries it -- reading it here
        keeps every caller from having to pass it correctly.
        """
        info = prepared.table_info
        if info is None:
            return ""
        try:
            return str(TableInfo.coerce(info).site_name or "")
        except Exception:  # noqa: BLE001 - an odd table_info must not cost the hand
            return ""

    @staticmethod
    def _game_category(prepared: HudPreparedHand) -> str:
        """The imported hand's canonical game category, when it is known."""
        gametype = getattr(prepared.hand_instance, "gametype", None)
        if not isinstance(gametype, dict):
            return ""
        return str(gametype.get("category") or "")

    def _attach_analytics(self, prepared: HudPreparedHand) -> None:
        """Compute this hand's analytics-backed cells, on the worker's thread.

        Best-effort on purpose: an analytics query that fails must cost the
        value, never the hand. The provider already turns a failure into an
        ``error`` value with a reason, so this only guards a programming error.
        """
        provider, bindings = self._analytics()
        if provider is None or not bindings or not prepared.stat_dict:
            return
        try:
            game = self._game_category(prepared)
            with latency_profile.scope("hud_analytics_compute"):
                prepared.analytics_values = provider.compute_for_stat_dict(
                    self.database,
                    bindings,
                    prepared.stat_dict,
                    site=self._site_name(prepared),
                    context={"game": [game]} if game else None,
                )
        except Exception:  # noqa: BLE001 - the hand still has to be painted
            log.exception("Analytics-backed HUD cells failed for hand %s", prepared.hand_id)

    @staticmethod
    def _site_aliases(site: str) -> tuple[str, ...]:
        if site != "PokerStars":
            return (site,)
        return (
            "PokerStars",
            "PokerStars.COM",
            "PokerStars.FR",
            "PokerStars.IT",
            "PokerStars.ES",
            "PokerStars.PT",
            "PokerStars.EU",
            "PokerStars.DE",
            "PokerStars.RO",
        )

    def _hero_data(self) -> tuple[dict[str, Any], dict[tuple[str, str], int | None], dict[int, str], dict[int, int]]:
        if self._hero_cache is not None:
            return self._hero_cache
        site_rows: dict[str, Any] = {}
        player_ids: dict[tuple[str, str], int | None] = {}
        hero: dict[int, str] = {}
        hero_ids: dict[int, int] = {}
        configured_sites = self.config.get_supported_sites()
        resolved_sites: set[str] = set()
        for configured_site in configured_sites:
            screen_name = self.config.supported_sites[configured_site].screen_name
            for db_site in self._site_aliases(configured_site):
                if db_site != configured_site and db_site in configured_sites:
                    # A regional room enabled on its own keeps its own screen
                    # name, wherever it sits in the configuration (#990).
                    continue
                rows = self.database.get_site_id(db_site)
                site_rows[db_site] = rows
                if not rows:
                    continue
                site_id = rows[0][0]
                player_id = self.database.get_player_id(self.config, db_site, screen_name)
                player_ids[(db_site, screen_name)] = player_id
                hero[site_id] = screen_name
                hero_ids[site_id] = player_id if player_id is not None else -1
                if player_id is not None:
                    resolved_sites.add(configured_site)
        result = site_rows, player_ids, hero, hero_ids
        # The importer may create the hero after the HUD process connects. Do
        # not make an early -1 permanent; cache only once every configured
        # site's player row exists.
        if not configured_sites or resolved_sites == set(configured_sites):
            self._hero_cache = result
        return result

    def _needs_mucked_data(self, poker_game: str, game_type: str) -> bool:
        params = self.config.get_supported_games_parameters(poker_game, game_type)
        if not params:
            return False
        aux_names = params.get("aux", "")
        if isinstance(aux_names, list):
            aux_names = ",".join(aux_names)
        for name in str(aux_names).split(","):
            name = name.strip()
            if not name:
                continue
            with contextlib.suppress(Exception):
                if self.config.get_aux_parameters(name).get("module") == "Mucked":
                    return True
        return False

    def _cards(self, hand_id: str, poker_game: str, prefetched: dict | None = None) -> dict:
        prefetched = prefetched or {}
        key = _hand_key(hand_id)
        card_cache = prefetched.get("cards", {})
        cards = card_cache.get(key)
        card_source = "prefetched" if cards is not None else "database"
        if cards is None:
            cards = self.database.get_cards(hand_id)
        else:
            cards = dict(cards)
        common_source = "ineligible"
        common_key = "not_applicable"
        trace_enabled = _hud_trace_enabled()
        if Card.has_board(poker_game):
            common_cache = prefetched.get("common", {})
            prefetched_rows = prefetched.get("common_rows")
            if prefetched_rows is not None:
                common_source = "prefetched"
                common_key = "present" if key in prefetched_rows else "absent"
                if key in prefetched_rows:
                    cards["common"] = common_cache.get(key, [])
                else:
                    cards.pop("common", None)
            else:
                common_source = "database"
                try:
                    stored_common = self.database.get_common_cards(hand_id)
                    common = stored_common.get("common") if isinstance(stored_common, dict) else None
                    common_key = "present" if common is not None else "absent"
                    if common is not None:
                        cards["common"] = common
                    else:
                        cards.pop("common", None)
                except Exception as error:
                    if trace_enabled:
                        _safe_hud_trace(
                            "muck_event hand_key=%s stage=read_failure exception_type=%s source=board",
                            hand_trace_key(hand_id),
                            type(error).__name__,
                        )
                    raise
        common_present = "common" in cards
        common_cards = cards.get("common") or ()
        board_count = sum(card not in (None, 0) for card in common_cards) if common_present else 0
        known_seats = sum(
            1
            for seat, seat_cards in cards.items()
            if seat != "common" and any(card not in (None, 0) for card in seat_cards)
        )
        if trace_enabled:
            _safe_hud_trace(
                "muck_event hand_key=%s stage=read category=%s board_eligible=%s cards_source=%s "
                "board_source=%s board_key=%s visible_cards=%d known_seats=%d",
                hand_trace_key(hand_id),
                poker_game,
                Card.has_board(poker_game),
                card_source,
                common_source,
                common_key if Card.has_board(poker_game) else ("present" if common_present else "absent"),
                board_count,
                known_seats,
            )
        return cards

    def _boards(
        self,
        hand_id: str,
        poker_game: str,
        prefetched: dict | None = None,
    ) -> list[tuple[Any, ...]]:
        """Return multiple stored boards in boardId order, leaving legacy hands alone."""
        if not Card.has_board(poker_game):
            return []
        prefetched = prefetched or {}
        key = _hand_key(hand_id)
        board_cache = prefetched.get("boards", {})
        boards = board_cache.get(key)
        source = "prefetched" if boards is not None else "database"
        if boards is None:
            get_boards = getattr(self.database, "get_board_cards", None)
            boards = get_boards(hand_id) if callable(get_boards) else []
        if _hud_trace_enabled():
            _safe_hud_trace(
                "muck_event hand_key=%s stage=read_multi_board source=%s stored_runs=%d visible_cards=%s",
                hand_trace_key(hand_id),
                source,
                len(boards),
                tuple(sum(card not in (None, 0) for card in board[1:6]) for board in boards),
            )
        # A single stored row is the primary board already represented by Hands.
        # Only additional rows need the dedicated overlay path.
        return [tuple(board) for board in boards] if len(boards) > 1 else []

    def _hand_instance(self, hand_id: str) -> Any:
        """Build aux-window input without making one bad hand fail the HUD."""
        try:
            return self.hand_factory(hand_id, self.config, self.database)
        except Exception as exc:
            self._handle_read_error(exc)
            return None

    def _mucked_data(self, hand_id: str, needed: bool) -> tuple[dict, list]:
        """Best-effort aux data that must never suppress the primary HUD."""
        if not needed:
            return {}, []

        winners = {}
        try:
            winners = self.database.get_winners_from_hand(hand_id)
        except Exception as exc:
            self._handle_read_error(exc)
            log.warning("Could not preload HUD winners for hand %s: %s", hand_id, exc)

        # Mucked.py deliberately leaves action rendering disabled until this
        # query exists.  Calling Database.get_action_from_hand unconditionally
        # raises KeyError on every current backend and used to invalidate the
        # complete prepared hand, leaving only an invisible loading HUD.
        queries = getattr(getattr(self.database, "sql", None), "query", {})
        if "get_action_from_hand" not in queries:
            return winners, []

        try:
            actions = self.database.get_action_from_hand(hand_id)
        except Exception as exc:
            self._handle_read_error(exc)
            log.warning("Could not preload HUD actions for hand %s: %s", hand_id, exc)
            actions = []
        return winners, actions

    def _read_hand(
        self,
        hand_id: str,
        table_info: tuple,
        hud_params: dict[str, Any],
        poker_game: str,
        hero_id: int,
        needs_mucked_data: bool,
        prefetched: dict | None = None,
    ) -> HudPreparedHand:
        """Read one primary hand.

        ``prefetched`` carries the per-hand details (positions, seat players,
        cards, min stack) already loaded in bulk for the whole batch: one
        statement per detail instead of one per hand, which is what scales
        with the table count on a remote database (#680). Anything missing
        falls back to the individual read.
        """
        prefetched = prefetched or {}
        info = TableInfo.coerce(table_info)
        game_type, num_seats = info.game_type, info.num_seats
        self.database.init_hud_stat_vars(hud_params["hud_days"], hud_params["h_hud_days"])
        stat_dict = self.database.get_stats_from_hand(
            hand_id,
            game_type,
            hud_params,
            hero_id,
            num_seats,
            poker_game=poker_game,
        )
        mark_players_with_notes(self.database, stat_dict)
        winners, actions = self._mucked_data(hand_id, needs_mucked_data)
        positions = prefetched.get("positions", {}).get(_hand_key(hand_id))
        if positions is None:
            positions = self.database.get_hand_positions(hand_id)
        seat_players = prefetched.get("seat_players", {}).get(_hand_key(hand_id))
        if seat_players is None:
            seat_players = self.database.get_seat_players(hand_id)
        key = _hand_key(hand_id)
        min_stack = prefetched.get("min_stack", {}).get(key, None)
        if key not in prefetched.get("min_stack", {}):
            min_stack = self.database.get_table_min_stack_bb(hand_id)
        loaded_fields = {
            "table_info",
            "stat_dict",
            "positions",
            "seat_players",
            "table_stats",
            "cards",
            "hand_instance",
        }
        if needs_mucked_data:
            loaded_fields.update({"winners", "actions"})
        prepared = HudPreparedHand(
            hand_id=hand_id,
            table_info=table_info,
            stat_dict=stat_dict,
            positions=positions,
            seat_players=seat_players,
            table_stats={"live_min_stack_bb": min_stack},
            cards=self._cards(hand_id, poker_game, prefetched),
            boards=self._boards(hand_id, poker_game, prefetched),
            hand_instance=self._hand_instance(hand_id),
            winners=winners,
            actions=actions,
            loaded_fields=frozenset(loaded_fields),
        )
        self._attach_analytics(prepared)
        return prepared

    def _prefetch_primary_details(self, hand_ids: list[str]) -> dict:
        """Load positions/seat players/cards/min stack for a batch in bulk.

        Each detail costs one statement for the whole batch instead of one per
        hand (#680). A backend without a bulk method, or a failed bulk read,
        simply leaves the key absent and _read_hand falls back to the
        individual query, so this can only reduce round trips, never change
        what is read.
        """
        out: dict[str, Any] = {
            "positions": {},
            "seat_players": {},
            "cards": {},
            "common": {},
            "boards": {},
            "min_stack": {},
        }
        out["common_rows"] = None
        batch_reads = (
            ("positions", "get_hand_positions_many"),
            ("seat_players", "get_seat_players_many"),
            ("cards", "get_cards_many"),
            ("common", "get_common_cards_many"),
            ("boards", "get_board_cards_many"),
            ("min_stack", "get_table_min_stack_bb_many"),
        )
        for key, method_name in batch_reads:
            data = self._batched(hand_ids, method_name)
            if data is not None:
                out[key] = data
                if key == "common":
                    out["common_rows"] = {hand_key for hand_key, row in data.items() if row}
        return out

    def _handle_read_error(self, exc: BaseException) -> None:
        # PostgreSQL statement/lock timeouts leave the connection usable after
        # rollback, but continuing with eleven more tables could turn one
        # bounded 10-second wait into minutes. Abort this batch and let the UI
        # retry the latest notifications later.
        if getattr(exc, "sqlstate", None) in {"57014", "55P03"}:
            raise exc
        if is_connection_lost(self.database.backend, exc):
            raise exc
        with contextlib.suppress(Exception):
            self.database.connection.rollback()

    def _batched(self, hand_ids, method_name: str):
        """Call a bulk read if the backend has it and it returns a dict, else None.

        A failure gets the same treatment as any other read: a timeout or a lost
        connection aborts the batch, anything else is rolled back so the per-hand
        fallback does not run on an aborted PostgreSQL transaction.
        """
        method = getattr(self.database, method_name, None)
        if method is None:
            return None
        try:
            data = method(list(hand_ids))
        except Exception as exc:
            log.exception("Bulk HUD read %s failed; falling back to per-hand reads", method_name)
            self._handle_read_error(exc)
            return None
        return data if isinstance(data, dict) else None

    def _resolve_primary_hands(
        self,
        request: HudBatchReadRequest,
        hands: dict[str, HudPreparedHand],
        failed: list[str],
        progress_callback: Callable[[HudBatchSnapshot], None] | None,
    ) -> tuple[dict[str, str], list[str], int]:
        latest: dict[str, str] = {}
        unresolved: list[str] = []
        revision = 0
        # Resolve every hand's table in two statements for the whole batch
        # instead of two per hand (#680); a backend without the bulk methods
        # falls back to the per-hand reads.
        table_infos = self._batched(request.hand_ids, "get_table_info_many")
        site_hand_nos = self._batched(request.hand_ids, "get_site_hand_no_many")
        for hand_id in request.hand_ids:
            try:
                key = _hand_key(hand_id)
                table_info = table_infos.get(key) if table_infos is not None else self.database.get_table_info(hand_id)
            except Exception as exc:
                self._handle_read_error(exc)
                log.exception("HUD primary preload failed for hand %s", hand_id)
                failed.append(hand_id)
                continue
            if table_info is None:
                hands[_hand_key(hand_id)] = HudPreparedHand(hand_id=hand_id)
                unresolved.append(hand_id)
                continue
            if site_hand_nos is not None:
                site_hand_no = site_hand_nos.get(_hand_key(hand_id))
            else:
                site_hand_no = self.database.get_site_hand_no(hand_id)
            prepared = HudPreparedHand(
                hand_id=hand_id,
                table_info=table_info,
                # Carried this early so a Fast-Fold table can be tied to the
                # client window it was played on straight away. Without it the
                # loading HUD cannot be placed and the table waits for the full
                # snapshot, which costs it a hand or two.
                site_hand_no=site_hand_no,
                loaded_fields=frozenset({"table_info", "site_hand_no"}),
            )
            hands[_hand_key(hand_id)] = prepared
            latest[hud_temp_key(table_info)] = hand_id
            if progress_callback is not None:
                revision += 1
                with contextlib.suppress(Exception):
                    self.database.connection.rollback()
                progress_callback(
                    HudBatchSnapshot(
                        sequence=request.sequence,
                        requested_hand_ids=request.hand_ids,
                        primary_order=(hand_id,),
                        hands={_hand_key(hand_id): _snapshot_hand(prepared)},
                        site_rows={},
                        player_ids={},
                        hero={},
                        hero_ids={},
                        revision=revision,
                        final=False,
                        identity_only=True,
                    ),
                )
        return latest, unresolved, revision

    def _load_primary_hands(
        self,
        latest: dict[str, str],
        request: HudBatchReadRequest,
        contexts: dict[str, HudTableReadContext],
        hero_ids: dict[int, int],
        hands: dict[str, HudPreparedHand],
        failed: list[str],
        site_rows: dict[str, Any],
        player_ids: dict[tuple[str, str], int | None],
        hero: dict[int, str],
        progress_callback: Callable[[HudBatchSnapshot], None] | None,
        revision: int,
    ) -> tuple[set[str], int]:
        loaded_tables: set[str] = set()
        prefetched = self._prefetch_primary_details(list(latest.values()))
        # Most recently notified table first (#680): in a multi-table burst the
        # newest hand is almost always the table the player is acting on, and
        # the progress callback paints each hand as it is read, so reading it
        # first minimises the perceived delay on the active table. Every hand
        # is still read; only the order changes.
        for hand_id in reversed(list(latest.values())):
            table_info = hands[_hand_key(hand_id)].table_info
            if table_info is None:
                continue
            info = TableInfo.coerce(table_info)
            temp_key = hud_temp_key(info)
            context = contexts.get(temp_key)
            poker_game = context.poker_game if context else hud_poker_game(info.poker_game)
            params = context.hud_params if context else _new_table_params(request, info)
            needs_mucked = context.needs_mucked_data if context else self._needs_mucked_data(poker_game, info.game_type)
            try:
                hands[_hand_key(hand_id)] = self._read_hand(
                    hand_id,
                    table_info,
                    params,
                    poker_game,
                    hero_ids.get(info.site_id, -1),
                    needs_mucked,
                    prefetched,
                )
                loaded_tables.add(temp_key)
            except Exception as exc:
                self._handle_read_error(exc)
                failed.append(hand_id)
            if progress_callback is not None:
                revision += 1
                # End this table's transaction before asking Qt to paint it.
                # Besides releasing pooled slots early, this makes the emitted
                # Python objects immutable from the worker's point of view.
                with contextlib.suppress(Exception):
                    self.database.connection.rollback()
                progress_callback(
                    HudBatchSnapshot(
                        sequence=request.sequence,
                        requested_hand_ids=request.hand_ids,
                        primary_order=(hand_id,) if hand_id not in failed else (),
                        hands={_hand_key(hand_id): _snapshot_hand(hands[_hand_key(hand_id)])},
                        site_rows=site_rows,
                        player_ids=player_ids,
                        hero=hero,
                        hero_ids=hero_ids,
                        failed_hand_ids=(hand_id,) if hand_id in failed else (),
                        revision=revision,
                        final=False,
                    ),
                )
        return loaded_tables, revision

    def _bounded_secondary_tables(
        self,
        request: HudBatchReadRequest,
        updated_tables: set[str],
    ) -> tuple[HudTableReadContext, ...]:
        """The secondary tables this batch may refresh, honouring the P2 bound.

        ``max_secondary_tables_per_batch`` (hud param, default 0 = unbounded)
        caps how many secondary tables refresh per batch: the rest keep their
        previous statistics -- the same thing that happens today when a
        refresh fails -- so a burst at many tables cannot queue unbounded
        secondary work behind the active table's update (#680).
        """
        try:
            max_secondary = int(request.hud_params.get("max_secondary_tables_per_batch", 0) or 0)
        except (TypeError, ValueError):
            max_secondary = 0
        # Counted after the tables with nothing to do, so a table that just got its
        # primary refresh does not use up the cap.
        eligible = tuple(
            context for context in request.tables if context.temp_key not in updated_tables and context.last_hand_id
        )
        if 0 < max_secondary < len(eligible):
            # Round-robin so a capped batch does not starve the same tables:
            # rotate the starting offset on every batch (#680 P2).
            offset = self._secondary_offset % len(eligible)
            self._secondary_offset = (offset + max_secondary) % len(eligible)
            rotated = eligible[offset:] + eligible[:offset]
            return rotated[:max_secondary]
        return eligible

    def _load_secondary_hands(
        self,
        request: HudBatchReadRequest,
        updated_tables: set[str],
        hero_ids: dict[int, int],
        hands: dict[str, HudPreparedHand],
        failed: list[str],
    ) -> None:
        groups: dict[str, tuple[HudTableReadContext, int, list[HudPreparedHand]]] = {}
        for context in self._bounded_secondary_tables(request, updated_tables):
            try:
                table_info = self.database.get_table_info(context.last_hand_id)
                if table_info is None:
                    continue
                prepared = HudPreparedHand(
                    hand_id=context.last_hand_id,
                    table_info=table_info,
                    positions=self.database.get_hand_positions(context.last_hand_id),
                    seat_players=self.database.get_seat_players(context.last_hand_id),
                    loaded_fields=frozenset({"table_info", "positions", "seat_players"}),
                )
                hands[_hand_key(context.last_hand_id)] = prepared
                hero_id = hero_ids.get(context.site_id, -1)
                key = repr(
                    (
                        sorted(context.hud_params.items(), key=str),
                        hero_id,
                        context.num_seats,
                        context.poker_game,
                        context.game_type,
                    ),
                )
                if key not in groups:
                    groups[key] = (context, hero_id, [])
                groups[key][2].append(prepared)
            except Exception as exc:
                self._handle_read_error(exc)
                failed.append(context.last_hand_id)

        for context, hero_id, prepared_hands in groups.values():
            hand_ids = [prepared.hand_id for prepared in prepared_hands]
            try:
                self.database.init_hud_stat_vars(
                    context.hud_params["hud_days"],
                    context.hud_params["h_hud_days"],
                )
                stats = self.database.get_stats_from_hands(
                    hand_ids,
                    context.game_type,
                    context.hud_params,
                    hero_id,
                    context.num_seats,
                    poker_game=context.poker_game,
                )
            except Exception as exc:
                self._handle_read_error(exc)
                self._load_secondary_stats_individually(
                    context,
                    hero_id,
                    prepared_hands,
                    hands,
                    failed,
                )
                continue

            mark_players_with_notes(self.database, *stats.values())
            stats_by_key = {_hand_key(hand_id): value for hand_id, value in stats.items()}
            for prepared in prepared_hands:
                prepared.stat_dict = stats_by_key.get(_hand_key(prepared.hand_id), {})
                prepared.loaded_fields = prepared.loaded_fields | {"stat_dict"}
                self._attach_analytics(prepared)

    def _load_secondary_stats_individually(
        self,
        context: HudTableReadContext,
        hero_id: int,
        prepared_hands: list[HudPreparedHand],
        hands: dict[str, HudPreparedHand],
        failed: list[str],
    ) -> None:
        """Preserve the old best-effort fallback when a grouped query fails."""
        for prepared in prepared_hands:
            try:
                self.database.init_hud_stat_vars(
                    context.hud_params["hud_days"],
                    context.hud_params["h_hud_days"],
                )
                prepared.stat_dict = self.database.get_stats_from_hand(
                    prepared.hand_id,
                    context.game_type,
                    context.hud_params,
                    hero_id,
                    context.num_seats,
                    poker_game=context.poker_game,
                )
                mark_players_with_notes(self.database, prepared.stat_dict)
                prepared.loaded_fields = prepared.loaded_fields | {"stat_dict"}
                self._attach_analytics(prepared)
            except Exception as exc:
                self._handle_read_error(exc)
                hands.pop(_hand_key(prepared.hand_id), None)
                failed.append(prepared.hand_id)

    def read_batch(
        self,
        request: HudBatchReadRequest,
        progress_callback: Callable[[HudBatchSnapshot], None] | None = None,
    ) -> HudBatchSnapshot:
        """Read one coalesced batch and release its transaction before returning."""
        # A batch exists because new hands landed, so every analytics value it
        # would otherwise reuse is behind. Dropping the provider's cache here
        # keeps the within-batch deduplication -- many cells, one query -- while
        # never showing yesterday's rate on today's hand.
        provider, _bindings = self._analytics()
        if provider is not None:
            provider.invalidate("new HUD batch")
        contexts = {context.temp_key: context for context in request.tables}
        hands: dict[str, HudPreparedHand] = {}
        failed: list[str] = []
        site_rows: dict[str, Any] = {}
        player_ids: dict[tuple[str, str], int | None] = {}
        hero: dict[int, str] = {}
        hero_ids: dict[int, int] = {}

        try:
            with latency_profile.scope("hud_batch_resolve_primary"):
                latest, unresolved, revision = self._resolve_primary_hands(
                    request,
                    hands,
                    failed,
                    progress_callback,
                )
            site_rows, player_ids, hero, hero_ids = self._hero_data()
            primary_order = [*latest.values(), *unresolved]
            with latency_profile.scope("hud_batch_primary"):
                updated_tables, revision = self._load_primary_hands(
                    latest,
                    request,
                    contexts,
                    hero_ids,
                    hands,
                    failed,
                    site_rows,
                    player_ids,
                    hero,
                    progress_callback,
                    revision,
                )
            with latency_profile.scope("hud_batch_secondary"):
                self._load_secondary_hands(request, updated_tables, hero_ids, hands, failed)
        finally:
            with contextlib.suppress(Exception):
                self.database.connection.rollback()

        return HudBatchSnapshot(
            sequence=request.sequence,
            requested_hand_ids=request.hand_ids,
            primary_order=tuple(primary_order),
            hands=hands,
            site_rows=site_rows,
            player_ids=player_ids,
            hero=hero,
            hero_ids=hero_ids,
            failed_hand_ids=tuple(dict.fromkeys(failed)),
            revision=revision + 1 if progress_callback is not None else 0,
        )
