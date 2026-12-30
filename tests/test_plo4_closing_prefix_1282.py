"""Independent arithmetic and information-boundary checks for closing PLO4."""

import json
import os
from copy import deepcopy
from decimal import Decimal as D

import pytest

from fpdb_3_legacy.Hand import hand_factory
from fpdb_3_legacy.plo4_closing_prefix import (
    PrefixRefusal,
    export_closing_prefixes,
    extract_closing_prefix,
    prefix_bytes,
)
from tests.test_hand_review_payload import FIXTURES, parse
from tools.regenerate_hand_review_fixtures import make_hand

KEY = b"synthetic-fixture-key-1282"


def scenario(branch="fold", response="calls"):
    """BTN faces 20.2 after the blinds have finished acting."""
    flop = [
        ("SB", "bets", D("10.5"), False),
        ("BB", "raises", D("15.8"), D("26.3"), D("10.5"), False),
        ("BTN", "calls", D("26.3"), False),
        ("SB", "raises", D("20.2"), D("46.5"), D("15.8"), True),
    ]
    if branch != "pending":
        flop.append(("BB", "folds") if branch == "fold" else ("BB", "calls", D("20.2"), True))
    flop.append(("BTN", "calls", D("20.2"), True) if response == "calls" else ("BTN", "folds"))
    return make_hand(
        seats=[(1, "BTN"), (2, "SB"), (3, "BB")],
        stacks=dict.fromkeys(("BTN", "SB", "BB"), "50"),
        hero="BTN", sb="0.5", bb="1", small_blind="SB", big_blind="BB",
        preflop=[("BTN", "raises", D("2.5"), D("3.5"), D("1"), False),
                 ("SB", "calls", D("3"), False), ("BB", "calls", D("2.5"), False)],
        cards={"BTN": ["Ah", "Kh", "Qd", "Jc"]}, hand_id="synthetic-1282",
        category="omahahi", limit="pl", button=1, streets={"FLOP": flop},
        board={"FLOP": ["Ks", "9d", "6d"], "TURN": ["2c"], "RIVER": ["3c"]}, stored_id=42,
    )


def extract(hand):
    return extract_closing_prefix(hand, hero="BTN", key=KEY)


@pytest.mark.parametrize(("branch", "pot", "eligible"), [("fold", 10960, 2), ("call", 12980, 3)])
def test_closing_facts_and_response_invariance(branch, pot, eligible):
    hand = scenario(branch)
    result = extract(hand)
    facts = result.public
    assert result.database_hand_id == 42
    assert facts["gross_pot_cents"] == pot and facts["to_call_cents"] == 2020
    assert facts["pot_after_call_cents"] == pot + 2020
    assert sum(seat["eligible"] for seat in facts["seats"]) == eligible
    assert sum(seat["total_cents"] for seat in facts["seats"]) == pot
    assert facts["board"] == ["Ks", "9d", "6d"]
    assert facts["actions"][4]["added_cents"] == 2630
    assert facts["actions"][4]["to_cents"] == 2630
    changed = scenario(branch, "fold")
    changed.board["TURN"] = ["Ac"]
    changed.board["RIVER"] = ["Ad"]
    changed.join_holecards = lambda name, asList=True: ["Ah", "Kh", "Qd", "Jc"] if name == "BTN" else ["As"] * 4
    changed.collectees = {"SB": 999999}
    assert extract(changed) == result
    assert "synthetic-1282" not in repr(facts)
    assert set(facts) == {"schema", "version", "decision_id", "street", "actor", "flop_action_index", "board",
                          "hero_cards", "unit", "currency", "posts", "small_blind_cents", "big_blind_cents",
                          "gross_pot_cents", "to_call_cents", "pot_after_call_cents", "actions", "seats",
                          "legal_options"}


def test_pending_player_and_bad_raise_are_refused():
    with pytest.raises(PrefixRefusal, match="missing_or_unordered_actions"):
        extract(scenario("pending"))
    hand = scenario()
    hand.actions["FLOP"][1] = ("BB", "raises", D("26.3"), D("26.3"), D("10.5"), False)
    with pytest.raises(PrefixRefusal, match="ambiguous_amount"):
        extract(hand)


@pytest.mark.parametrize(("attribute", "reason"), [("runItTimes", "multiple_boards"),
                                                    ("cashOutAmounts", "cash_out"), ("bombPot", "unsupported_posts")])
def test_unsupported_hands(attribute, reason):
    hand = scenario()
    setattr(hand, attribute, {"SB": 1} if attribute == "cashOutAmounts" else 2)
    with pytest.raises(PrefixRefusal, match=reason):
        extract(hand)


def test_other_live_stack_and_short_call_are_refused():
    hand = scenario("call")
    hand.players[2][2] = "60"
    hand.actions["FLOP"][4] = ("BB", "calls", D("20.2"), False)
    with pytest.raises(PrefixRefusal, match="no_closing_decision"):
        extract(hand)
    short = deepcopy(scenario())
    short.players[0][2] = "49"
    with pytest.raises(PrefixRefusal, match="side_pot_or_return"):
        extract(short)


def test_reference_is_stable_and_keyed():
    hand = scenario()
    first = extract(hand)
    assert extract(hand) == first
    other = extract_closing_prefix(hand, hero="BTN", key=b"another-synthetic-key")
    assert other.public["decision_id"] != first.public["decision_id"]
    with pytest.raises(PrefixRefusal, match="missing_identity"):
        extract_closing_prefix(hand, hero="BTN", key=b"short")


@pytest.mark.parametrize("branch", ["fold", "call"])
def test_parsed_and_rebuilt_hands_match(importer, fresh_db, legacy_config, tmp_path, branch):
    relative = "review/plo4_closing_1282.txt"
    from fpdb_3_legacy.PokerStarsToFpdb import PokerStars

    source = (FIXTURES / relative).read_text()
    if branch == "call":
        source = source.replace("BB: folds", "BB: calls $20.20 and is all-in").replace("129.80", "150.00")
        source = source.replace("BB (big blind) folded on the Flop", "BB (big blind) showed [Ac Ad 7h 7s] and lost")
    path = tmp_path / "synthetic.txt"
    path.write_text(source)
    parsed = PokerStars(config=legacy_config, in_path=str(path), autostart=True).getProcessedHands()[0]
    expected = extract(parsed)
    importer.addImportFile(str(path), "PokerStars")
    assert importer.runImport()[0] == 1
    cursor = fresh_db.get_cursor()
    cursor.execute("SELECT id FROM Hands")
    hand_id = cursor.fetchone()[0]
    cursor.close()
    rebuilt = hand_factory(hand_id, legacy_config, fresh_db)
    actual = extract(rebuilt)
    assert actual.database_hand_id == hand_id
    assert actual.public == expected.public
    assert actual.public["gross_pot_cents"] == (10960 if branch == "fold" else 12980)


def test_scoped_export_is_deterministic_and_deduplicated():
    hands = {1: scenario(), 2: scenario(), 3: scenario("pending")}
    document, lookup = export_closing_prefixes([3, 2, 1, 1, 4], hands.get, hero="BTN", key=KEY)
    assert document["coverage"] == {
        "hands_in_scope": 4, "eligible": 2, "exported": 1,
        "skipped": {"duplicate_decision": 1, "duplicate_hand": 1, "missing_hand": 1,
                    "missing_or_unordered_actions": 1},
    }
    assert list(lookup.values()) == [1]
    again, _ = export_closing_prefixes([1, 1, 4, 3, 2], hands.get, hero="BTN", key=KEY)
    assert prefix_bytes(document) == prefix_bytes(again)


def test_readonly_local_command(importer, fresh_db, legacy_config, tmp_path):
    from tools.export_plo4_closing_prefix import main

    relative = "review/plo4_closing_1282.txt"
    importer.addImportFile(str(FIXTURES / relative), "PokerStars")
    assert importer.runImport()[0] == 1
    cursor = fresh_db.get_cursor()
    cursor.execute("SELECT id FROM Hands")
    hand_id = cursor.fetchone()[0]
    cursor.close()
    key, output, local = (tmp_path / name for name in ("key", "export.json", "local.json"))
    key.write_bytes(KEY)
    db_path = legacy_config.get_db_parameters()["db-databaseName"]
    args = ["--database", db_path, "--config", "HUD_config.xml", "--hand-id", str(hand_id),
            "--hero", "BTN", "--key-file", str(key), "--output", str(output), "--local-map", str(local)]
    assert main(args) == 0
    document = json.loads(output.read_bytes())
    assert document["coverage"]["exported"] == 1
    assert list(json.loads(local.read_bytes()).values()) == [hand_id]
    assert "98600001282" not in output.read_text()
    with pytest.raises(FileExistsError):
        main(args)


def test_pinned_public_fixture():
    from tools.regenerate_plo4_closing_fixture import MANIFEST, OUTPUT, build

    data, manifest = build()
    assert OUTPUT.read_bytes() == data
    assert MANIFEST.read_bytes() == manifest


def test_hero_scope_is_enforced():
    hand = scenario()
    with pytest.raises(PrefixRefusal, match="hero_outside_scope"):
        extract_closing_prefix(hand, hero="SB", key=KEY)


def test_postgresql_rebuilt_parity(tmp_path, legacy_config, monkeypatch):
    if "postgresql" not in os.environ.get("FPDB_1282_DATABASES", "").split(","):
        pytest.skip("dedicated PostgreSQL scratch database not requested")
    name = os.environ.get("FPDB_1282_POSTGRES_DB", "")
    if not name.startswith("fpdb_wave10_1282_"):
        pytest.fail("a dedicated fpdb_wave10_1282_ database is required")
    for field in ("DB", "PORT", "USER", "PASSWORD"):
        value = os.environ.get(f"FPDB_1282_POSTGRES_{field}")
        if value is None:
            pytest.fail(f"missing FPDB_1282_POSTGRES_{field}")
        monkeypatch.setenv(f"FPDB_POSTGRES_{field}", value)
    monkeypatch.setenv("FPDB_TEST_DATABASES", "postgresql")
    monkeypatch.setenv("FPDB_POSTGRES_HOST", "127.0.0.1")
    from fpdb_3_legacy.Importer import Importer
    from tests.test_wave10_backend_parity import _config, _open_scratch_database

    config = _config(tmp_path, "postgresql")
    database = _open_scratch_database(config)
    importer = Importer(caller=None, settings={"testData": False, "threads": 1}, config=config, sql=None)
    importer.database.disconnect()
    importer.database = database
    try:
        relative = "review/plo4_closing_1282.txt"
        expected = extract(parse(legacy_config, relative)).public
        importer.addImportFile(str(FIXTURES / relative), "PokerStars")
        assert importer.runImport()[0] == 1
        cursor = database.get_cursor()
        cursor.execute("SELECT id FROM Hands")
        hand_id = cursor.fetchone()[0]
        cursor.close()
        assert extract(hand_factory(hand_id, config, database)).public == expected
    finally:
        importer.close()
        database.disconnect()


def test_heads_up_big_blind_acts_first_on_flop():
    hand = make_hand(
        seats=[(1, "SB"), (2, "BB")], stacks={"SB": "3", "BB": "3"},
        hero="SB", sb="0.5", bb="1", small_blind="SB", big_blind="BB",
        preflop=[("SB", "calls", D("0.5"), False), ("BB", "checks")],
        cards={"SB": ["Ah", "Kh", "Qd", "Jc"]}, hand_id="synthetic-hu-1282",
        category="omahahi", limit="pl", button=1,
        streets={"FLOP": [("BB", "bets", D("2"), True), ("SB", "calls", D("2"), True)]},
        board={"FLOP": ["Ks", "9d", "6d"]}, stored_id=42,
    )
    result = extract_closing_prefix(hand, hero="SB", key=KEY)
    assert result.public["to_call_cents"] == 200
    assert result.public["gross_pot_cents"] == 400


def test_over_pot_open_is_refused():
    hand = scenario()
    hand.actions["PREFLOP"][0] = ("BTN", "raises", D("9"), D("10"), D("1"), False)
    with pytest.raises(PrefixRefusal, match="over_pot"):
        extract(hand)


def test_empty_export_reports_no_eligible_hands():
    document, lookup = export_closing_prefixes([1], lambda _: scenario("pending"), hero="BTN", key=KEY)
    assert document["decisions"] == [] and not lookup
    assert document["coverage"]["eligible"] == document["coverage"]["exported"] == 0
