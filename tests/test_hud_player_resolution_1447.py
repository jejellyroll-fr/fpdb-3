"""Player identities used by financial reports and the HUD must retain site scope."""

from types import SimpleNamespace
from unittest.mock import call

from tests.test_database_players import DummyPlayerDB


def test_report_player_lookup_resolves_site_skin_before_first_match():
    db = DummyPlayerDB()
    cursor = db.connection.cursor.return_value
    cursor.fetchone.return_value = None
    cursor.fetchall.side_effect = [[(41,), (42,)], [(42,)]]

    assert db.get_player_id(db.config, "PokerStars", "Alias") == 42
    assert cursor.execute.call_args_list[-1].args[1] == ("Alias", "PokerStars%", "PokerStars", "%")


def test_report_player_lookup_handles_ambiguous_and_missing_names():
    db = DummyPlayerDB()
    cursor = db.connection.cursor.return_value
    cursor.fetchone.return_value = None
    cursor.fetchall.side_effect = [[(41,), (42,)], [], []]

    assert db.get_player_id(db.config, "PokerStars", "Alias") == 41
    assert db.get_player_id(db.config, "PokerStars", "Absent") is None


def test_hud_profile_resolves_each_alias_without_crossing_rooms():
    db = DummyPlayerDB()
    db.sql.query["get_players_and_sites_by_name"] = "players_and_sites_by_name"
    cursor = db.connection.cursor.return_value
    cursor.fetchall.side_effect = [[(101,)], [(101,)], [], [(102, "PokerStars.FR"), (103, "Other"), (104, "Poker")]]
    profile = SimpleNamespace(aliases_by_site=lambda: {"PokerStars": ["HeroStars", "HeroAlias"]})

    assert db.get_hero_player_ids_by_site(profile) == {"PokerStars": [101, 102]}
    assert cursor.execute.call_args_list[-1] == call("players_and_sites_by_name", ("HeroAlias",))


def test_skin_resolution_rejects_short_room_prefix_and_accepts_regional_variants():
    db = DummyPlayerDB()
    db.sql.query["get_players_and_sites_by_name"] = "players_and_sites_by_name"
    cursor = db.connection.cursor.return_value
    cursor.fetchall.return_value = [(1, "Poker"), (2, "PokerStars.FR"), (3, "PokerStars"), (4, "Other")]
    assert db._resolve_alias_skin_ids("PokerStars", "Alias") == {2, 3}
    assert db._resolve_alias_skin_ids("PokerStars.FR", "Alias") == {2, 3}


def test_hud_hero_flag_fallback_and_legacy_alias_mapping():
    db = DummyPlayerDB()
    db.config.get_hero_aliases = lambda _site: []
    cursor = db.connection.cursor.return_value
    cursor.fetchall.return_value = [(77,), (78,)]

    assert db.get_hero_player_ids("PokerStars") == [77, 78]
    assert cursor.execute.call_args.args[1] == (1, True)

    db.config.get_hero_aliases = lambda _site: ["HeroStars", "HeroAlias"]
    assert db.getHeroIds({"HeroStars": 101, "HeroAlias": 102, "Other": 103}, "PokerStars") == [101, 102]


def test_named_pokerstars_skins_resolve_without_matching_unrelated_rooms():
    db = DummyPlayerDB()
    db.sql.query["get_players_and_sites_by_name"] = "players_and_sites_by_name"
    cursor = db.connection.cursor.return_value
    cursor.fetchall.return_value = [
        (1, "Poker"),
        (2, "PokerStars on Betfair"),
        (3, "PokerStars on Sky"),
        (4, "PokerStars on Paddy Power"),
        (5, "PokerStars on Sisal"),
        (6, "PokerStars on SNAI"),
        (7, "Other"),
    ]
    assert db._resolve_alias_skin_ids("PokerStars", "Alias") == {2, 3, 4, 5, 6}
    assert db._resolve_alias_skin_ids("PokerStars on Sky", "Alias") == {2, 3, 4, 5, 6}


def test_cake_room_aliases_keep_distinct_rooms_separate():
    db = DummyPlayerDB()
    db.sql.query["get_players_and_sites_by_name"] = "players_and_sites_by_name"
    cursor = db.connection.cursor.return_value
    cursor.fetchall.return_value = [
        (1, "Cake Poker"),
        (2, "Everygame Poker"),
        (3, "Juicy Stakes Poker"),
        (4, "Other"),
    ]
    assert db._resolve_alias_skin_ids("Cake", "Alias") == {1}
    assert db._resolve_alias_skin_ids("Everygame", "Alias") == {2}
    assert db._resolve_alias_skin_ids("Juicy Stakes", "Alias") == {3}
    assert db._resolve_alias_skin_ids("Cake Poker", "Alias") == {1}


def test_betonline_room_alias_resolves():
    db = DummyPlayerDB()
    db.sql.query["get_players_and_sites_by_name"] = "players_and_sites_by_name"
    db.connection.cursor.return_value.fetchall.return_value = [(1, "BetOnline"), (2, "Other")]
    assert db._resolve_alias_skin_ids("BetOnline Poker", "Alias") == {1}


def test_registered_room_aliases_resolve_in_both_directions():
    db = DummyPlayerDB()
    db.sql.query["get_players_and_sites_by_name"] = "players_and_sites_by_name"
    db.connection.cursor.return_value.fetchall.return_value = [
        (1, "Bwin Poker"),
        (2, "RedStar Poker"),
        (3, "Sportsbetting.ag Poker"),
        (4, "Other Poker"),
    ]
    for site, player_id in (("bwin", 1), ("RedStar", 2), ("SportsBetting.ag", 3)):
        assert db._resolve_alias_skin_ids(site, "Alias") == {player_id}
    db.connection.cursor.return_value.fetchall.return_value = [(1, "bwin"), (2, "RedStar"), (3, "SportsBetting.ag")]
    for site, player_id in (("Bwin Poker", 1), ("RedStar Poker", 2), ("Sportsbetting.ag Poker", 3)):
        assert db._resolve_alias_skin_ids(site, "Alias") == {player_id}


def test_registered_bwin_regional_names_resolve():
    db = DummyPlayerDB()
    db.sql.query["get_players_and_sites_by_name"] = "players_and_sites_by_name"
    db.connection.cursor.return_value.fetchall.return_value = [
        (1, "Bwin.it Poker"),
        (2, "Bwin.es Poker"),
        (3, "Bwin.de Poker"),
        (4, "Other Poker"),
    ]
    assert db._resolve_alias_skin_ids("bwin", "Alias") == {1, 2, 3}
    assert db._resolve_alias_skin_ids("Bwin.it Poker", "Alias") == {1}


def test_report_does_not_borrow_a_generic_bwin_account_for_a_regional_selection(monkeypatch):
    db = DummyPlayerDB()
    monkeypatch.setattr(db, "_stands_for_hero_aliases", lambda *_: False)
    monkeypatch.setattr(db, "_resolve_alias_ids", lambda *_: set())
    monkeypatch.setattr(db, "_resolve_alias_skin_ids", lambda *_: {42})
    assert db.get_selected_player_ids("Bwin.it Poker", "Alias") == []
    assert db.get_selected_player_ids("Bwin Poker", "Alias") == [42]
