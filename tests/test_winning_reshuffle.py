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
        # The header regex accepts any whitespace between the words.
        ("Omaha\tReshuffle", "omahahi"),
        ("5Card Omaha Reshuffle", "5_omahahi"),
    ],
)
def test_reshuffle_suffix_keeps_the_game(config: Config, game: str, category: str) -> None:
    header = f"Hand #1 - {game} (Pot Limit) - $0.02/$0.05 - 2026/01/01 12:00:00 UTC\n"
    parser = Winning(config=config, in_path=str(PLO_RESHUFFLE), autostart=False)

    assert parser.determineGameType(header)["category"] == category


def test_tab_in_the_limit_does_not_stop_the_file(config: Config, tmp_path: Path) -> None:
    hand = PLO_RESHUFFLE.read_text(encoding="utf-8").strip()
    path = tmp_path / "tab.txt"
    path.write_text("\n\n\n".join((hand.replace("Pot Limit", "Pot\tLimit"), hand)), encoding="utf-8")

    hands = Winning(config=config, in_path=str(path), autostart=True).getProcessedHands()

    assert [parsed.gametype["limitType"] for parsed in hands] == ["pl", "pl"]
