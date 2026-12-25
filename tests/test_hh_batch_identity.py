"""Batch-wide identities of the hand-history anonymizer (#1627).

Every hand is synthetic and goes through the real PokerStars converter, which
alone says who the hero is. ``_scan`` stands in for a room policy's ``scan``:
it reads the seating exactly as written.
"""

# An assertion names the empty value it expects.
# pylint: disable=use-implicit-booleaness-not-comparison

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path

import pytest

from fpdb_3_legacy.anonymize_hh import HERO, _temp_config
from fpdb_3_legacy.hh_batch.contracts import ConvertedHand, IdentityPlan, Severity, SourceFacts, blocks
from fpdb_3_legacy.hh_batch.identity import HERO_ALIAS, name_key, resolve_identities
from fpdb_3_legacy.parser_registry import get_parser_class
from tests.helpers import hh_synthetic

PLAYERS = hh_synthetic.PLAYERS  # Alice, Bob, Charlie, David, Emma
THIRD_STREET = {"Alice": "Ad", "Bob": "Jh", "Charlie": "5c 9s Kh", "David": "Qd", "Emma": "8d"}
STUD_GAMES = ("7 Card Stud", "Razz", "7 Card Stud Hi/Lo")


# --- synthetic hands -------------------------------------------------------


def _head(number: int, game: str, table: str, players: Sequence[str], seats: Sequence[int], *, button: int | None):
    sitting = f" Seat #{button} is the button" if button else ""
    return (
        f"PokerStars Hand #8800000{number:05d}: Tournament #9900000001, $10+$1 USD {game} - Level I (20/40)"
        f" - 2024/01/15 12:{number % 60:02d}:00 ET\n"
        f"Table '9900000001 {table}' 8-max{sitting}\n"
    ) + "".join(f"Seat {seat}: {name} (1500 in chips)\n" for seat, name in zip(seats, players, strict=True))


def _summary(players: Sequence[str], seats: Sequence[int], winner: str, pot: int, board: str = "") -> str:
    lines = "".join(
        f"Seat {seat}: {name} collected ({pot})\n" if name == winner else f"Seat {seat}: {name} folded\n"
        for seat, name in zip(seats, players, strict=True)
    )
    return f"*** SUMMARY ***\nTotal pot {pot} | Rake 0\n{board}{lines}"


def stud(
    number: int,
    *,
    game: str = "7 Card Stud",
    players: Sequence[str] = PLAYERS,
    seats: Sequence[int] | None = None,
    hero: str = "Charlie",
    hero_line: int | None = None,
    table: str = "3",
) -> str:
    """A hand played to the river by the hero and one opponent, cumulative deals."""
    seats = seats or range(1, len(players) + 1)
    others = [name for name in players if name != hero]
    villain = others[0]
    ups = dict(zip(others, ("Ad", "Jh", "Qd", "8d", "7h", "6s", "2s"), strict=False))
    order = [name for name in players if name != hero]
    order.insert(players.index(hero) if hero_line is None else hero_line, hero)
    deals = "".join(f"Dealt to {name} [{'5c 9s Kh' if name == hero else ups[name]}]\n" for name in order)
    pot = 5 * len(players) + 20
    later = (
        ("4th STREET", "Ad", "2c", "5c 9s Kh", "2d"),
        ("5th STREET", "Ad 2c", "3c", "5c 9s Kh 2d", "3s"),
        ("6th STREET", "Ad 2c 3c", "6h", "5c 9s Kh 2d 3s", "4c"),
    )
    body = "".join(f"{name}: posts the ante 5\n" for name in players)
    body += f"*** 3rd STREET ***\n{deals}{villain}: brings in for 10\n"
    body += "".join(f"{name}: folds\n" for name in others[1:])
    body += f"{hero}: calls 10\n"
    for street, shown, up, held, mine in later:
        body += (
            f"*** {street} ***\nDealt to {villain} [{shown}] [{up}]\nDealt to {hero} [{held}] [{mine}]\n"
            f"{villain}: checks\n{hero}: checks\n"
        )
    body += (
        f"*** RIVER ***\nDealt to {hero} [5c 9s Kh 2d 3s 4c] [Qc]\n{villain}: checks\n{hero}: bets 20\n"
        f"{villain}: folds\nUncalled bet (20) returned to {hero}\n{hero} collected {pot} from pot\n"
        f"{hero}: doesn't show hand\n"
    )
    title = f"HORSE ({game} Limit)"
    return _head(number, title, table, players, seats, button=None) + body + _summary(players, seats, hero, pot)


def flop(
    number: int,
    *,
    game: str = "HORSE (Hold'em Limit)",
    cards: str = "As Kd",
    players: Sequence[str] = PLAYERS,
    seats: Sequence[int] | None = None,
    hero: str | None = "Charlie",
    table: str = "3",
    sitting_out: str | None = None,
) -> str:
    """Blinds, everyone folds to the big blind (a walk). ``hero=None``: no private deal."""
    seats = seats or range(1, len(players) + 1)
    small, big = players[0], players[1]
    head = _head(number, game, table, players, seats, button=seats[-1])
    if sitting_out:
        head = head.replace(f"{sitting_out} (1500 in chips)\n", f"{sitting_out} (1500 in chips) is sitting out\n")
    body = f"{small}: posts small blind 10\n{big}: posts big blind 20\n*** HOLE CARDS ***\n"
    if hero:
        body += f"Dealt to {hero} [{cards}]\n"
    body += "".join(f"{name}: folds\n" for name in (*players[2:], small))
    body += f"Uncalled bet (10) returned to {big}\n{big} collected 20 from pot\n{big}: doesn't show hand\n"
    return head + body + _summary(players, seats, big, 20)


def omaha8(number: int, **kwargs) -> str:
    return flop(number, game="HORSE (Omaha Hi/Lo Limit)", cards="Ah 2h Kc Qs", **kwargs)


def triple_draw(
    number: int, *, players: Sequence[str] = PLAYERS, hero: str | None = "Charlie", table: str = "3"
) -> str:
    seats = range(1, len(players) + 1)
    small, big, *rest = players
    game = "8-Game (Triple Draw 2-7 Lowball Limit)"
    body = f"{small}: posts small blind 10\n{big}: posts big blind 20\n*** DEALING HANDS ***\n"
    if hero:
        body += f"Dealt to {hero} [2c 3d 4h 9s Kc]\n"
    body += "".join(f"{name}: folds\n" for name in rest if name != hero)
    body += f"{small}: calls 10\n"
    body += f"{hero}: calls 20\n" if hero and hero != big else ""
    body += f"{big}: checks\n*** FIRST DRAW ***\n{small}: discards 1 card\n{big}: discards 2 cards\n"
    if hero:
        body += f"{hero}: discards 2 cards\nDealt to {hero} [2c 3d 4h] [5s 7c]\n"
    winner = hero or big
    pot = 60 if hero and hero != big else 40
    body += f"{small}: checks\n{big}: checks\n" if winner != big else f"{small}: checks\n"
    body += f"{winner}: bets 20\n{small}: folds\n"
    if winner != big:
        body += f"{big}: folds\n"
    body += f"Uncalled bet (20) returned to {winner}\n{winner} collected {pot} from pot\n{winner}: doesn't show hand\n"
    return (
        _head(number, game, table, players, seats, button=len(players)) + body + _summary(players, seats, winner, pot)
    )


# --- the two readings of a file --------------------------------------------

_SEAT_LINE = re.compile(r"^Seat (\d+): (.*) \(\$?[\d.]+ in chips\)(?: is sitting out)?$", re.MULTILINE)
_JOIN_LINE = re.compile(r"^(.+?) joins the table at seat #\d+$", re.MULTILINE)


def _scan(hands: Sequence[str]) -> SourceFacts:
    seats = tuple(
        tuple((int(seat), name) for seat, name in _SEAT_LINE.findall(hand.split("*** SUMMARY ***")[0]))
        for hand in hands
    )
    names = dict.fromkeys(name for hand in seats for _, name in hand)
    names.update(dict.fromkeys(name for hand in hands for name in _JOIN_LINE.findall(hand)))
    return SourceFacts(seats=seats, names=tuple(names), hands=len(hands))


@pytest.fixture(scope="module")
def read(tmp_path_factory):
    """``read(hands)`` -> (SourceFacts, converted hands, hands the converter failed on)."""
    directory = tmp_path_factory.mktemp("identity")
    config = _temp_config(directory)
    converter = get_parser_class("PokerStars")
    path = Path(directory) / "synthetic.txt"

    def _read(hands: Sequence[str], *, failures: int = 0):
        path.write_text("\n\n\n".join(hands) + "\n\n\n", encoding="utf-8")
        # The converter alone: these tests feed it collisions that the CLI refuses earlier.
        parsed = converter(config=config, in_path=str(path), autostart=True)
        converted_hands = parsed.getProcessedHands()
        assert parsed.numErrors + parsed.numPartial == failures
        assert len(converted_hands) == len(hands) - failures
        converted = tuple(
            ConvertedHand(
                hand_id=hand.handid,
                hero=hand.hero or None,
                seats=tuple((int(player[0]), player[1]) for player in hand.players),
                dealt=tuple(sorted(hand.dealt)),
            )
            for hand in converted_hands
        )
        return _scan(hands), converted

    return _read


def resolve(*files, **kwargs) -> IdentityPlan:
    return resolve_identities([facts for facts, _ in files], [converted for _, converted in files], **kwargs)


def codes(plan: IdentityPlan, severity: Severity = Severity.BLOCKER) -> list[str]:
    return sorted({finding.code for finding in plan.findings if finding.severity is severity})


def assert_safe(plan: IdentityPlan, *source_names: str) -> None:
    """Two players never share a label, and a label is never somebody's name."""
    labels = [name_key(alias) for alias in plan.aliases.values()]
    assert len(labels) == len(set(labels))
    assert not set(labels) & {name_key(name) for name in (*plan.aliases, *source_names)}


def assert_clean(plan: IdentityPlan, hero: str, names: Sequence[str]) -> None:
    assert codes(plan) == []
    assert plan.hero == hero
    assert set(plan.aliases) == set(names)
    assert plan.aliases[hero] == HERO_ALIAS
    assert_safe(plan)


# --- mandatory regression: exposed cards do not make heroes ----------------


@pytest.mark.parametrize("hero_line", [0, 2, 4], ids=["first", "middle", "last"])
def test_horse_third_street_has_one_hero_and_four_opponents(read, hero_line):
    lines = [f"Dealt to {name} [{cards}]\n" for name, cards in THIRD_STREET.items()]
    moved = lines[:2] + lines[3:]
    moved.insert(hero_line, lines[2])
    hand = hh_synthetic.STUD_HI_HAND.replace("".join(lines), "".join(moved))
    assert "".join(moved) in hand

    facts, converted = read([hand, hh_synthetic.HOLDEM_HAND, hh_synthetic.OMAHA_HILO_HAND])
    plan = resolve((facts, converted))

    assert [hand.hero for hand in converted] == ["Charlie"] * 3
    assert [hand.dealt for hand in converted] == [("Charlie",)] * 3
    assert_clean(plan, "Charlie", PLAYERS)
    assert plan.aliases == {
        "Alice": "Villain1",
        "Bob": "Villain2",
        "Charlie": "Hero",
        "David": "Villain3",
        "Emma": "Villain4",
    }
    assert plan.findings == ()


def test_hero_label_matches_the_fixture_engine():
    assert HERO_ALIAS == HERO


# --- stability across variants, streets, seats and tables ------------------


def test_every_variant_keeps_one_hero_and_stable_identities(read):
    rotated = ("David", "Emma", "Alice", "Bob", "Charlie")
    moved = ("Charlie", "Fiona", "Alice", "Emma", "Bob")  # David left, Fiona joined
    files = (
        read([stud(1, game=game) for game in STUD_GAMES]),
        read([flop(4), omaha8(5, players=rotated), triple_draw(6, players=rotated)]),
        read([stud(7, players=moved, seats=(1, 3, 4, 6, 8), table="9"), flop(8, players=moved, table="9")]),
    )

    plan = resolve(*files)

    assert {hand.hero for _, converted in files for hand in converted} == {"Charlie"}
    assert_clean(plan, "Charlie", (*PLAYERS, "Fiona"))
    assert plan.findings == ()


@pytest.mark.parametrize("game", STUD_GAMES)
def test_cumulative_stud_streets_do_not_add_heroes(read, game):
    facts, converted = read([stud(1, game=game, hero_line=4)])

    assert converted[0].dealt == ("Charlie",)
    assert_clean(resolve((facts, converted)), "Charlie", PLAYERS)


def test_triple_draw_replacement_lines_keep_the_hero(read):
    facts, converted = read([triple_draw(1)])

    assert converted[0].hero == "Charlie"
    assert_clean(resolve((facts, converted)), "Charlie", PLAYERS)


def test_an_absent_or_sitting_out_hero_is_never_invented(read):
    late = (*PLAYERS, "Fiona")
    facts, converted = read(
        [
            flop(1),
            flop(2, hero=None, sitting_out="Charlie"),
            triple_draw(3, hero=None),
            flop(4, hero=None, players=("Bob", "David", "Emma"), table="7"),
            flop(5, players=late),
        ]
    )

    plan = resolve((facts, converted))

    assert [hand.hero for hand in converted] == ["Charlie", None, None, None, "Charlie"]
    assert_clean(plan, "Charlie", late)
    absent = [finding for finding in plan.findings if finding.code == "identity.hero_absent"]
    assert [(finding.severity, finding.params) for finding in absent] == [(Severity.INFO, {"hands": 3})]


def test_no_private_deal_at_all_means_no_hero(read):
    plan = resolve(read([flop(1, hero=None), omaha8(2, hero=None)]))

    assert plan.hero is None
    assert HERO_ALIAS not in plan.aliases.values()
    assert codes(plan) == []
    assert codes(plan, Severity.WARNING) == ["identity.hero_unknown"]
    assert_safe(plan)


def test_a_cash_player_the_converter_drops_is_still_renamed(read):
    hand = flop(1, sitting_out="David", hero="Charlie").replace("David: folds\n", "")
    hand = hand.replace(
        "Tournament #9900000001, $10+$1 USD HORSE (Hold'em Limit) - Level I (20/40)", "Hold'em No Limit ($10/$20)"
    )
    hand = re.sub(r"^Seat 4: David folded\n", "", hand, flags=re.MULTILINE)
    facts, converted = read([hand])

    plan = resolve((facts, converted))

    assert "David" not in {name for _, name in converted[0].seats}
    assert_clean(plan, "Charlie", PLAYERS)
    assert codes(plan, Severity.INFO) == ["identity.seat_not_converted"]


def test_a_player_met_only_in_an_event_gets_an_alias(read):
    hand = flop(1).replace("*** HOLE CARDS ***\n", "Gus joins the table at seat #7\n*** HOLE CARDS ***\n")

    plan = resolve(read([hand]))

    assert_clean(plan, "Charlie", (*PLAYERS, "Gus"))


@pytest.mark.parametrize("hero", ["Al", "Al Bundy Jr", "Éloïse Du Pré", "漢字 Ω≈ç", "a.*+b", "x (y) [z]: w"])
def test_compound_accented_symbolic_and_overlapping_names(read, hero):
    players = ("Al", "Al Bundy", "Al Bundy Jr", "Éloïse Du Pré", "漢字 Ω≈ç", "a.*+b", "x (y) [z]: w")

    facts, converted = read([stud(1, players=players, hero=hero), flop(2, players=players, hero=hero)])

    assert [hand.hero for hand in converted] == [hero, hero]
    assert_clean(resolve((facts, converted)), hero, players)


# --- names that look like labels -------------------------------------------


def test_players_called_like_labels_never_receive_their_own_or_another_name(read):
    players = ("alice", "Villain1", "Charlie", "VILLAIN2", "bob")

    plan = resolve(read([stud(1, players=players), flop(2, players=players)]))

    assert_clean(plan, "Charlie", players)
    assert_safe(plan, *players)
    assert not {name_key(alias) for alias in plan.aliases.values()} & {"villain1", "villain2"}


@pytest.mark.parametrize("opponent", ["Hero", "HERO", "hero"])
def test_an_opponent_called_hero_blocks_instead_of_colliding(read, opponent):
    players = ("Alice", opponent, "Charlie", "David", "Emma")

    plan = resolve(read([flop(1), flop(2, players=players)]))

    assert codes(plan) == ["identity.hero_alias_unavailable"]
    finding = next(f for f in plan.findings if f.code == "identity.hero_alias_unavailable")
    assert (finding.file_ordinal, finding.hand_ordinal, finding.params) == (0, 1, {"holder": "opponent"})
    assert_safe(plan, *players)


def test_a_hero_called_hero_blocks_too(read):
    players = ("Alice", "Bob", "Hero", "David", "Emma")

    plan = resolve(read([flop(1, players=players, hero="Hero")]))

    assert codes(plan) == ["identity.hero_alias_unavailable"]
    assert plan.findings[-1].params == {"holder": "hero"}
    assert_safe(plan, *players)


def test_an_opponent_called_hero_is_fine_when_no_hero_label_is_needed(read):
    players = ("Alice", "Hero", "Charlie", "David", "Emma")

    plan = resolve(read([flop(1, players=players, hero=None)]))

    assert codes(plan) == []
    assert_safe(plan, *players)


def test_an_already_anonymised_batch_is_reported(read):
    players = ("Villain1", "Villain2", "Hero", "Villain3")

    plan = resolve(read([flop(1, players=players, hero="Hero")]))

    assert "identity.already_anonymized" in codes(plan, Severity.WARNING)
    assert codes(plan) == ["identity.hero_alias_unavailable"]
    assert_safe(plan, *players)


def test_a_fixture_engine_output_is_reported_but_ordinary_names_are_not(read):
    players = ("alice", "bob", "Hero", "carol")

    assert "identity.already_anonymized" in codes(
        resolve(read([flop(1, players=players, hero="Hero")])), Severity.WARNING
    )
    assert codes(resolve(read([flop(2)])), Severity.WARNING) == []


# --- conflicts ---------------------------------------------------------------


@pytest.mark.parametrize("twin", ["Alice", "alice", "ALICE"])
def test_one_name_on_two_seats_is_blocked_before_deduplication(read, twin):
    hand = hh_synthetic.STUD_HI_HAND.replace("David", twin)

    facts, converted = read([hand])  # the converter accepts it without a word
    plan = resolve((facts, converted))

    assert codes(plan) == ["identity.duplicate_identity"]
    finding = plan.findings[0]
    assert (finding.file_ordinal, finding.hand_ordinal, finding.params) == (0, 0, {"seats": 2})


def test_two_players_on_one_seat_are_blocked(read):
    hand = flop(1).replace("Seat 4: David (", "Seat 3: David (", 1)

    facts, converted = read([hand], failures=1)

    assert codes(resolve((facts, converted))) == ["identity.duplicate_seat", "identity.hand_count_mismatch"]


@pytest.mark.parametrize(
    "seats",
    [
        ((1, "Alice"), (2, "Bob"), (3, "Charlie"), (4, "Davi"), (5, "Emma")),
        ((1, "Alice"), (2, "Bob"), (3, "Charlie"), (5, "David"), (4, "Emma")),
        (),
    ],
    ids=["another name", "another seat", "nothing read"],
)
def test_converted_seats_that_contradict_the_file_are_blocked(read, seats):
    facts, converted = read([flop(1)])

    plan = resolve((facts, (replace(converted[0], seats=seats),)))

    assert "identity.seat_mismatch" in codes(plan)


def test_two_accounts_in_one_batch_are_never_merged(read):
    plan = resolve(read([flop(1)]), read([flop(2, hero="David")]))

    assert codes(plan) == ["identity.multiple_heroes"]
    assert plan.findings[0].file_ordinal == 1
    assert plan.hero is None
    assert plan.aliases["Charlie"] != plan.aliases["David"]
    assert HERO_ALIAS not in plan.aliases.values()
    assert_safe(plan)


@pytest.mark.parametrize("game", ["stud", "flop"])
def test_two_private_deals_in_one_hand_are_ambiguous(read, game):
    if game == "stud":
        hand = stud(1).replace("Dealt to David [Qd]", "Dealt to David [Qd Qh Qs]")
    else:
        hand = flop(1).replace("Dealt to Charlie [As Kd]\n", "Dealt to Charlie [As Kd]\nDealt to David [2s 3d]\n")

    facts, converted = read([hand])
    plan = resolve((facts, converted))

    assert converted[0].hero == "David"  # the converter keeps the last one, silently
    assert codes(plan) == ["identity.ambiguous_hero"]


def test_the_naive_every_dealt_to_rule_is_refused_not_merged(read):
    facts, converted = read([hh_synthetic.STUD_HI_HAND])
    naive = tuple(replace(converted[0], hero=name, dealt=PLAYERS) for name in PLAYERS)

    plan = resolve((SourceFacts(seats=facts.seats * 5, names=facts.names), naive))

    assert codes(plan) == ["identity.ambiguous_hero", "identity.multiple_heroes"]
    assert len(set(plan.aliases.values())) == len(PLAYERS)


def test_a_hero_who_is_not_seated_is_blocked(read):
    facts, converted = read([flop(1)])

    plan = resolve((facts, (replace(converted[0], hero="Zed", dealt=()),)))

    assert codes(plan) == ["identity.hero_not_seated"]


def test_a_batch_that_cannot_be_aligned_is_blocked(read):
    facts, converted = read([flop(1), flop(2)])

    assert codes(resolve((facts, converted[:1]))) == ["identity.hand_count_mismatch"]
    assert "identity.input_mismatch" in codes(resolve_identities([facts], []))


def test_findings_use_the_caller_s_file_ordinals(read):
    plan = resolve(read([flop(1)]), read([flop(2, hero="David")]), file_ordinals=[4, 7])

    assert plan.findings[0].file_ordinal == 7


# --- without raw seating (developer fixtures) ----------------------------------


def unscanned(*files, **kwargs) -> IdentityPlan:
    return resolve_identities([SourceFacts() for _ in files], [converted for _, converted in files], **kwargs)


def test_without_raw_seating_the_converter_hands_are_enough(read):
    plan = unscanned(read([stud(1), flop(2)]))

    assert_clean(plan, "Charlie", PLAYERS)
    assert codes(plan, Severity.INFO) == ["identity.source_seats_unavailable"]


def test_without_raw_seating_two_accounts_never_both_become_hero(read):
    plan = unscanned(read([flop(1)]), read([flop(2, hero="David")]))

    assert codes(plan) == ["identity.multiple_heroes"]
    assert plan.hero is None
    assert HERO_ALIAS not in plan.aliases.values()
    assert plan.aliases["Charlie"] != plan.aliases["David"]


def test_without_raw_seating_duplicates_and_hero_conflicts_still_block(read):
    players = ("Alice", "Alice", "Charlie", "David", "Hero")

    plan = unscanned(read([flop(1, players=players)]), hero_override="David")

    assert codes(plan) == ["identity.duplicate_identity", "identity.hero_override_conflict"]
    named_hero = unscanned(read([flop(2, players=("Alice", "Hero", "Charlie"))]))
    assert codes(named_hero) == ["identity.hero_alias_unavailable"]
    finding = next(f for f in named_hero.findings if f.code == "identity.hero_alias_unavailable")
    assert (finding.file_ordinal, finding.hand_ordinal) == (0, 0)


def test_a_room_that_already_calls_its_hero_hero_is_not_blocked_without_a_policy(read):
    players = ("Alice", "Bob", "Hero", "David", "Emma")
    first = unscanned(read([flop(1, players=players, hero="Hero")]))

    assert codes(first) == []
    assert first.hero == "Hero"
    assert first.aliases["Hero"] == HERO_ALIAS
    assert len(set(first.aliases.values())) == len(players)
    assert "identity.hero_already_named" in codes(first, Severity.INFO)

    again = unscanned(read([flop(2, players=players, hero="Hero")]), existing_aliases=dict(first.aliases))
    assert codes(again) == []
    assert again.aliases == first.aliases

    sat_out = unscanned(read([flop(3, players=players, hero=None)]), existing_aliases=dict(first.aliases))
    assert codes(sat_out) == []
    assert sat_out.aliases == first.aliases


def test_the_room_label_exception_covers_nobody_else(read):
    other_account = unscanned(read([flop(1, players=("Alice", "Hero", "Charlie"))]), existing_aliases={"Hero": "Hero"})
    case_twin = unscanned(read([flop(2, players=("Alice", "hero", "Hero"), hero="Hero")]))

    assert "identity.mapping_hero_conflict" in codes(other_account)
    assert "identity.hero_alias_unavailable" in codes(case_twin)


def test_a_policy_that_read_no_seat_is_not_mistaken_for_no_policy(read):
    facts, converted = read([flop(1)])

    empty = resolve_identities([SourceFacts(ids={"hand": facts.names[:1]}, hands=1)], [converted])
    dropped = resolve_identities([SourceFacts(hands=2)], [converted])
    counted = resolve_identities([SourceFacts(hands=1)], [converted])

    assert codes(empty) == ["identity.hand_count_mismatch"]
    assert codes(dropped) == ["identity.hand_count_mismatch"]
    assert codes(counted) == []


def test_converter_quirks_block_only_a_file_a_policy_read(read):
    # A header hero dropped from the seats (iPoker), a blank seat (Winning).
    facts, converted = read([flop(1)])
    dropped = replace(converted[0], seats=tuple(s for s in converted[0].seats if s[1] != "Charlie"), dealt=())
    blank = replace(converted[0], seats=(*converted[0].seats, (8, " ")))

    for hand, code, severity in (
        (dropped, "identity.hero_not_seated", Severity.INFO),
        (blank, "identity.empty_name", Severity.WARNING),
    ):
        fixture = resolve_identities([SourceFacts(names=facts.names)], [(hand,)])
        assert codes(fixture) == []
        assert code in codes(fixture, severity)
        assert fixture.aliases["Charlie"] == HERO_ALIAS
    scanned_blank = replace(facts, seats=((*facts.seats[0], (8, " ")),))
    assert codes(resolve((scanned_blank, (blank,)))) == ["identity.empty_name"]


def test_without_raw_seating_dealt_is_not_trusted(read):
    # Some converters record every Stud player as dealt, not only the hero.
    facts, converted = read([stud(1)])

    plan = unscanned((facts, (replace(converted[0], dealt=PLAYERS),)))

    assert_clean(plan, "Charlie", PLAYERS)


# --- manual hero -------------------------------------------------------------


@pytest.mark.parametrize("override", ["Charlie", "charlie"])
def test_an_override_that_agrees_with_the_converter(read, override):
    assert_clean(resolve(read([flop(1)]), hero_override=override), "Charlie", PLAYERS)


def test_an_override_that_contradicts_the_converter_is_blocked(read):
    plan = resolve(read([flop(1), flop(2)]), hero_override="Bob")

    assert codes(plan) == ["identity.hero_override_conflict"]
    assert plan.hero is None
    assert HERO_ALIAS not in plan.aliases.values()


def test_an_override_does_not_reconcile_two_accounts(read):
    plan = resolve(read([flop(1), flop(2, hero="David")]), hero_override="Charlie")

    assert codes(plan) == ["identity.hero_override_conflict", "identity.multiple_heroes"]


def test_an_override_naming_nobody_is_blocked(read):
    plan = resolve(read([flop(1)]), hero_override="Zed")

    assert codes(plan) == ["identity.hero_override_unknown"]
    assert plan.hero is None
    assert "Zed" not in plan.aliases


def test_an_override_without_converter_evidence_is_accepted_with_a_warning(read):
    plan = resolve(read([flop(1, hero=None)]), hero_override="Charlie")

    assert_clean(plan, "Charlie", PLAYERS)
    assert codes(plan, Severity.WARNING) == ["identity.hero_override_unconfirmed"]


# --- reused private mapping --------------------------------------------------


def test_a_previous_mapping_is_kept_and_its_labels_are_not_reused(read):
    previous = {"Charlie": "Hero", "Emma": "Villain1", "Gone": "Villain2", "Bob": "walter"}

    plan = resolve(read([stud(1)]), existing_aliases=previous)

    assert_clean(plan, "Charlie", PLAYERS)
    assert plan.aliases == {
        "Alice": "Villain3",
        "Bob": "walter",
        "Charlie": "Hero",
        "David": "Villain4",
        "Emma": "Villain1",
    }
    again = resolve(read([stud(1)]), existing_aliases={**previous, **plan.aliases})
    assert again.aliases == plan.aliases
    assert codes(again) == []


@pytest.mark.parametrize(
    ("previous", "expected"),
    [
        ({"Alice": "Villain1", "Bob": "villain1"}, ["identity.mapping_alias_collision"]),
        ({"Gone": "Villain1", "Lost": "Villain1"}, ["identity.mapping_alias_collision"]),
        ({"Alice": "BOB"}, ["identity.mapping_alias_is_source_name"]),
        ({"Alice": "gone", "Gone": "Villain2"}, ["identity.mapping_alias_is_source_name"]),
        ({"Alice": "Alice"}, ["identity.mapping_alias_is_source_name"]),
        ({"Gone": "Hero"}, ["identity.mapping_hero_conflict"]),
        ({"Charlie": "Villain7"}, ["identity.mapping_hero_conflict"]),
        ({"Alice": ""}, ["identity.mapping_invalid"]),
        ({"Alice": "a\nSeat 9: b"}, ["identity.mapping_invalid"]),
        ({"Alice": "a: folds"}, ["identity.mapping_invalid"]),
        ({"Alice": 3}, ["identity.mapping_invalid"]),
    ],
)
def test_a_stale_or_unsafe_mapping_is_blocked(read, previous, expected):
    plan = resolve(read([flop(1)]), existing_aliases=previous)

    assert codes(plan) == expected
    assert_safe(plan)


def test_a_mapping_naming_a_player_hero_blocks_the_hero_label(read):
    plan = resolve(read([flop(1)]), existing_aliases={"Hero": "Villain1"})

    assert codes(plan) == ["identity.hero_alias_unavailable"]
    assert_safe(plan, "Hero")


def test_names_differing_only_by_case_or_form_stay_two_players(read):
    players = ("Zoé", "bob", "Charlie")
    others = ("Zoe\u0301", "Bob", "Charlie")  # decomposed accent, other case

    plan = resolve(read([flop(1, players=players)]), read([flop(2, players=others)]))

    assert codes(plan) == []
    assert codes(plan, Severity.WARNING) == ["identity.case_variant_names"]
    assert len(set(plan.aliases.values())) == len(plan.aliases) == 5


# --- privacy of the result ---------------------------------------------------


def test_findings_and_representation_carry_no_name(read):
    players = ("Alice", "Alice", "Charlie", "Hero", "Emma")
    plan = resolve(read([flop(1, players=players)]), hero_override="Zed", existing_aliases={"Emma": "Alice"})

    assert blocks(plan.findings)
    text = repr(plan) + repr(plan.findings)
    for name in ("Alice", "Charlie", "Emma", "Zed"):
        assert name not in text
