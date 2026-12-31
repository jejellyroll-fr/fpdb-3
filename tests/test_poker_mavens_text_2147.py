"""Independent synthetic Poker Mavens signature and chip accounting controls."""

from decimal import Decimal

import pytest

from fpdb_3_legacy.poker_mavens_text import read_mavens_header, read_mavens_settlement, split_mavens_hands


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
    assert header.identity == ("Example", "700-2")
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
