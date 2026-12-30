"""ACR/WPN "Reshuffle" tables: plain Omaha is read like its 4- and 5-card forms.

The current format names four-card Omaha both "4Card Omaha" and "Omaha", but
only the "4Card"/"5Card" names were accepted with a "Reshuffle" suffix, so every
"Omaha Reshuffle" hand failed in ``determineGameType``.
"""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest

from fpdb_3_legacy.Configuration import Config
from fpdb_3_legacy.HandHistoryConverter import FpdbParseError
from fpdb_3_legacy.WinningToFpdb import Winning

ROOT = Path(__file__).resolve().parents[1]
PLO_RESHUFFLE = ROOT / "tests" / "fixtures" / "hands" / "winning" / "plo_reshuffle_2026.txt"


@pytest.fixture(scope="module")
def config() -> Config:
    return Config()


def _hand(config: Config, path: Path):
    hands = Winning(config=config, in_path=str(path), autostart=True).getProcessedHands()
    assert len(hands) == 1
    return hands[0]


def test_omaha_reshuffle_hand_is_imported(config: Config) -> None:
    hand = _hand(config, PLO_RESHUFFLE)

    assert hand.gametype["type"] == "ring"
    assert hand.gametype["currency"] == "USD"
    assert hand.gametype["category"] == "omahahi"
    assert hand.gametype["limitType"] == "pl"
    assert hand.totalpot == Decimal("0.30")
    assert hand.rake == Decimal("0.01")
    assert hand.collectees == {"carol": Decimal("0.29")}


@pytest.mark.parametrize(
    ("game", "category"),
    [
        ("Omaha", "omahahi"),
        ("Omaha Reshuffle", "omahahi"),
        ("Omaha H/L", "omahahilo"),
        ("Omaha H/L Reshuffle", "omahahilo"),
        # The header regex accepts any whitespace between the words.
        ("Omaha\tReshuffle", "omahahi"),
        ("5Card Omaha Reshuffle", "5_omahahi"),
        ("5Card Omaha H/L Reshuffle", "5_omaha8"),
    ],
)
def test_reshuffle_suffix_keeps_the_game(config: Config, game: str, category: str) -> None:
    header = f"Hand #1 - {game} (Pot Limit) - $0.02/$0.05 - 2026/01/01 12:00:00 UTC\n"
    parser = Winning(config=config, in_path=str(PLO_RESHUFFLE), autostart=False)

    assert parser.determineGameType(header)["category"] == category


def test_unknown_reshuffle_suffix_is_rejected(config: Config) -> None:
    parser = Winning(config=config, in_path=str(PLO_RESHUFFLE), autostart=False)
    with pytest.raises(FpdbParseError):
        parser.determineGameType(
            "Hand #1 - Omaha H/L Reshuffle Unknown (Pot Limit) - $0.02/$0.05 - 2026/01/01 12:00:00 UTC\n"
        )


@pytest.mark.parametrize("ante", ["", ", Ante $0.50"])
def test_stud_hilo_header_ante(config: Config, ante: str) -> None:
    parser = Winning(config=config, in_path=str(PLO_RESHUFFLE), autostart=False)
    header = f"Hand #2 - 7Stud H/L (Fixed Limit) - $2.00/$4.00{ante} - 2026/01/01 12:00:00 UTC\n"
    assert parser.re_identify.search(header)
    game = parser.determineGameType(header)
    assert (game["base"], game["category"], game["limitType"]) == ("stud", "studhilo", "fl")
    assert (game["type"], game["currency"]) == ("ring", "USD")
    assert game.get("ante") == (Decimal("0.50") if ante else None)


@pytest.mark.parametrize("stakes", ["$2.00/$4.00, Ante $0..50", "$2.00/$4.00, Ante 0.50", "2.00/4.00, Ante $0.50"])
def test_invalid_stud_ante_header(config: Config, stakes: str) -> None:
    parser = Winning(config=config, in_path=str(PLO_RESHUFFLE), autostart=False)
    with pytest.raises(FpdbParseError):
        parser.determineGameType(f"Hand #2 - 7Stud H/L (Fixed Limit) - {stakes} - 2026/01/01 12:00:00 UTC\n")


def test_tab_in_the_limit_does_not_stop_the_file(config: Config, tmp_path: Path) -> None:
    hand = PLO_RESHUFFLE.read_text(encoding="utf-8").strip()
    path = tmp_path / "tab.txt"
    path.write_text("\n\n\n".join((hand.replace("Pot Limit", "Pot\tLimit"), hand)), encoding="utf-8")

    hands = Winning(config=config, in_path=str(path), autostart=True).getProcessedHands()

    assert [parsed.gametype["limitType"] for parsed in hands] == ["pl", "pl"]
