"""Independent synthetic Poker Mavens signature and chip accounting controls."""

from decimal import Decimal

import pytest

from fpdb_3_legacy.poker_mavens_text import (
    read_mavens_file,
    read_mavens_header,
    read_mavens_settlement,
    split_mavens_hands,
)


def example(refund=False):
    stakes = "500/1000 Ante 75" if refund else "150/300 Ante 25"
    seats = ["Seat 1: Aster (9075)", "Seat 2: Beryl (4075)"] if refund else [
        "Seat 1: Aster (7476)", "Seat 2: Beryl (7476)", "Seat 3: Cedar (1000)",
        "Seat 4: Dune (1000)", "Seat 5: Elm (1000)",
    ]
    names = [s.split(": ")[1].split(" ")[0] for s in seats]
    ante = 75 if refund else 25
    header = "\n".join(["Hand #700-2 - 2026-01-02 12:00:00",
                        f"Game: NL Hold'em (100+5) - Blinds {stakes}", "Site: Example",
                        "Version: PM8.00", "Table: Test", "Type: Tournament (#42)", *seats])
    posts = "\n".join(f"{n} posts ante {ante}" for n in names)
    if refund:
        actions = """Aster posts small blind 500
Beryl posts big blind 1000
** Hole Cards ** [2 players]
Aster raises to 9000 (All-in)
Beryl calls 3000 (All-in)
Aster refunded 5000
Aster wins Pot (8150)
** Summary **
Board: [], Rabbit: [], Players: 2, Pots: 1, Total: 8150, Rake: 0, End: Showdown
Seat 1: Aster (+4075) [?? ??] Won
Seat 2: Beryl (-4075) [?? ??] Lost"""
    else:
        actions = """Aster posts small blind 150
Beryl posts big blind 300
** Hole Cards ** [5 players]
Aster raises to 7451 (All-in)
Beryl calls 7151 (All-in)
Cedar folds
Dune folds
Elm folds
Aster wins Pot (15027)
** Summary **
Board: [], Rabbit: [], Players: 5, Pots: 1, Total: 15027, Rake: 0, End: Showdown
Seat 1: Aster (+7551) [?? ??] Won
Seat 2: Beryl (-7476) [?? ??] Lost
Seat 3: Cedar (-25) Folded
Seat 4: Dune (-25) Folded
Seat 5: Elm (-25) Folded"""
    return header + "\n" + posts + "\n" + actions


@pytest.mark.parametrize("refund, total, winner", [(False, 15027, 7551), (True, 8150, 4075)])
def test_chip_movements_and_summary(refund, total, winner):
    text = example(refund)
    header = read_mavens_header(text)
    ledger = read_mavens_settlement(text, header)
    assert header.identity == ("Example", "700-2", "42")
    assert header.buyin == 100 and header.fee == 5 and header.tournament == "42"
    assert sum(ledger.awards.values()) == total
    assert ledger.net["Aster"] == winner
    assert ledger.net["Beryl"] == (-4075 if refund else -7476)
    assert ledger.returned["Aster"] == (5000 if refund else 0)
    if not refund:
        assert [ledger.net[n] for n in ("Cedar", "Dune", "Elm")] == [Decimal(-25)] * 3


def test_boundaries_and_signature_are_independent():
    first = example().replace("Version: PM8.00\n", "")
    second = example().replace("700-2", "700-3").replace("PM8.00", "PM9.00")
    hands = split_mavens_hands(first + "\n" + second)
    assert len(hands) == 2
    assert read_mavens_header(hands[0]).version is None
    assert not read_mavens_header(hands[1]).supported
    with pytest.raises(ValueError, match="signature"):
        read_mavens_header("Hand #700-2 - 2026-01-02 12:00:00")
    with pytest.raises(ValueError, match="Unsupported"):
        read_mavens_settlement(second, read_mavens_header(second))


def test_swapped_award_and_duplicate_refund_are_rejected():
    text = example().replace("Aster wins Pot", "Beryl wins Pot")
    with pytest.raises(ValueError, match="seat settlement"):
        read_mavens_settlement(text, read_mavens_header(text))
    text = example(True).replace("Aster refunded 5000", "Aster refunded 5000\nAster refunded 5000")
    with pytest.raises(ValueError, match="return"):
        read_mavens_settlement(text, read_mavens_header(text))


def test_minor_versions_and_tournament_scope():
    text = example().replace("PM8.00", "PM8.12")
    assert read_mavens_header(text).supported
    assert not read_mavens_header(text.replace("Type: Tournament (#42)", "")).supported
    with pytest.raises(ValueError, match="Ambiguous"):
        read_mavens_header(text + "\nVersion: PM8.13")


def test_bom_and_crlf_preserve_boundaries_and_settlement():
    text = "\ufeff" + example(True).replace("\n", "\r\n")
    assert len(split_mavens_hands(text)) == 1
    header = read_mavens_header(text)
    assert read_mavens_settlement(text, header).net["Aster"] == 4075


def test_truncated_middle_hand_does_not_consume_the_next():
    first = example().replace("700-2", "700-1")
    truncated = example().split("** Summary **")[0]
    last = example(True).replace("700-2", "700-3")
    blocks = split_mavens_hands("\n".join((first, truncated, last)))
    assert len(blocks) == 3
    with pytest.raises(ValueError, match="summary"):
        read_mavens_settlement(blocks[1], read_mavens_header(blocks[1]))
    assert read_mavens_settlement(blocks[2], read_mavens_header(blocks[2])).net["Aster"] == 4075


def test_unknown_players_and_swapped_seats_are_rejected():
    text = example()
    header = read_mavens_header(text)
    with pytest.raises(ValueError, match="Unknown Poker Mavens player"):
        read_mavens_settlement(text.replace("Cedar folds", "Unknown calls 1\nCedar folds"), header)
    with pytest.raises(ValueError, match="seat settlement"):
        read_mavens_settlement(text.replace("Seat 1: Aster (+7551)", "Seat 9: Aster (+7551)"), header)
    with pytest.raises(ValueError, match="seat settlement"):
        read_mavens_settlement(text + "\nSeat 9: unknown", header)


def test_legacy_tournament_and_scope():
    text = example().replace("Version: PM8.00\n", "").replace("Type: Tournament (#42)\n", "")
    header = read_mavens_header(text, tournament="42")
    assert header.version is None and header.supported
    assert header.identity == ("Example", "700-2", "42")
    assert header.identity != read_mavens_header(text, tournament="43").identity
    assert read_mavens_settlement(text, header).net["Aster"] == 7551
    assert read_mavens_header(text).supported
    with pytest.raises(ValueError, match="signature"):
        read_mavens_header(text.replace("(100+5)", "(400 - 2000)"))


@pytest.mark.parametrize("marker", ['Starting tournament 42', 'System: "Starting tournament 42"'])
def test_file_tournament_context_survives_truncated_hands(marker):
    legacy = example().replace("Version: PM8.00\n", "").replace("Type: Tournament (#42)\n", "")
    truncated = legacy.split("** Summary **")[0].replace("700-2", "700-3")
    records = read_mavens_file("\ufeff" + "\r\n".join(
        (marker, legacy, truncated, 'System: "Starting tournament 43"', legacy.replace("700-2", "700-4"))
    ))
    assert [r.tournament for r in records] == ["42", "42", "43"]
    headers = [read_mavens_header(r.text, tournament=r.tournament) for r in records]
    assert [h.tournament for h in headers] == ["42", "42", "43"]
    assert read_mavens_settlement(records[2].text, headers[2]).net["Aster"] == 7551
    with pytest.raises(ValueError, match="summary"):
        read_mavens_settlement(records[1].text, headers[1])


def test_versioned_headers_require_matching_type_even_with_file_context():
    text = example().replace("Type: Tournament (#42)\n", "")
    assert not read_mavens_header(text, tournament="42").supported
    with pytest.raises(ValueError, match="Conflicting"):
        read_mavens_header(example(), tournament="43")
    with pytest.raises(ValueError, match="run number"):
        read_mavens_file("Starting tournament unknown\n" + text)


@pytest.mark.parametrize("buyin", ["($100+$5)", "(100 chips+5 chips)"])
def test_decorated_buyin_and_informational_lines(buyin):
    text = example().replace("(100+5)", buyin).replace(
        "Cedar posts ante 25", "Cedar posts ante 25 (All-in)"
    ).replace("Cedar (1000)", "Cedar (25)").replace(
        "Aster wins Pot (15027)",
        "Aster wins Pot (15027)\nAster wins 100 chips for Beryl bounty\n"
        "Aster wins shootout table and advances to next round when remaining tables finish",
    )
    header = read_mavens_header(text)
    assert header.buyin == 100 and header.fee == 5
    assert read_mavens_settlement(text, header).net["Aster"] == 7551


def test_inactive_seats_and_summary_validation():
    text = example().replace("Table: Test", "Table: Test ** Summary **").replace(
        "Seat 1: Aster", "Seat 6: Fox (1000) - sitting out\nSeat 1: Aster", 1
    )
    header = read_mavens_header(text)
    assert header.inactive_seats == frozenset({6})
    assert read_mavens_settlement(text, header).net["Aster"] == 7551
    for invalid in (
        text.replace("Elm (-25) Folded", "Elm (-25)"),
        text.replace("Seat 1: Aster (+7551)", "Seat 2: Aster (+7551)"),
        text.replace("Rake: 0", "Rake: 1"),
        text + "\n** Summary **",
    ):
        with pytest.raises(ValueError):
            read_mavens_settlement(invalid, header)
    with pytest.raises(ValueError, match="header"):
        read_mavens_settlement(text.replace("700-2", "700-3"), header)


def test_combined_blind_uses_only_live_chips_for_raise_to():
    text = example(True).replace("Aster (9075)", "Aster (9575)").replace(
        "Aster posts small blind 500\nBeryl posts big blind 1000", "Aster posts small & big blind 1500"
    ).replace("calls 3000", "calls 4000").replace("refunded 5000", "refunded 5500")
    assert read_mavens_settlement(text, read_mavens_header(text)).committed["Aster"] == 4075


@pytest.mark.parametrize("marker", ['System: "Starting tournament unknown"', "Starting tournament unknown"])
def test_invalid_tournament_marker_cannot_reuse_previous_run(marker):
    with pytest.raises(ValueError, match="run number"):
        read_mavens_file('System: "Starting tournament 42"\n' + example() + "\n" + marker + "\n" + example())


@pytest.mark.parametrize("tournament", ["", "unknown", "１２", 42])
def test_invalid_caller_tournament_is_rejected(tournament):
    legacy = example().replace("Version: PM8.00\n", "").replace("Type: Tournament (#42)\n", "")
    with pytest.raises(ValueError, match="run number"):
        read_mavens_header(legacy, tournament=tournament)
