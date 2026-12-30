"""Independent copy mutations and native settlement evidence (#1629)."""

from copy import deepcopy
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest

from fpdb_3_legacy.anonymize_hh import _parse, _temp_config
from fpdb_3_legacy.hh_copy_validation import (
    CopyTransforms,
    compare_parsed_copies,
    compare_pokerstars_batch,
    compare_pokerstars_copies,
)
from fpdb_3_legacy.parser_registry import get_parser_class
from tests.helpers import analytics_golden as golden

D = Decimal


def hand(a="Alpha", b="Beta"):
    return SimpleNamespace(
        sitename="PokerStars.COM",
        handid="100",
        tourNo="200",
        tablename="Table A",
        startTime=datetime(2026, 1, 1, tzinfo=UTC),
        gametype={"category": "holdem", "split": False},
        buttonpos=1,
        players=[(1, a, "100"), (2, b, "100")],
        hero=a,
        sitout=set(),
        dealt={a},
        shown={b},
        mucked=set(),
        actions={"PREFLOP": [(a, "raises", D(5)), (b, "calls", D(5))]},
        bets={"PREFLOP": {a: [D(5)], b: [D(5)]}},
        board={"FLOP": ["As", "Ks", "Qh"]},
        holecards={"PREFLOP": {a: [[], ["Jh", "Th"]]}},
        discards={"DRAWONE": {b: ["2c"]}},
        winningHand={},
        pot=SimpleNamespace(
            returned={a: D(5)},
            committed={a: D(55), b: D(45)},
            common={a: D(0), b: D(0)},
            antes={a: D(0), b: D(0)},
            pots=[(D(60), {a, b}), (D(40), {a, b})],
        ),
        collectees={a: D(60), b: D(40)},
        collected=[(a, "60"), (b, "40")],
        totalcollected=D(100),
        totalpot=D(100),
        rake=D(0),
        handText=f"""Uncalled bet ($5) returned to {a}
{a} collected $60 from main pot
{b} collected $40 from side pot-1
*** SUMMARY ***
Total pot $100 | Rake $0
""",
    )


def test_declared_transformations_preserve_all_fields():
    original = hand()
    copied = hand("Hero", "Player1")
    copied.handid = "101"
    copied.tourNo = "201"
    copied.tablename = "Table B"
    copied.startTime += timedelta(hours=2)
    transforms = CopyTransforms(
        names={"Alpha": "Hero", "Beta": "Player1"},
        hand_ids={"100": "101"},
        tournament_ids={"200": "201"},
        table_names={"Table A": "Table B"},
        time_shift=timedelta(hours=2),
    )
    assert compare_pokerstars_copies([original], [copied], transforms).matches
    assert not compare_parsed_copies([original], [copied]).matches


@pytest.mark.parametrize(
    "mutation,field",
    [
        ("swap", "actions"),
        ("card", "holecards"),
        ("return", "returns"),
        ("transfer", "awards"),
        ("pot", "pots"),
        ("rake", "rake"),
        ("seat", "players"),
        ("time", "time"),
        ("game", "game"),
        ("board", "board"),
    ],
)
def test_independent_mutations_are_detected(mutation, field):
    original = hand()
    copied = deepcopy(original)
    changes = {
        "swap": lambda h: h.actions["PREFLOP"].__setitem__(0, ("Beta", "raises", D(5))),
        "card": lambda h: h.holecards["PREFLOP"]["Alpha"][1].__setitem__(0, "3h"),
        "return": lambda h: h.pot.returned.__setitem__("Alpha", D(4)),
        "transfer": lambda h: setattr(h, "collectees", {"Alpha": D(59), "Beta": D(41)}),
        "pot": lambda h: h.pot.pots.__setitem__(1, (D(41), {"Alpha", "Beta"})),
        "rake": lambda h: setattr(h, "rake", D(1)),
        "seat": lambda h: h.players.__setitem__(0, (2, "Alpha", "100")),
        "time": lambda h: setattr(h, "startTime", h.startTime + timedelta(seconds=1)),
        "game": lambda h: h.gametype.__setitem__("category", "omahahi"),
        "board": lambda h: h.board["FLOP"].__setitem__(0, "2c"),
    }
    changes[mutation](copied)
    result = compare_parsed_copies([original], [copied])
    assert not result.matches
    assert field in {difference.field for difference in result.differences}
    assert "Alpha" not in repr(result)


def test_native_side_labels_and_parser_agreement_are_required():
    original = hand()
    copied = deepcopy(original)
    copied.handText = copied.handText.replace("side pot-1", "main pot")
    assert compare_parsed_copies([original], [copied]).matches
    result = compare_pokerstars_copies([original], [copied])
    assert "native_awards" in {difference.field for difference in result.differences}
    copied = deepcopy(original)
    copied.collectees = {"Alpha": D(59), "Beta": D(41)}
    result = compare_pokerstars_copies([original], [copied])
    assert "native_settlement_unverified" in {difference.field for difference in result.differences}


def test_missing_or_ambiguous_evidence_is_not_verified():
    original = hand()
    copied = deepcopy(original)
    copied.gametype["split"] = True
    assert not compare_pokerstars_copies([original], [copied]).matches
    copied = deepcopy(original)
    copied.handText = copied.handText.replace("from main pot", "from unknown pot")
    assert not compare_pokerstars_copies([original], [copied]).matches
    del copied.pot.returned
    assert not compare_parsed_copies([original], [copied]).matches
    assert not compare_parsed_copies([original], []).matches
    assert not compare_parsed_copies([original], [original], CopyTransforms(names={"Alpha": "X", "Beta": "X"})).matches


def test_native_evidence_from_real_stars_parser(tmp_path):
    parsed = _parse(get_parser_class("PokerStars"), _temp_config(tmp_path), golden.golden_files()[0])
    assert len(parsed.hands) == 1
    assert compare_pokerstars_copies(parsed.hands, parsed.hands).matches


def test_native_side_pot_summary_with_trailing_period(tmp_path):
    fixture = Path(__file__).parent / "fixtures/hands/pokerstars/holdem/side_pot_returned.txt"
    parsed = _parse(get_parser_class("PokerStars"), _temp_config(tmp_path), fixture)
    assert len(parsed.hands) == 1
    assert compare_pokerstars_copies(parsed.hands, parsed.hands).matches


def test_native_summary_changes_are_detected():
    original = hand()
    original.handText += "Seat 1: Alpha collected ($60)\n"
    copied = deepcopy(original)
    copied.handText = copied.handText.replace("collected ($60)", "collected ($59)")
    assert compare_parsed_copies([original], [copied]).matches
    assert not compare_pokerstars_copies([original], [copied]).matches
    assert not compare_pokerstars_copies([], []).matches


def test_batch_blocks_partial_missing_and_reordered_files():
    first = SimpleNamespace(hands=[hand()], failed=0, seat_evidence=[[(1, "Alpha"), (2, "Beta")]])
    second = deepcopy(first)
    second.hands[0].handid = "101"
    assert compare_pokerstars_batch([first, second], [first, second]).matches
    assert not compare_pokerstars_batch([first, second], [second, first]).matches
    broken = deepcopy(first)
    broken.failed = 1
    assert compare_pokerstars_batch([first], [broken]).differences[0].field == "incomplete_parse"
    broken.failed = 0
    broken.hands = []
    assert compare_pokerstars_batch([first], [broken]).differences[0].field == "native_summary_unverified"
    assert not compare_pokerstars_batch([], []).matches
    assert not compare_pokerstars_batch([first], []).matches


def draw_hand():
    result = hand()
    result.gametype["category"] = "27_3draw"
    result.handText = """*** FIRST DRAW ***
Alpha: discards 2 cards [2c 3d]
Dealt to Alpha [As Ks Qs] [4h 5h]
Beta: stands pat
*** SECOND DRAW ***
Alpha: stands pat
Beta: discards 1 card [6s]
Uncalled bet ($5) returned to Alpha
Alpha collected $60 from main pot
Beta collected $40 from side pot-1
*** SUMMARY ***
Total pot $100 | Rake $0
"""
    return result


@pytest.mark.parametrize(
    "old,new",
    [
        ("Alpha: discards 2 cards [2c 3d]", "Unknown: discards 2 cards [2c 3d]"),
        ("[2c 3d]", "[2c]"),
        ("[2c 3d]", "[2c 2c]"),
        ("discards 2 cards [2c 3d]", "discards"),
        ("stands pat", "stands pat invalid"),
        ("Beta: stands pat", "Beta: stands pat\nBeta: stands pat"),
        ("*** SECOND DRAW ***", "*** THIRD DRAW ***"),
        ("*** FIRST DRAW ***", "*** DRAW ***"),
        ("Dealt to Alpha", "Dealt to Unknown"),
    ],
)
def test_ambiguous_native_draws_cannot_certify_even_identical_copies(old, new):
    original = draw_hand()
    assert compare_pokerstars_copies([original], [original]).matches
    original.handText = original.handText.replace(old, new)
    findings = compare_pokerstars_copies([original], [original]).differences
    assert "native_draws" in {item.field for item in findings}


def test_missing_native_return_cannot_certify_parser_inference():
    original = hand()
    original.handText = original.handText.replace("Uncalled bet ($5) returned to Alpha\n", "")
    findings = compare_pokerstars_copies([original], [original]).differences
    assert "native_settlement_unverified" in {item.field for item in findings}


@pytest.mark.parametrize("summary", ["", "Total pot $101 | Rake $0", "Total pot $100 | Rake $1",
                                     "Total pot $100 | Rake $0\nTotal pot $100 | Rake $0"])
def test_native_totals_must_be_explicit_and_conserved(summary):
    original = hand()
    original.handText = original.handText.replace("Total pot $100 | Rake $0", summary)
    findings = compare_pokerstars_copies([original], [original]).differences
    assert "native_settlement_unverified" in {item.field for item in findings}


def test_native_rake_and_awards_must_conserve_even_when_both_copies_agree():
    original = hand()
    original.handText = original.handText.replace("$100 | Rake $0", "$102 | Rake $2")
    original.totalpot, original.rake = D(102), D(2)
    assert compare_pokerstars_copies([original], [original]).matches
    original.collectees["Alpha"] = D(59)
    original.handText = original.handText.replace("Alpha collected $60", "Alpha collected $59")
    findings = compare_pokerstars_copies([original], [original]).differences
    assert "native_settlement_unverified" in {item.field for item in findings}


@pytest.mark.parametrize("separator", [" ", ". "])
def test_native_pot_labels_with_or_without_periods_are_accepted(separator):
    original = hand()
    original.handText = original.handText.replace(
        "Total pot $100 | Rake $0",
        f"Total pot $100 Main pot $60{separator}Side pot-1 $40. | Rake $0",
    )
    assert compare_pokerstars_copies([original], [original]).matches


def test_native_settlement_rejects_mixed_currency_even_if_copies_agree():
    original = hand()
    original.handText = original.handText.replace("Alpha collected $60", "Alpha collected €60")
    findings = compare_pokerstars_copies([original], [original]).differences
    assert "native_settlement_unverified" in {item.field for item in findings}


def test_native_all_in_marker_is_not_lost_by_converter(tmp_path):
    from tests.helpers.hh_synthetic import HOLDEM_HAND

    source = HOLDEM_HAND.replace("Seat 3: Charlie (1500 in chips)", "Seat 3: Charlie (60 in chips)")
    source = source.replace("Charlie: bets 30", "Charlie: bets 30 and is all-in")
    copied = source.replace(" and is all-in", "")
    paths = [tmp_path / "source.txt", tmp_path / "copy.txt"]
    for path, text in zip(paths, (source, copied), strict=True):
        path.write_text(text, encoding="utf-8")
    parsed = [_parse(get_parser_class("PokerStars"), _temp_config(tmp_path), path) for path in paths]
    assert all(not result.failed and len(result.hands) == 1 for result in parsed)
    assert compare_parsed_copies(parsed[0].hands, parsed[1].hands).matches
    findings = compare_pokerstars_copies(parsed[0].hands, parsed[1].hands).differences
    assert {item.field for item in findings} == {"native_actions"}


def test_player_named_like_action_is_not_a_seat_action(tmp_path):
    from tests.helpers.hh_synthetic import HOLDEM_HAND

    source = HOLDEM_HAND.replace("Charlie", "calls")
    path = tmp_path / "source.txt"
    path.write_text(source, encoding="utf-8")
    parsed = _parse(get_parser_class("PokerStars"), _temp_config(tmp_path), path)
    assert not parsed.failed and len(parsed.hands) == 1
    assert compare_pokerstars_copies(parsed.hands, parsed.hands).matches
