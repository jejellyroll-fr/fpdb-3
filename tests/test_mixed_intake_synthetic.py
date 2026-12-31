"""Independently authored controls for mixed rotations and safe masking (#1619)."""

from __future__ import annotations

import json
import random
from pathlib import Path
from types import SimpleNamespace

import pytest

from fpdb_3_legacy import anonymize_hh
from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.Exceptions import FpdbHandPartial
from fpdb_3_legacy.Hand import Hand
from fpdb_3_legacy.hand_provenance import SourceDeclaration, SourceKind
from fpdb_3_legacy.Importer import Importer
from fpdb_3_legacy.PokerStarsToFpdb import PokerStars
from tests.test_cache_rebuild import _assert_same_rows, _config, _rows
from tools.replayer_certification.hand_text import HandText, Table
from tools.replayer_certification.hands import MIXED_PLAYERS, _short_board_hand, _short_stud_hand


def _draw_hand(table: Table) -> str:
    hand = HandText(table, dict.fromkeys(MIXED_PLAYERS, 30000))
    hand.blinds("alice", "bob", (50, 100))
    hand.deal("2c 3d 4s 7h Kd", "*** DEALING HANDS ***")
    hand.fold("carol", "dave", "erin", "frank")
    hand.call("alice")
    hand.check("bob")
    hand.draw_street("FIRST DRAW")
    hand.discard("alice", 1, "Kd", "2c 3d 4s 7h", "9s")
    hand.discard("bob", 0)
    hand.check("alice", "bob")
    hand.draw_street("SECOND DRAW")
    hand.discard("alice", 0)
    hand.discard("bob", 1)
    hand.bet("alice", 200)
    hand.call("bob")
    hand.draw_street("THIRD DRAW")
    hand.discard("alice", 0)
    hand.discard("bob", 0)
    hand.bet("alice", 200)
    hand.fold("bob")
    hand.uncalled()
    return hand.collect(["alice"])


def _rotation() -> list[str]:
    # Each source hand is written independently. The repeated tournament ID and
    # game header exercise parser dispatch while all player identities are invented.
    games = (
        "Razz Limit",
        "7 Card Stud Limit",
        "7 Card Stud Hi/Lo Limit",
        "Omaha Limit",
        "Triple Draw 2-7 Lowball Limit",
        "Hold'em Limit",
    )
    rng = random.Random(1619)  # nosec B311  # nosemgrep  # deterministic invented cards
    histories = []
    for index, game in enumerate(games):
        table = Table(990001 + index, game, (100, 200), 6, 1, tournament=990000, mixed="8-Game")
        if game.startswith("Triple Draw"):
            histories.append(_draw_hand(table))
            continue
        hand = HandText(table, dict.fromkeys(MIXED_PLAYERS, 30000))
        play = _short_stud_hand if "Stud" in game or game.startswith("Razz") else _short_board_hand
        histories.append(play(hand, rng, hero_wins=True))
    return histories


def _parse(path: Path, config):
    parser = PokerStars(config=config, in_path=str(path), autostart=True)
    assert not parser.numErrors
    assert not parser.numPartial
    return list(parser.getProcessedHands())


def _facts(hand):
    hand.stats.getStats(hand)
    return (
        dict(hand.gametype),
        dict(hand.actions),
        dict(hand.discards),
        dict(hand.holecards),
        dict(hand.board),
        [(row.player, row.street, row.response, row.to_call, row.pot_before) for row in hand.stats.getSituations()],
    )


def test_synthetic_rotations_match_separate_imports_and_a_return_to_the_first_game(
    tmp_path: Path, legacy_config
) -> None:
    histories = _rotation()
    histories.append(histories[0].replace("Hand #990001", "Hand #990099"))
    combined = tmp_path / "rotation.txt"
    combined.write_text("\n".join(histories), encoding="utf-8")
    together = _parse(combined, legacy_config)
    assert len(together) == len(histories)
    assert [hand.gametype["category"] for hand in together] == [
        "razz",
        "studhi",
        "studhilo",
        "omahahi",
        "27_3draw",
        "holdem",
        "razz",
    ]
    # The first voluntary decision after each switch is independently
    # recorded here. Antes, bring-ins and blinds remain forced actions.
    expected_first = [
        ("bob", "raise", 20000),
        ("frank", "fold", 20000),
        ("carol", "raise", 20000),
        ("dave", "call", 20000),
        ("carol", "fold", 20000),
        ("dave", "call", 20000),
        ("bob", "raise", 20000),
    ]
    for index, (history, hand) in enumerate(zip(histories, together, strict=True)):
        path = tmp_path / f"single-{index}.txt"
        path.write_text(history, encoding="utf-8")
        (single,) = _parse(path, legacy_config)
        assert _facts(hand) == _facts(single)
        first = hand.stats.getSituations()[0]
        assert (first.player, first.response, first.to_call) == expected_first[index]
    assert together[4].discards["DRAWONE"] == {"alice": {"Kd"}}
    for index in (0, 1, 2, 3, 5, 6):
        assert not any(together[index].discards.values())


def test_synthetic_rotation_import_duplicate_and_rebuild(tmp_path: Path) -> None:
    source = tmp_path / "rotation.txt"
    source.write_text("\n".join(_rotation()), encoding="utf-8")
    directory = tmp_path / "database"
    directory.mkdir()
    config = _config(directory)
    Database(config).recreate_tables()
    for _ in range(2):
        importer = Importer(caller=None, settings={"testData": False, "threads": 1}, config=config, sql=None)
        importer.database = Database(config)
        # The rotation is a controlled synthetic native-format input.
        importer.addImportFile(
            str(source), "auto", source_declaration=SourceDeclaration("PokerStars.COM", SourceKind.NATIVE)
        )
        importer.runImport()
    db = Database(config)
    cursor = db.get_cursor()
    cursor.execute("SELECT siteHandNo FROM Hands ORDER BY siteHandNo")
    assert [str(row[0]) for row in cursor.fetchall()] == [str(n) for n in range(990001, 990007)]
    # Check every stored action, including forced money and exchanges, against
    # the independently parsed source. The game is joined per hand.
    expected = []
    for hand in _parse(source, config):
        hand.stats.getStats(hand)
        for action in hand.stats.getHandsActions().values():
            expected.append(
                (
                    str(hand.handid),
                    hand.gametype["category"],
                    action["player"],
                    action["street"],
                    action["actionNo"],
                    action["actionType"],
                    action["amount"],
                    action["numDiscarded"],
                    action["toCall"],
                    action["potBefore"],
                )
            )
    cursor.execute(
        """SELECT h.siteHandNo, g.category, p.name, a.street, a.actionNo, a.actionType,
                  a.amount, a.numDiscarded, a.toCall, a.potBefore
           FROM HandsActions a JOIN Hands h ON h.id = a.handId
           JOIN Gametypes g ON g.id = h.gametypeId JOIN Players p ON p.id = a.playerId
           ORDER BY h.siteHandNo, a.actionNo"""
    )
    stored = [(str(row[0]), *row[1:]) for row in cursor.fetchall()]
    assert stored == expected
    imported = _rows(db, "HudCache")
    assert imported
    db.rebuild_cache(None, None, "HudCache")
    _assert_same_rows(_rows(db, "HudCache"), imported)
    db.disconnect()


def test_mapping_rejects_colliding_aliases_without_writing(tmp_path: Path) -> None:
    mapping = tmp_path / "mapping.json"
    mapping.write_text(json.dumps({"names": {"source-one": "alice", "source-two": "alice"}}), encoding="utf-8")
    with pytest.raises(ValueError, match="same alias"):
        anonymize_hh.Mapping.load(mapping)


def test_hero_assignment_cannot_reuse_another_players_alias() -> None:
    mapping = anonymize_hh.Mapping(names={"previous": "Hero"})
    with pytest.raises(ValueError, match="same alias"):
        mapping.add_name("new-hero", hero=True)
    assert mapping.names == {"previous": "Hero"}


def test_mapping_rejects_real_names_used_as_aliases(tmp_path: Path) -> None:
    path = tmp_path / "mapping.json"
    path.write_text(json.dumps({"names": {"source-one": "source-two", "source-two": "alice"}}), encoding="utf-8")
    with pytest.raises(ValueError, match="real name"):
        anonymize_hh.Mapping.load(path)


def test_new_source_name_cannot_equal_a_previous_alias() -> None:
    mapping = anonymize_hh.Mapping(names={"source-one": "alice"})
    with pytest.raises(ValueError, match="real name"):
        mapping.add_name("alice")
    assert mapping.names == {"source-one": "alice"}


def test_existing_nonhero_alias_cannot_silently_hide_a_hero_role() -> None:
    mapping = anonymize_hh.Mapping(names={"source-one": "alice", "source-two": "Hero"})
    with pytest.raises(ValueError, match="conflicting hero role"):
        mapping.add_name("source-one", hero=True)
    assert mapping.names == {"source-one": "alice", "source-two": "Hero"}


@pytest.mark.parametrize("reverse", [False, True])
def test_batch_reserves_later_source_names_before_assigning_aliases(tmp_path: Path, reverse: bool) -> None:
    history = _rotation()[0]
    for index, name in enumerate(("alice", "bob", "carol", "dave", "erin", "frank")):
        history = history.replace(name, f"source{index}")
    other = history.replace("Hand #990001", "Hand #990099").replace("source1", "alice")
    paths = [tmp_path / "first.txt", tmp_path / "second.txt"]
    for path, content in zip(paths, (history, other), strict=True):
        path.write_text(content, encoding="utf-8")
    if reverse:
        paths.reverse()
    mapping = tmp_path / "mapping.json"
    anonymize_hh.run("PokerStars", paths, tmp_path / "out", mapping)
    names = json.loads(mapping.read_text(encoding="utf-8"))["names"]
    assert names["source1"] != "alice"
    assert "alice" in names


def test_debugger_reserves_event_names_before_masking() -> None:
    text, leftovers = anonymize_hh.anonymize_text(
        "RealName folds\nalice joins the table at seat #3\n", "PokerStars", ["RealName"]
    )
    assert not leftovers
    assert "RealName" not in text
    assert "alice" not in text


@pytest.mark.parametrize("changed", ["currency", "winningHand"])
def test_duplicate_ids_compare_full_game_and_showdown(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, changed: str
) -> None:
    base = dict(
        handid="990001",
        tourNo="990000",
        gametype={"category": "razz", "currency": "USD"},
        players=[],
        actions={},
        board={},
        holecards={},
        discards={},
        collectees={},
        collected=[],
        winningHand={},
        hero=None,
    )
    second = dict(base)
    if changed == "currency":
        second["gametype"] = {"category": "razz", "currency": "EUR"}
    else:
        second["winningHand"] = {"source": ["Ac"]}
    hands = iter((SimpleNamespace(**base), SimpleNamespace(**second)))
    monkeypatch.setattr(anonymize_hh, "_parse", lambda *_: anonymize_hh.Parsed([next(hands)], [], 0))
    paths = [tmp_path / "first.txt", tmp_path / "second.txt"]
    for path in paths:
        path.write_text("synthetic", encoding="utf-8")
    with pytest.raises(ValueError, match="conflicting"):
        anonymize_hh.run("PokerStars", paths, tmp_path / "out", tmp_path / "mapping.json")


def test_real_parser_rejects_a_collapsed_seat_alias_before_export(tmp_path: Path) -> None:
    source = tmp_path / "synthetic.txt"
    source.write_text(_rotation()[0].replace("bob", "alice"), encoding="utf-8")
    out, mapping = tmp_path / "out", tmp_path / "mapping.json"
    with pytest.raises(ValueError, match="conflicting seat identities"):
        anonymize_hh.run("PokerStars", [source], out, mapping)
    assert not out.exists()
    assert not mapping.exists()


@pytest.mark.parametrize("separate_files", [False, True])
def test_reused_hand_id_with_different_game_is_quarantined(tmp_path: Path, separate_files: bool) -> None:
    histories = _rotation()[:2]
    histories[1] = histories[1].replace("Hand #990002", "Hand #990001")
    if separate_files:
        paths = [tmp_path / f"hand-{index}.txt" for index in range(2)]
        for path, history in zip(paths, histories, strict=True):
            path.write_text(history, encoding="utf-8")
    else:
        paths = [tmp_path / "rotation.txt"]
        paths[0].write_text("\n".join(histories), encoding="utf-8")
    out, mapping = tmp_path / "out", tmp_path / "mapping.json"
    with pytest.raises(ValueError, match="conflicting game or tournament identities"):
        anonymize_hh.run("PokerStars", paths, out, mapping)
    assert not out.exists()
    assert not mapping.exists()


def test_reused_hand_id_with_conflicting_seats_is_quarantined(tmp_path: Path) -> None:
    history = _rotation()[0]
    paths = [tmp_path / "first.txt", tmp_path / "second.txt"]
    paths[0].write_text(history, encoding="utf-8")
    paths[1].write_text(history.replace("Seat 1: alice (30000", "Seat 1: alice (31000"), encoding="utf-8")
    out, mapping = tmp_path / "out", tmp_path / "mapping.json"
    with pytest.raises(ValueError, match="conflicting hand contents"):
        anonymize_hh.run("PokerStars", paths, out, mapping)
    assert not out.exists()
    assert not mapping.exists()


def test_masked_rotation_preserves_seats_and_actions_across_hands(tmp_path: Path, legacy_config) -> None:
    source = tmp_path / "synthetic.txt"
    source.write_text("\n".join(_rotation()), encoding="utf-8")
    out, mapping = tmp_path / "out", tmp_path / "mapping.json"
    anonymize_hh.run("PokerStars", [source], out, mapping)
    names = json.loads(mapping.read_text(encoding="utf-8"))["names"]
    assert len(set(names.values())) == len(names)
    original = _parse(source, legacy_config)
    masked = _parse(out / source.name, legacy_config)
    for before, after in zip(original, masked, strict=True):
        assert [[seat, names[name], *rest] for seat, name, *rest in before.players] == after.players
        for street, actions in before.actions.items():
            assert [(names[action[0]], *action[1:]) for action in actions] == after.actions[street]
        assert {names[name]: amount for name, amount in before.collectees.items()} == after.collectees


def _observed_hand(observer):
    import weakref

    class Owner:
        def __init__(self):
            self.seat_observer = observer

    owner = Owner()
    hand = Hand.__new__(Hand)
    hand._seat_observer_owner = weakref.ref(owner)
    hand.seat_observation_token = object()
    hand.players = []
    hand.stacks = {}
    hand.sitout = set()
    hand.actionStreets = []
    hand.pot = SimpleNamespace(addPlayer=lambda _name: None)
    hand.handid = "synthetic"
    return hand, owner


@pytest.mark.parametrize("second", [(2, "one"), (1, "two")])
def test_conflicting_seats_are_quarantined_even_when_the_parser_returns_a_hand(tmp_path: Path, second) -> None:
    def converter(**kwargs):
        hand, _owner = _observed_hand(kwargs["seat_observer"])
        hand.addPlayer(1, "one", "100")
        try:
            hand.addPlayer(*second, "100")
        except FpdbHandPartial:
            pass  # The converter may catch a rejected seat.
        return SimpleNamespace(numErrors=0, numPartial=0, getProcessedHands=lambda: [hand])

    original = Hand.addPlayer
    with pytest.raises(ValueError, match="conflicting seat identities") as error:
        anonymize_hh._parse(converter, None, tmp_path / "synthetic.txt")
    assert Hand.addPlayer is original
    assert "one" not in str(error.value)
    assert "two" not in str(error.value)


def test_reseating_across_hands_is_not_an_alias_collision(tmp_path: Path) -> None:
    def converter(**kwargs):
        hands_and_owners = [_observed_hand(kwargs["seat_observer"]) for _ in range(2)]
        hands = [hand for hand, _owner in hands_and_owners]
        for hand, names in zip(hands, (("one", "two"), ("two", "one")), strict=True):
            for seat, name in enumerate(names, 1):
                hand.addPlayer(seat, name, "100")
        return SimpleNamespace(numErrors=0, numPartial=0, getProcessedHands=lambda: hands)

    original = Hand.addPlayer
    assert len(anonymize_hh._parse(converter, None, tmp_path / "synthetic.txt").hands) == 2
    assert Hand.addPlayer is original


@pytest.mark.parametrize("summary_first", [True, False])
def test_summary_and_history_share_hero_in_either_order(tmp_path: Path, summary_first: bool) -> None:
    summary = tmp_path / "summary.txt"
    summary.write_text("  1: alice (France), $3.00 (100%)\n  2: bob (Belgium),\n", encoding="utf-8")
    history = tmp_path / "history.txt"
    history.write_text(_rotation()[0], encoding="utf-8")
    inputs = [summary, history] if summary_first else [history, summary]
    mapping = tmp_path / "mapping.json"
    out = tmp_path / "out"

    anonymize_hh.run("PokerStars", inputs, out, mapping)

    names = json.loads(mapping.read_text(encoding="utf-8"))["names"]
    assert names["alice"] == "Hero"
    assert names["bob"] != "Hero"
    assert "1: Hero (France)" in (out / summary.name).read_text(encoding="utf-8")
    assert "Dealt to Hero [" in (out / history.name).read_text(encoding="utf-8")


@pytest.mark.parametrize("explicit_hero", [None, "alice"])
def test_conflicting_batch_heroes_still_refuse_export(tmp_path: Path, explicit_hero: str | None) -> None:
    first, second = tmp_path / "first.txt", tmp_path / "second.txt"
    first.write_text(_rotation()[0], encoding="utf-8")
    second.write_text(_rotation()[1].replace("alice", "Casey"), encoding="utf-8")
    mapping = tmp_path / "mapping.json"
    out = tmp_path / "out"

    with pytest.raises(ValueError, match="same alias"):
        anonymize_hh.run("PokerStars", [first, second], out, mapping, hero=explicit_hero)
    assert not out.exists()
    assert not mapping.exists()
