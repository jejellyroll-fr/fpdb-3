"""Compare captured native summaries with the existing ledger, without writes."""

from decimal import Decimal
from pathlib import Path

import pytest
from test_phenom_converter import HISTORY, make_legacy_config
from test_winamax_blind_accounting_1591 import Config as WinamaxConfig

from fpdb_3_legacy.native_settlement_evidence import (
    capture_native_summary,
    compare_seat_contributions,
    reconcile_native_summary,
)
from fpdb_3_legacy.PhenomToFpdb import Phenom
from fpdb_3_legacy.WinamaxToFpdb import Winamax

WINAMAX = (
    Path(__file__).resolve().parents[1]
    / "regression-test-files/cash/Winamax/Flop/PLO-5max-EUR-2.00-4.00-201412.sb.oop.txt"
)


def test_phenom_gross_summary_is_captured_before_parse(tmp_path):
    summary = capture_native_summary("Phenom", HISTORY)
    assert (summary.convention, summary.declared, summary.charges) == ("gross", 1200, 10)
    parser = Phenom(config=make_legacy_config(tmp_path), in_path=str(tmp_path / "unused.txt"), autostart=False)
    hand = parser.processHand(HISTORY)
    check = reconcile_native_summary(hand, summary)
    assert check.ledger is not None
    assert check.ledger.status == "totals_balanced", check.ledger
    assert (check.ledger.amounts.gross, check.ledger.amounts.returned) == (1200, 200)
    assert (check.ledger.amounts.paid, check.ledger.amounts.charges) == (990, 10)
    wrong = capture_native_summary("Phenom", HISTORY.replace("Total pot $12.00", "Total pot $12.01"))
    assert reconcile_native_summary(hand, wrong).ledger.reason == "declared_total_mismatch"


def test_winamax_summary_and_forced_seats(tmp_path):
    source = WINAMAX.read_text(encoding="utf-8").split("\n\n")[0] + "\n"
    summary = capture_native_summary("Winamax", source)
    assert (summary.convention, summary.declared, summary.charges) == ("gross_after_charges", 5600, 0)
    path = tmp_path / "hand.txt"
    path.write_text(source, encoding="utf-8")
    (hand,) = Winamax(config=WinamaxConfig(), in_path=str(path), autostart=True).getProcessedHands()
    check = reconcile_native_summary(hand, summary)
    assert check.ledger is not None
    assert check.ledger.status == "totals_balanced", check.ledger
    assert hand.pot.common["Incognito 2"] == Decimal("2")
    assert hand.pot.committed["Incognito 2"] == 0
    # Native posts and raises, less the uncalled excess, in cents by seat.
    expected = {1: 0, 2: 200, 3: 1200, 4: 200, 5: 1200}
    assert compare_seat_contributions(hand, expected).status == "balanced"
    hand.pot.common["Incognito 2"] -= Decimal(".01")
    hand.pot.committed["Incognito 4"] += Decimal(".01")
    assert compare_seat_contributions(hand, expected).differences == ((2, 200, 199), (4, 200, 201))
    assert compare_seat_contributions(hand, {1: 0}).status == "insufficient"
    assert (check.ledger.amounts.gross, check.ledger.amounts.returned, check.ledger.amounts.paid) == (5600, 2800, 2800)
    wrong = capture_native_summary("Winamax", source.replace("Total pot 56€", "Total pot 57€"))
    assert reconcile_native_summary(hand, wrong).ledger.reason == "declared_total_mismatch"


@pytest.mark.parametrize(
    ("filename", "declared", "charges", "gross", "returned", "paid"),
    [
        ("5-Card-PLO-6max-EUR-2.00-4.00-201611.raiseTo.txt", 47148, 300, 47448, 0, 47148),
        ("PLO-5max-EUR-1.00-2.00-201611.post.both.txt", 1548, 52, 1600, 800, 748),
    ],
)
def test_winamax_summary_convention_with_rake_and_returns(tmp_path, filename, declared, charges, gross, returned, paid):
    source = (WINAMAX.parent / filename).read_text(encoding="utf-8").split("\n\n")[0] + "\n"
    summary = capture_native_summary("Winamax", source)
    assert (summary.declared, summary.charges) == (declared, charges)
    path = tmp_path / "hand.txt"
    path.write_text(source, encoding="utf-8")
    (hand,) = Winamax(config=WinamaxConfig(), in_path=str(path), autostart=True).getProcessedHands()
    ledger = reconcile_native_summary(hand, summary).ledger
    assert ledger.status == "totals_balanced"
    assert (ledger.amounts.gross, ledger.amounts.returned, ledger.amounts.paid) == (gross, returned, paid)
    assert ledger.amounts.residual == 0


@pytest.mark.parametrize(
    ("room", "source", "status", "reason"),
    [
        ("Other", "", "unsupported", "unsupported_source"),
        ("Winamax", "Winamax Poker - Tournament", "unsupported", "unsupported_format"),
        ("Phenom", HISTORY.replace("Total pot", "Missing pot"), "insufficient", "missing_summary"),
        ("Phenom", HISTORY + "\nTotal pot $12.00 | Rake $0.10\n", "conflicting", "duplicate_summary"),
    ],
)
def test_missing_and_unsupported_source_never_imply_zero(room, source, status, reason):
    summary = capture_native_summary(room, source)
    assert (summary.status, summary.reason, summary.charges) == (status, reason, None)
    assert reconcile_native_summary(None, summary).ledger is None
