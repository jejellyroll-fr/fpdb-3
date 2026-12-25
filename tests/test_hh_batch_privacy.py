"""The contributor privacy policy for PokerStars tournament text (#1628).

Every hand here is invented. Each sensitive field carries its own artificial
marker, so a marker found in an output says which field leaked.
"""

# An assertion names the empty value it expects.
# pylint: disable=use-implicit-booleaness-not-comparison

from __future__ import annotations

import re
from datetime import timedelta

import pytest

from fpdb_3_legacy import Configuration
from fpdb_3_legacy.anonymize_hh import _parse as convert
from fpdb_3_legacy.anonymize_hh import _temp_config
from fpdb_3_legacy.hh_batch.contracts import (
    BatchError,
    IdentityPlan,
    IdRegistry,
    Severity,
    TransformContext,
    blocks,
)
from fpdb_3_legacy.hh_batch.policies import (
    MASKED_CATEGORIES,
    RETAINED_CATEGORIES,
    decode_source,
    encode_output,
    policy_for,
)
from fpdb_3_legacy.hh_batch.policy_pokerstars import FIRST_HAND_ID, FIRST_TOURNAMENT_ID
from fpdb_3_legacy.parser_registry import get_parser_class
from tests.helpers import hh_synthetic

TID = "7700000123"
# Names that look like keywords, cards and amounts, plus Unicode and punctuation.
NAMES = ("folds", "Kh", "100", "raises to 5", "Zoë_Qx7")
ALIASES = dict(zip(NAMES, ("alice", "bob", "Hero", "carol", "dave"), strict=True))
A, B, H, D, E = NAMES
CHAT_MARK = "MARKCHAT my mail is someone@example.org"


def header(hand_id: str, game: str, when: str = "2024/01/15 12:00:00 ET", tid: str = TID) -> str:
    return f"PokerStars Hand #{hand_id}: Tournament #{tid}, $10+$1 USD {game} - Level I (20/40) - {when}\n"


def seats(tid: str = TID, table: str = "7", names: tuple[str, ...] = NAMES, button: str = "") -> str:
    lines = f"Table '{tid} {table}' 8-max{button}\n"
    return lines + "".join(f"Seat {n}: {name} (1500 in chips)\n" for n, name in enumerate(names, start=1))


def antes(*names: str) -> str:
    return "".join(f"{name}: posts the ante 5\n" for name in names)


def summary(pot: int, board: str, *seat_lines: str) -> str:
    board_line = f"Board {board}\n" if board else ""
    return f"*** SUMMARY ***\nTotal pot {pot} | Rake 0\n{board_line}" + "".join(f"{s}\n" for s in seat_lines)


def stud_hand(hand_id: str, game: str) -> str:
    """Seven streets, one player all-in for a side pot, a muck and a showdown."""
    return (
        header(hand_id, game)
        + seats()
        + antes(*NAMES)
        + f"*** 3rd STREET ***\nDealt to {A} [Ad]\nDealt to {B} [2h]\nDealt to {H} [3c 4s 5h]\n"
        f"Dealt to {D} [Kd]\nDealt to {E} [8d]\n"
        f"{D}: brings in for 10\n{E}: folds\n{A}: folds\n{B}: calls 10\n{H}: raises 10 to 20\n"
        f"{D}: calls 10\n{B}: calls 10\n"
        f"*** 4th STREET ***\nDealt to {B} [2h] [9c]\nDealt to {H} [3c 4s 5h] [6d]\nDealt to {D} [Kd] [Qs]\n"
        f"{D}: checks\n{B}: checks\n{H}: checks\n"
        f"*** 5th STREET ***\nDealt to {B} [2h 9c] [Th]\nDealt to {H} [3c 4s 5h 6d] [7d]\nDealt to {D} [Kd Qs] [Js]\n"
        f"{D}: checks\n{B}: checks\n{H}: checks\n"
        f"*** 6th STREET ***\nDealt to {B} [2h 9c Th] [Ts]\nDealt to {H} [3c 4s 5h 6d 7d] [8s]\n"
        f"Dealt to {D} [Kd Qs Js] [2c]\n{D}: checks\n{B}: checks\n{H}: checks\n"
        f"*** RIVER ***\nDealt to {H} [3c 4s 5h 6d 7d 8s] [9h]\n{D}: checks\n{B}: checks\n{H}: checks\n"
        f"*** SHOW DOWN ***\n{D}: shows [Kc Ks Kd Qs Js 2c 3d] (three of a kind, Kings)\n{B}: mucks hand\n"
        f"{H}: shows [3c 4s 5h 6d 7d 8s 9h] (a straight, Five to Nine)\n{H} collected 85 from pot\n"
        + summary(
            85,
            "",
            f"Seat 1: {A} folded on the 3rd Street (didn't bet)",
            f"Seat 2: {B} mucked [4h 5d 2h 9c Th Ts 6c]",
            f"Seat 3: {H} showed [3c 4s 5h 6d 7d 8s 9h] and won (85) with a straight, Five to Nine",
            f"Seat 4: {D} showed [Kc Ks Kd Qs Js 2c 3d] and lost with three of a kind, Kings",
            f"Seat 5: {E} folded on the 3rd Street (didn't bet)",
        )
    )


def all_in_hand(hand_id: str) -> str:
    """No-limit hold'em: all-in, side pot, uncalled bet, events and chat."""
    return (
        header(hand_id, "8-Game (Hold'em No Limit)", "2024/01/15 13:00:00 CET [2024/01/15 7:00:00 ET]")
        + seats(button=" Seat #1 is the button").replace(f"{D} (1500", f"{D} (400").replace(f"{E} (1500", f"{E} (1500")
        + f"{B}: posts small blind 20\n{H}: posts big blind 40\n*** HOLE CARDS ***\n"
        f"Dealt to {H} [As Ac]\n{D}: raises 360 to 400 and is all-in\n{E} has timed out\n{E}: folds\n"
        f'{A} is disconnected\n{A} has timed out while disconnected\n{A}: folds\n{D} said, "{CHAT_MARK}"\n'
        f"{B}: calls 380\n{H}: raises 1100 to 1500 and is all-in\n{B}: folds\n"
        f"Uncalled bet (1100) returned to {H}\n{A} is connected\nMARKLATE joins the table at seat #6\n"
        f"*** FLOP *** [2c 7d Th]\n*** TURN *** [2c 7d Th] [3s]\n*** RIVER *** [2c 7d Th 3s] [9d]\n"
        f"*** SHOW DOWN ***\n{D}: shows [Kh Ks] (a pair of Kings)\n{H}: shows [As Ac] (a pair of Aces)\n"
        f"{H} collected 1200 from pot\n{D} finished the tournament in 5th place\n"
        f"{H} wins the $2.50 bounty for eliminating {D}\n{A} leaves the table\n"
        + summary(
            1200,
            "[2c 7d Th 3s 9d]",
            f"Seat 1: {A} (button) folded before Flop (didn't bet)",
            f"Seat 2: {B} (small blind) folded before Flop",
            f"Seat 3: {H} (big blind) showed [As Ac] and won (1200) with a pair of Aces",
            f"Seat 4: {D} showed [Kh Ks] and lost with a pair of Kings",
            f"Seat 5: {E} folded before Flop (didn't bet)",
        )
    )


def draw_hand(hand_id: str) -> str:
    """2-7 triple draw: discards, stands pat, no showdown."""
    return (
        header(hand_id, "8-Game (Triple Draw 2-7 Lowball Limit)")
        + seats(button=" Seat #1 is the button")
        + f"{B}: posts small blind 10\n{H}: posts big blind 20\n*** DEALING HANDS ***\n"
        f"Dealt to {H} [2c 3d 4h 5s Kd]\n{D}: folds\n{E}: folds\n{A}: folds\n{B}: calls 10\n{H}: checks\n"
        f"*** FIRST DRAW ***\n{B}: discards 2 cards\n{H}: discards 1 card [Kd]\n"
        f"Dealt to {H} [2c 3d 4h 5s] [7c]\n{B}: checks\n{H}: checks\n"
        f"*** SECOND DRAW ***\n{B}: discards 1 card\n{H}: stands pat on [2c 3d 4h 5s 7c]\n{B}: checks\n{H}: checks\n"
        f"*** THIRD DRAW ***\n{B}: stands pat\n{H}: stands pat\n{B}: checks\n{H}: bets 40\n{B}: folds\n"
        f"Uncalled bet (40) returned to {H}\n{H} collected 40 from pot\n{H}: doesn't show hand\n"
        + summary(
            40,
            "",
            f"Seat 1: {A} (button) folded before the Draw (didn't bet)",
            f"Seat 2: {B} (small blind) folded after the 3rd Draw",
            f"Seat 3: {H} (big blind) collected (40)",
            f"Seat 4: {D} folded before the Draw (didn't bet)",
            f"Seat 5: {E} folded before the Draw (didn't bet)",
        )
    )


def omaha_hand(hand_id: str, game: str) -> str:
    return (
        header(hand_id, game)
        + seats(button=" Seat #1 is the button")
        + f"{B}: posts small blind 20\n{H}: posts big blind 40\n*** HOLE CARDS ***\nDealt to {H} [As Ac 2h 3d]\n"
        f"{D}: folds\n{E}: folds\n{A}: folds\n{B}: calls 20\n{H}: checks\n*** FLOP *** [2c 7d Th]\n"
        f"{B}: checks\n{H}: bets 40\n{B}: folds\nUncalled bet (40) returned to {H}\n{H} collected 80 from pot\n"
        + summary(
            80,
            "[2c 7d Th]",
            f"Seat 1: {A} (button) folded before Flop (didn't bet)",
            f"Seat 2: {B} (small blind) folded on the Flop",
            f"Seat 3: {H} (big blind) collected (80)",
            f"Seat 4: {D} folded before Flop (didn't bet)",
            f"Seat 5: {E} folded before Flop (didn't bet)",
        )
    )


MIXED = "\n\n\n".join(
    (
        stud_hand("660000000001", "HORSE (7 Card Stud Limit)"),
        stud_hand("660000000002", "HORSE (7 Card Stud Hi/Lo Limit)"),
        stud_hand("660000000003", "HORSE (Razz Limit)"),
        draw_hand("660000000004"),
        all_in_hand("660000000005"),
        omaha_hand("660000000006", "8-Game (Omaha Pot Limit)"),
        omaha_hand("660000000007", "HORSE (Omaha Hi/Lo Limit)"),
        omaha_hand("660000000008", "HORSE (Hold'em Limit)"),
    )
)
HOLDEM = omaha_hand("660000000010", "Hold'em No Limit")


def context(shift: timedelta = timedelta(0), aliases: dict | None = None, registry: IdRegistry | None = None):
    aliases = {**ALIASES, "MARKLATE": "erin"} if aliases is None else aliases
    return TransformContext(IdentityPlan(aliases, H), registry or IdRegistry(), shift)


def run(text: str, shift: timedelta = timedelta(0), **kwargs):
    return policy_for("PokerStars").transform(text, context(shift, **kwargs), 0)


def codes(result) -> set[str]:
    return {finding.code for finding in result.findings if finding.severity is Severity.BLOCKER}


@pytest.fixture(scope="module")
def parse(tmp_path_factory):
    directory = tmp_path_factory.mktemp("privacy")
    config = _temp_config(directory)

    def read(text: str):
        path = directory / "history.txt"
        path.write_bytes(text.encode("utf-8"))
        return convert(get_parser_class("PokerStars"), config, path)

    return read


# ------------------------------------------------------------------ the games


def test_mixed_games_are_accepted_and_names_change_only_in_name_fields():
    result = run(MIXED)
    assert codes(result) == set()
    expected = MIXED.replace(f'{D} said, "{CHAT_MARK}"\n', "")
    expected = expected.replace(f"Tournament #{TID}", f"Tournament #{FIRST_TOURNAMENT_ID}")
    expected = expected.replace(f"'{TID} 7'", f"'{FIRST_TOURNAMENT_ID} 1'")
    for position in range(8):
        expected = expected.replace(f"#66000000000{position + 1}:", f"#{FIRST_HAND_ID + position}:")
    aliases = {**ALIASES, "MARKLATE": "erin"}
    # Rewritten by hand: each form a name takes in the hands above.
    lines = []
    for line in expected.split("\n"):
        for name, alias in sorted(aliases.items(), key=lambda item: -len(item[0])):
            line = re.sub(rf"^{re.escape(name)}(?=:| (?:collected|has|is|finished|wins|leaves|joins))", alias, line)
            line = re.sub(rf"(?<=^Dealt to ){re.escape(name)}(?= \[)", alias, line)
            line = re.sub(rf"(?<=returned to ){re.escape(name)}$", alias, line)
            line = re.sub(rf"(?<=eliminating ){re.escape(name)}$", alias, line)
            line = re.sub(rf"^(Seat \d: ){re.escape(name)}(?= )", rf"\g<1>{alias}", line)
        lines.append(line)
    assert result.text == "\n".join(lines)
    assert result.filename == "transcript-0000.txt"
    assert set(result.masked) <= set(MASKED_CATEGORIES)
    assert set(result.retained) <= set(RETAINED_CATEGORIES)
    assert result.masked["chat_lines"] == 1
    assert "source_timestamps" in result.retained


@pytest.mark.parametrize("text", [MIXED, HOLDEM, hh_synthetic.HORSE_TRANSCRIPT], ids=["mixed", "holdem", "horse"])
def test_the_converter_reads_the_same_hands_back(parse, text):
    policy = policy_for("PokerStars")
    facts = policy.scan(text, 0)
    aliases = {name: f"player{n}" for n, name in enumerate(facts.names)}
    result = policy.transform(text, context(timedelta(weeks=-5), aliases=aliases), 0)
    assert codes(result) == set()

    before, after = parse(text), parse(result.text)
    assert (before.failed, after.failed) == (0, 0)
    assert len(before.hands) == len(after.hands) == facts.hands

    def renamed(hand):
        return {
            street: [(aliases[a[0]], *a[1:]) if a and a[0] in aliases else a for a in actions]
            for street, actions in hand.actions.items()
        }

    for old, new in zip(before.hands, after.hands, strict=True):
        assert new.actions == renamed(old)
        assert new.gametype == old.gametype
        assert new.board == old.board
        assert new.siteId == old.siteId
        assert new.maxseats == old.maxseats
        assert [p[1] for p in new.players] == [aliases[p[1]] for p in old.players]
        assert new.collectees == {aliases[n]: v for n, v in old.collectees.items()}
        assert new.hero == (aliases[old.hero] if old.hero else old.hero)
        assert str(new.tourNo) != str(old.tourNo)


def test_hand_count_is_the_raw_count():
    assert policy_for("PokerStars").scan(MIXED, 0).hands == 8


def test_archive_format_with_title_and_separators(parse):
    body = "".join(f" {line}\n" if line else "\n" for line in HOLDEM.split("\n"))
    text = f"Transcript for tournament #{TID}, requested by MARKREQ (markreq@example.org)\n\n*********** # 1 **************\n{body}"
    result = run(text)
    assert codes(result) == set()
    assert result.text.startswith(f"Transcript for tournament #{FIRST_TOURNAMENT_ID}\n")
    assert "MARKREQ" not in result.text.upper() and "example.org" not in result.text
    assert result.masked["requester_details"] == 1
    assert len(parse(result.text).hands) == policy_for("PokerStars").scan(text, 0).hands == 1


@pytest.mark.parametrize("word", ["Tournament", "tournament", "TOURNAMENT"])
def test_title_capitalisation_cannot_bypass_the_rewrite(word):
    result = run(f"Transcript for {word} #{TID}\n\n{HOLDEM}")
    assert codes(result) == set()
    assert TID not in result.text


@pytest.mark.parametrize(
    "line",
    [
        f"{H} wins the tournament and receives $99.00 - congratulations!",
        f"{H} wins the tournament - congratulations!",
        f"{D} finished the tournament in 2nd place and received $12.50.",
        f"{H}, {B} split the $5 bounty for eliminating {D}",
        f"{H} wins $5 for eliminating {D} and their own bounty increases by $5 to $15",
        f"{H} wins $5 for splitting the elimination of {D} and their own bounty increases by $5 to $15",
        f"{D} re-buys and receives 1500 chips for $10.00",
        f"{E} was removed from the table for failing to post",
        f"{E} will be allowed to play after the button",
        f"{E} is sitting out",
        f"{E}: is sitting out",
        f"{E} has returned",
        f"{E} has timed out while being disconnected",
        "No low hand qualified",
        f'MARKOBSERVER [observer] said, "{CHAT_MARK}"',
    ],
)
def test_other_table_lines(line):
    text = HOLDEM.replace("*** SUMMARY ***", f"{line}\n*** SUMMARY ***")
    result = run(text)
    assert codes(result) == set(), result.findings
    assert "MARKCHAT" not in result.text and "MARKOBSERVER" not in result.text
    if " said, " not in line:
        renamed = line
        for name in (D, H, B, E):
            renamed = re.sub(
                rf"(?:(?<=^)|(?<=, )|(?<=eliminating )|(?<=elimination of )){re.escape(name)}(?=[ :,]|$)",
                ALIASES[name],
                renamed,
            )
        assert f"\n{renamed}\n*** SUMMARY ***" in result.text


def test_bring_in_and_hole_card_show_on_fold():
    text = HOLDEM.replace(f"{D}: folds", f"{D}: folds [2c 3c]")
    assert codes(run(text)) == set()


# ------------------------------------------------------------------ nothing leaks


def test_every_sensitive_marker_is_gone_from_output_filename_and_findings():
    markers = {
        "title_tail": "MARKTITLE",
        "club": "MARKCLUB",
        "ticket": "MARKTICKET",
        "chat": "MARKCHAT",
        "requester": "MARKASKER",
        "player": "MARKPLAYER",
        "hand": "551234567891",
        "tournament": "5598765432",
    }
    names = ("MARKPLAYERone", "MARKPLAYERtwo")
    text = (
        f"Requested by: {markers['requester']}\n"
        f"Transcript for Tournament #5598765432 for {markers['title_tail']}\n\n"
        f"PokerStars Home Game Hand #551234567891: {{{markers['club']}}} Tournament #5598765432, 100+9 "
        "Hold'em No Limit - Level I (20/40) - 2024/01/15 12:00:00 ET\n"
        "Table '5598765432 12' 9-max Seat #1 is the button\n"
        f"Seat 1: {names[0]} (1500 in chips)\nSeat 2: {names[1]} (1500 in chips)\n"
        f"{names[0]}: posts small blind 20\n{names[1]}: posts big blind 40\n*** HOLE CARDS ***\n"
        f'{names[0]}: folds\n{names[1]} said, "{markers["chat"]}"\nUncalled bet (20) returned to {names[1]}\n'
        f"{names[1]} collected 40 from pot\n{names[1]} wins a '{markers['ticket']} Step 9' ticket\n"
        + summary(
            40,
            "",
            f"Seat 1: {names[0]} (button) (small blind) folded before Flop",
            f"Seat 2: {names[1]} (big blind) collected (40)",
        )
    )
    policy = policy_for("PokerStars")
    result = policy.transform(
        text, context(timedelta(weeks=2), aliases=dict(zip(names, ("alice", "Hero"), strict=True))), 3
    )
    assert codes(result) == set()
    shareable = f"{result.text}{result.filename}{result.findings}{result.masked}{result.retained}"
    for field, marker in markers.items():
        assert marker not in shareable, field
    assert "{Home Game}" in result.text and "'Prize' ticket" in result.text
    assert f"Table '{FIRST_TOURNAMENT_ID} 1'" in result.text
    facts = policy.scan(text, 3)
    assert all(marker not in repr(facts) for marker in markers.values())


@pytest.mark.parametrize(
    "extra",
    [
        "Hand history requested for MARKSECRET at C:\\Users\\MARKSECRET",
        "MARKSECRET",
        "account token: MARKSECRET",
        "MARKSECRET: bets 40",
        "Dealt to MARKSECRET [As Kd]",
        "Seat 9: MARKSECRET folded before Flop",
    ],
)
@pytest.mark.parametrize("where", ["after_last_hand", "between_hands", "inside_hand", "before_first"])
def test_any_unknown_line_blocks_the_file_wherever_it_is(extra, where):
    text = {
        "after_last_hand": f"{HOLDEM}\n\n\n{extra}\n",
        "between_hands": f"{HOLDEM}\n\n{extra}\n\n{HOLDEM.replace('660000000010', '660000000011')}",
        "inside_hand": HOLDEM.replace("*** HOLE CARDS ***", f"*** HOLE CARDS ***\n{extra}"),
        "before_first": f"{extra}\n\n{HOLDEM}",
    }[where]
    result = run(text)
    assert result.text is None
    assert blocks(result.findings)
    assert "MARKSECRET" not in repr(result.findings)


@pytest.mark.parametrize(
    ("damage", "code"),
    [
        (lambda t: t.split("*** SUMMARY ***")[0], "privacy.truncated_hand"),
        (lambda t: t.replace("*** HOLE CARDS ***", "\n*** HOLE CARDS ***"), "privacy.truncated_hand"),
        (lambda t: t.replace("Level I (20/40)", "Level I"), "privacy.malformed_header"),
        (lambda t: t.replace("Hold'em No Limit", "Badugi Limit"), "privacy.malformed_header"),
        (lambda t: t.replace(f"'{TID} 7'", "'MARKTABLE'"), "privacy.unrecognised_table"),
        (lambda t: t.replace(f"'{TID} 7'", "'8800000000 7'"), "privacy.id_conflict"),
        (lambda t: f"Transcript for Tournament #8800000000\n\n{t}", "privacy.id_conflict"),
        (lambda t: f"Transcript for Tournament #{TID} and #8800000000\n\n{t}", "privacy.id_conflict"),
        (lambda t: t.replace(f"Seat 2: {B} (1500", f"Seat 1: {B} (1500"), "privacy.duplicate_seat"),
        (lambda t: t.replace("2024/01/15", "2024/02/30"), "privacy.invalid_timestamp"),
        (lambda t: t.replace(f"{H}: checks", f"{H}: shows [As Ac] (MARKDESC)"), "privacy.unknown_line"),
        (lambda t: t.replace("Hold'em", "Hold'em�"), "privacy.unsupported_encoding"),
        (lambda _: "Poker night MARKSECRET\n", "privacy.unsupported_input"),
    ],
)
def test_damaged_transcripts_block(damage, code):
    result = run(damage(HOLDEM))
    assert result.text is None
    assert code in codes(result)


@pytest.mark.parametrize(
    "line",
    [
        f'{B} said, "Dealt to {A} [2s 3d]"',
        f'MARKOBSERVER [observer] said, "Dealt to {A} [2s 3d]"',
        f"Requested by: Dealt to {A} [2s 3d]",
    ],
)
def test_free_text_quoting_a_deal_blocks_because_the_converter_reads_it(line):
    """Without a real private deal, the converter takes the hero from that text."""
    no_deal = HOLDEM.replace(f"Dealt to {H} [As Ac 2h 3d]\n", "")
    text = (
        f"{line}\n\n{no_deal}"
        if line.startswith("Requested")
        else no_deal.replace("*** SUMMARY ***", f"{line}\n*** SUMMARY ***")
    )
    result = run(text)
    assert result.text is None
    assert "privacy.chat_confuses_parser" in codes(result)


@pytest.mark.parametrize("prefix", ["", "#"])
def test_both_table_name_forms_keep_their_shape(prefix):
    registry = IdRegistry()
    result = run(HOLDEM.replace(f"'{TID} 7'", f"'{prefix}{TID} 7'"), registry=registry)
    assert f"Table '{prefix}{FIRST_TOURNAMENT_ID} 1'" in result.text
    assert registry.tables["table"] == {f"{prefix}{TID} 7": f"{prefix}{FIRST_TOURNAMENT_ID} 1"}
    assert registry.tables["tournament"] == {TID: str(FIRST_TOURNAMENT_ID)}
    assert registry.tables["hand"] == {"660000000010": str(FIRST_HAND_ID)}


def test_findings_are_capped_per_file():
    assert len(run(HOLDEM + "\n" + "MARKSECRET\n" * 500).findings) <= 20


# ------------------------------------------------------------------ identifiers


def test_one_hand_number_for_two_hands_is_a_conflict():
    policy = policy_for("PokerStars")
    first = policy.scan(HOLDEM, 0)
    same = policy.scan(HOLDEM, 1)
    other = policy.scan(HOLDEM.replace(TID, "8800000000"), 2)
    assert policy.check_identifiers([first, same]) == []
    findings = policy.check_identifiers([first, other])
    assert [(f.code, f.file_ordinal) for f in findings] == [("privacy.id_conflict", 2)]


def test_joins_are_kept_across_files_tables_and_tournaments():
    registry = IdRegistry()
    policy = policy_for("PokerStars")
    second = HOLDEM.replace("660000000010", "660000000011").replace(f"'{TID} 7'", f"'{TID} 9'")
    third = HOLDEM.replace("660000000010", "660000000012").replace(TID, "8800000000")
    outputs = [
        policy.transform(text, context(registry=registry), n).text
        for n, text in enumerate((HOLDEM, second, third, HOLDEM))
    ]
    first_id, second_id = str(FIRST_TOURNAMENT_ID), str(FIRST_TOURNAMENT_ID + 1)
    assert f"'{first_id} 1'" in outputs[0] and f"'{first_id} 2'" in outputs[1] and f"'{second_id} 1'" in outputs[2]
    assert outputs[3] == outputs[0]


def test_replacements_avoid_every_source_identifier_of_the_batch():
    policy = policy_for("PokerStars")
    # The second file uses the very values the first one would be given.
    later = HOLDEM.replace("660000000010", str(FIRST_HAND_ID)).replace(TID, str(FIRST_TOURNAMENT_ID))
    policy.scan(HOLDEM, 0)
    policy.scan(later, 1)
    registry = IdRegistry()
    for ordinal, text in enumerate((HOLDEM, later)):
        assert codes(policy.transform(text, context(registry=registry), ordinal)) == set()
    replacements = {*registry.tables["hand"].values(), *registry.tables["tournament"].values()}
    assert not replacements & {str(FIRST_HAND_ID), str(FIRST_TOURNAMENT_ID)}


def test_a_source_identifier_already_used_as_replacement_blocks():
    registry = IdRegistry({"hand": {"1": "660000000010"}})
    assert codes(run(HOLDEM, registry=registry)) == {"privacy.id_conflict"}


# ------------------------------------------------------------------ time


def test_shift_moves_both_written_clocks_by_whole_weeks(parse):
    # Three weeks across the US and European changes of clock of March 2024.
    text = "\n\n\n".join(
        HOLDEM.replace("660000000010", f"66000000002{n}").replace("2024/01/15 12:00:00 ET", when)
        for n, when in enumerate(
            ("2024/03/09 13:00:00 CET [2024/03/09 7:00:00 ET]", "2024/03/11 13:00:00 CET [2024/03/11 7:00:00 ET]")
        )
    )
    result = run(text, timedelta(weeks=3))
    assert codes(result) == set()
    assert "2024/03/30 13:00:00 CET [2024/03/30 7:00:00 ET]" in result.text
    assert "2024/04/01 13:00:00 CET [2024/04/01 7:00:00 ET]" in result.text
    assert "source_timestamps" not in result.retained and result.masked["timestamps"] == 4
    old, new = parse(text).hands, parse(result.text).hands
    # Written intervals are kept; in UTC they may move by the hour of the clock change.
    assert all(
        abs(n.startTime - o.startTime - timedelta(weeks=3)) <= timedelta(hours=1) for o, n in zip(old, new, strict=True)
    )


def test_a_shift_that_is_not_whole_weeks_is_refused():
    assert codes(run(HOLDEM, timedelta(days=3))) == {"privacy.invalid_time_shift"}
    assert codes(run(HOLDEM, timedelta(weeks=-200_000))) == {"privacy.invalid_time_shift"}


# ------------------------------------------------------------------ aliases, site, rooms


@pytest.mark.parametrize(
    ("aliases", "code"),
    [
        ({k: v for k, v in ALIASES.items() if k != A}, "privacy.alias_missing"),
        ({**ALIASES, A: "Hero"}, "privacy.alias_invalid"),
        ({**ALIASES, A: "HERO"}, "privacy.alias_invalid"),
        ({**ALIASES, A: "kh"}, "privacy.alias_invalid"),
        ({**ALIASES, A: "two\nlines"}, "privacy.alias_invalid"),
    ],
)
def test_aliases_must_cover_and_distinguish_everyone(aliases, code):
    assert codes(run(HOLDEM, aliases=aliases)) == {code}


@pytest.mark.parametrize("name", ["max_de", "lou.fr"])
def test_a_name_that_picks_the_client_cannot_be_renamed_silently(name):
    text = HOLDEM.replace(f"Dealt to {H} ", f"Dealt to {name} ").replace(H + ":", name + ":")
    text = text.replace(f"Seat 3: {H} ", f"Seat 3: {name} ").replace(f"to {H}\n", f"to {name}\n")
    text = text.replace(f"{H} collected", f"{name} collected")
    result = run(text, aliases={**ALIASES, name: "Hero"})
    assert result.text is None
    assert codes(result) == {"privacy.site_detection_changed"}


def test_no_configuration_is_built_or_read(monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("the policy must not read any configuration")

    monkeypatch.setattr(Configuration, "Config", forbidden)
    assert codes(run(HOLDEM)) == set()


def test_only_pokerstars_tournament_transcripts_have_a_policy():
    assert policy_for("Winamax") is None
    policy = policy_for("PokerStars")
    assert policy.supports(HOLDEM)
    assert policy.supports(HOLDEM.replace("Level I (20/40)", "Level ?"))
    assert not policy.supports("PokerStars Hand #1:  Hold'em No Limit ($1/$2) - 2024/01/15 12:00:00 ET\n")


def test_tournament_summaries_are_reported_unsupported():
    text = (
        "PokerStars Tournament #5598765432, No Limit Hold'em\nBuy-In: $2.00/$0.20 USD\n  1: MARKPLAYER (Nowhere), $1\n"
    )
    policy = policy_for("PokerStars")
    assert not policy.supports(text)
    facts = policy.scan(text, 0)
    assert facts.kind == "summary"
    assert [f.code for f in facts.findings] == ["privacy.summary_unsupported"]
    assert policy.transform(text, context(), 0).text is None


def test_residual_search_catches_a_name_left_in_fixed_text():
    policy = policy_for("PokerStars")
    facts = policy.scan(HOLDEM, 0)
    registry = IdRegistry()
    result = policy.transform(HOLDEM, context(registry=registry), 0)
    arguments = (facts, {"MARKNAME"}, set(ALIASES.values()), registry, 0)
    assert policy._leftovers(result.text, "\x00 then MARKNAME here", *arguments) == "name"
    assert policy._leftovers(result.text, "seen 660000000010", *arguments) == "identifier"
    assert policy._leftovers(result.text, "a@example.org", *arguments) == "address_or_path"
    assert policy._leftovers(HOLDEM, "", *arguments) == "name"
    assert policy._leftovers(result.text, "\x00: folds", *arguments) == ""


# ------------------------------------------------------------------ encodings


def test_byte_order_mark_and_crlf_survive():
    raw = b"\xef\xbb\xbf" + MIXED.replace("\n", "\r\n").encode("utf-8")
    result = run(decode_source(raw))
    assert codes(result) == set()
    written = encode_output(result.text)
    assert written.startswith(b"\xef\xbb\xbfPokerStars Hand #")
    assert written.count(b"\r\n") == written.count(b"\n")
    assert written.replace(b"\r\n", b"\n") == b"\xef\xbb\xbf" + encode_output(run(MIXED).text)


@pytest.mark.parametrize(
    "raw",
    [HOLDEM.encode("utf-16"), "Zoë".encode("cp1252"), b"\x81\xfeMARKBYTES", b"a\x00b"],
    ids=["utf16", "cp1252", "binary", "nul"],
)
def test_anything_but_utf8_is_refused_without_replacement(raw):
    with pytest.raises(BatchError) as error:
        decode_source(raw)
    assert error.value.code == "privacy.unsupported_encoding"
    assert "MARK" not in str(error.value)
