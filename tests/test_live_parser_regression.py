"""File-by-file golden regression harness for actively supported poker rooms."""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest

from fpdb_3_legacy.AbsoluteToFpdb import Absolute
from fpdb_3_legacy.BetclicToFpdb import Betclic
from fpdb_3_legacy.BetfairToFpdb import Betfair
from fpdb_3_legacy.BetOnlineToFpdb import BetOnline
from fpdb_3_legacy.BetRiversToFpdb import BetRivers
from fpdb_3_legacy.BossToFpdb import Boss
from fpdb_3_legacy.BovadaToFpdb import Bovada
from fpdb_3_legacy.CakeToFpdb import Cake
from fpdb_3_legacy.CoinPokerToFpdb import CoinPoker
from fpdb_3_legacy.Configuration import Config
from fpdb_3_legacy.EnetToFpdb import Enet
from fpdb_3_legacy.EntractionToFpdb import Entraction
from fpdb_3_legacy.EverestToFpdb import Everest
from fpdb_3_legacy.EverleafToFpdb import Everleaf
from fpdb_3_legacy.FulltiltToFpdb import Fulltilt
from fpdb_3_legacy.GGPokerToFpdb import GGPoker
from fpdb_3_legacy.iPoker.base import iPoker
from fpdb_3_legacy.KingsClubToFpdb import KingsClub
from fpdb_3_legacy.MergeToFpdb import Merge
from fpdb_3_legacy.MicrogamingToFpdb import Microgaming
from fpdb_3_legacy.OnGameToFpdb import OnGame
from fpdb_3_legacy.PacificPokerToFpdb import PacificPoker
from fpdb_3_legacy.PartyPokerToFpdb import PartyPoker
from fpdb_3_legacy.PkrToFpdb import Pkr
from fpdb_3_legacy.PokerStarsToFpdb import PokerStars
from fpdb_3_legacy.PokerTrackerToFpdb import PokerTracker
from fpdb_3_legacy.SealsWithClubsToFpdb import SealsWithClubs
from fpdb_3_legacy.UnibetToFpdb import Unibet
from fpdb_3_legacy.WinamaxToFpdb import Winamax
from fpdb_3_legacy.WinningToFpdb import Winning
from tests.helpers.parser_regression import file_snapshot, snapshot_digest

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures" / "hands"
REGRESSION_FILES = ROOT / "regression-test-files" / "cash"
TOUR_REGRESSION_FILES = ROOT / "regression-test-files" / "tour"
MANIFEST_PATH = FIXTURES / "live_parser_snapshots.json"

ROOMS = {
    "betclic": (Betclic, sorted((FIXTURES / "betclic").rglob("*.txt"))),
    "bovada": (Bovada, sorted((FIXTURES / "bovada").rglob("*.txt"))),
    "cake": (Cake, sorted((FIXTURES / "cake").rglob("*.txt"))),
    "ggpoker": (GGPoker, sorted((FIXTURES / "ggpoker").rglob("*.txt"))),
    "kingclub": (KingsClub, sorted((FIXTURES / "kingclub").rglob("*.txt"))),
    "pacific": (PacificPoker, sorted((FIXTURES / "pacific").rglob("*.txt"))),
    "partypoker": (PartyPoker, sorted((FIXTURES / "partypoker").rglob("*.txt"))),
    "pokerstars": (PokerStars, sorted((FIXTURES / "pokerstars").rglob("*.txt"))),
    "unibet": (Unibet, sorted((FIXTURES / "unibet").rglob("*.txt"))),
    "winamax": (Winamax, [FIXTURES / "winamax" / "nlhe_cash.txt"]),
    "winning": (Winning, sorted((FIXTURES / "winning").rglob("*.txt"))),
}


def test_fulltilt_player_regex_compilation_does_not_mutate_class_metadata() -> None:
    parser = Fulltilt.__new__(Fulltilt)
    parser.compiledPlayers = set()
    original_substitutions = dict(Fulltilt.substitutions)

    parser.compilePlayerRegexs(SimpleNamespace(players=[(1, "Alice", 100), (2, "Bob", 100)]))

    assert Fulltilt.substitutions == original_substitutions
    assert "PLAYERS" not in Fulltilt.substitutions


# Every hand-history file the project ships, parsed by the converter of its
# room. The corpus was already versioned but only one file per room was wired
# in for most of them; sweeping the directories is what turns the harness into
# a regression net rather than a smoke test.
REGRESSION_SITES = {
    "Absolute": Absolute,
    "BetOnline": BetOnline,
    "BetRivers": BetRivers,
    "Betfair": Betfair,
    "Boss": Boss,
    "Bovada": Bovada,
    "Cake": Cake,
    "CoinPoker": CoinPoker,
    "Enet": Enet,
    "Entraction": Entraction,
    "Everest": Everest,
    "Everleaf": Everleaf,
    "FTP": Fulltilt,
    "GGPoker": GGPoker,
    "KingsClub": KingsClub,
    "Merge": Merge,
    "Microgaming": Microgaming,
    "OnGame": OnGame,
    "PKR": Pkr,
    "PacificPoker": PacificPoker,
    "PartyPoker": PartyPoker,
    "PokerTracker": PokerTracker,
    "SealsWithClubs": SealsWithClubs,
    "Stars": PokerStars,
    "UltimateBet": Absolute,
    "Unibet": Unibet,
    "Winamax": Winamax,
    "Winning": Winning,
    "iPoker": iPoker,
}

CASES = [
    (f"{room}/{path.relative_to(FIXTURES / room).as_posix()}", parser_class, path)
    for room, (parser_class, paths) in ROOMS.items()
    for path in paths
]
CASES += [
    (f"regression/{site}/{path.relative_to(REGRESSION_FILES / site).as_posix()}", parser_class, path)
    for site, parser_class in REGRESSION_SITES.items()
    for path in sorted(
        candidate
        for candidate in (REGRESSION_FILES / site).rglob("*")
        if candidate.is_file() and candidate.suffix.lower() in {".txt", ".xml"}
    )
]

# Tournament hands, for every converter whose regression corpus ships a tour
# directory. PokerTracker's own export format carries Everest, iPoker, Merge
# and Microgaming tournaments as well as cash games (#617); the room-native
# directories were measured before wiring: every file parses without a crash,
# the seven that yield no hand are listed in KNOWN_EMPTY below with their
# reason, and four source summaries that award no pot are in
# POT_EQUATION_EXCEPTIONS.
TOUR_REGRESSION_SITES = {
    "Absolute": Absolute,
    "BetOnline": BetOnline,
    "Boss": Boss,
    "Bovada": Bovada,
    "Cake": Cake,
    "Entraction": Entraction,
    "Everest": Everest,
    "Everleaf": Everleaf,
    "FTP": Fulltilt,
    "GGPoker": GGPoker,
    "Merge": Merge,
    "Microgaming": Microgaming,
    "OnGame": OnGame,
    "PKR": Pkr,
    "PacificPoker": PacificPoker,
    "PartyPoker": PartyPoker,
    "PokerTracker": PokerTracker,
    "SealsWithClubs": SealsWithClubs,
    "Stars": PokerStars,
    "Winamax": Winamax,
    "Winning": Winning,
    "iPoker": iPoker,
}
CASES += [
    (f"regression-tour/{site}/{path.relative_to(TOUR_REGRESSION_FILES / site).as_posix()}", parser_class, path)
    for site, parser_class in TOUR_REGRESSION_SITES.items()
    for path in sorted(
        candidate
        for candidate in (TOUR_REGRESSION_FILES / site).rglob("*")
        if candidate.is_file() and candidate.suffix.lower() in {".txt", ".xml"}
    )
]

# One tournament file stays unwired until #1229 lands: PartyPoker's
# set-ordered player alternation makes its parse depend on the hash seed, so
# its golden digest would differ between runs (measured: seeds 2 and 42
# misparse it, seeds 0, 1 and 3 parse it correctly). Every other file of the
# corpus parses identically across seeds, verified by running this harness
# under several PYTHONHASHSEED values.
SEED_DEPENDENT_UNTIL_1229 = {
    "regression-tour/PartyPoker/Flop/NLHE-USD-STT-10-201104.new.hand.delimiter.txt",
}
CASES = [case for case in CASES if case[0] not in SEED_DEPENDENT_UNTIL_1229]

# Files every converter deliberately refuses, each for the reason its name
# states: cancelled and dead hands, truncated exports, an observed hand with no
# stacks. The whole PartyPoker group shares one cause -- an anonymised player
# acts without appearing in the seat preamble, so the converter raises
# FpdbHandPartialError instead of inventing a seat.
#
# Listing them keeps the refusals visible. A file that starts, or stops,
# yielding hands fails this test by name rather than quietly moving a digest.
KNOWN_EMPTY = {
    "regression/Absolute/Flop/LHE-USD-25-50-200708.timeout.allin.txt",
    # Zero bytes on disk, like the Everest penalty file below.
    "regression/GGPoker/Flop/PLO5-6max-USD-0.1-0.25-202104.straddle.walk.txt",
    "regression/Bovada/Flop/NLHE-USD-5-10-201511.concatenated.partial.txt",
    "regression/Everest/Flop/NLHE-USD-0.50-1.00-201203.penalty.txt",
    "regression/FTP/Draw/3-Draw-Limit-USD-10-20-201101.Dead.hand.txt",
    "regression/FTP/Draw/3-Draw-Limit-USD-20-40-201101.Partial.txt",
    "regression/FTP/Flop/NLHE-6max-USD-25-50.200610.Observed.No.player.stacks.txt",
    "regression/KingsClub/Stud/2-7 Razz-USD-500-1000-202102.multi.pot.failure.txt",
    "regression/Merge/Draw/3-Draw-PL-USD-0.05-0.10-201102.Cancelled.hand.txt",
    "regression/Merge/Flop/NLHE-6max-USD-0.02-0.04.201107.no.community.xml",
    "regression/Merge/Flop/NLHE-6max-USD-0.10-0.25-201208.player.not.in.preamble.txt",
    "regression/Merge/Flop/NLHE-USD-0.02-0.04.201105.Player.not.in.preamble.acts.xml",
    "regression/PKR/Flop/NLHE-USD-3.00-6.00-201108.partial.txt",
    "regression/PacificPoker/Flop/NLHE-USD-50.00-100.00-201406.blank.player.names.txt",
    "regression/PartyPoker/Flop/NLHE-0.02-0.04-USD-201207.players.joining.leaving.txt",
    "regression/PartyPoker/Flop/NLHE-6max-USD-0.10-0.25-201212.unseated.big.blind.txt",
    "regression/PartyPoker/Flop/NLHE-6max-USD-0.10-0.25-201309.player.joins.and.posts.a.bb.txt",
    "regression/PartyPoker/Flop/NLHE-6max-USD-0.10-0.25-201309.player.joins.as.bb.txt",
    # Accepting USD-tagged action lines exposes actions by players omitted from
    # the anonymised seat preamble; these hands cannot be reconstructed safely.
    "regression/PartyPoker/Flop/NLHE-USD-0.01-0.02-201105.Unseated.player.is.only.big.blind.txt",
    "regression/PartyPoker/Flop/PLO-2max-USD-0.50-1.00-201601.unknown.preamble.txt",
    "regression/PartyPoker/Flop/NLHE-6max-USD-0.50-1.00-201301.partial.player.names.txt",
    "regression/PartyPoker/Flop/NLHE-6max-USD-5-10-201408.joins.and.posts.bb.txt",
    "regression/PartyPoker/Flop/NLHE-USD-0.02-0.04-20100811.unseatedPlayerActions.txt",
    "regression/PartyPoker/Flop/PLO8-6max-USD-1.00-2.00-201601.preamble.fatal.txt",
    "regression/Stars/Draw/3-Draw-Limit-USD-1-2-200809.Hand.cancelled.txt",
    "regression/Stars/Flop/LO8-6max-USD-0.05-0.10-20090315.Hand-cancelled.txt",
    # Tournament files, each refused for the reason its content states:
    # two players seated on one seat, an unrecognised heads-up export header,
    # a freeroll and a left-the-table hand the Cake converter refuses, a
    # tournament summary rather than hands, an empty tournament header field,
    # and an action by a player the anonymised preamble never seated.
    "regression-tour/BetOnline/Flop/NLHE-10max-USD-MTT-201603.two.players.one.seat.txt",
    "regression-tour/Bovada/Flop/NLHE-HU-USD-STT - $20-$1 - 201509.partial.hand.txt",
    "regression-tour/Cake/Flop/NLHE-10max-FREE-MTT-201912.txt",
    "regression-tour/Cake/Flop/NLHE-2max-USD-STT-0.75-201212.player.left.the.table.txt",
    "regression-tour/FTP/Flop/NLHE-9max-STT-USD-8.30-201211.step.txt",
    "regression-tour/OnGame/NLHE-9max-200906.missing.tourno.txt",
    "regression-tour/PartyPoker/Flop/NLHE-1-EUR-STT-201211.tourno.missing.txt",
}

# The pot equation -- collected + rake == total pot -- holds everywhere except
# these files, in three groups:
#
#  * cash-out hands, where a player takes an insured payout instead of the pot,
#    so what is collected is deliberately not a share of it;
#  * third-party re-exports (HM1, "converted") whose summary line is already a
#    lossy rendering of the original;
#  * two BetOnline hands the export itself renders ambiguously. BetOnline prints
#    several "Total pot" lines for one hand, and the corpus holds 22 such hands:
#    20 are duplicates or running totals where the last line is the pot, and 2
#    are genuine side pots whose lines must be added. Neither the line values nor
#    the number of winners separates the two cases, so the converter keeps the
#    last line -- right for 20 of 22 -- and these two stay out of balance. Summing
#    instead was tried and doubles the pot of the other twenty.
#
# Anything outside this list must balance, so the corpus is actively checked
# rather than merely digested.
POT_EQUATION_EXCEPTIONS = {
    "pokerstars/holdem/cashed_out.txt",
    "regression/BetOnline/Flop/NLHE-10max-USD-0.01-0.02-201605.winner.no.show.txt",
    "regression/BetOnline/Flop/PLO-10max-USD-0.05-0.10-201209.txt",
    # EV Cashout: like PokerStars, the pot is not credited to the player who
    # cashed out -- the cash-out is, outside the pot.
    "regression/CoinPoker/Flop/PLO-6max-USD-0.01-0.02-202607.ev.cashout.txt",
    "regression/GGPoker/Flop/PLO-6max-USD-0.05-0.10-202611.ev.cashout.cash.drop.txt",
    "regression/GGPoker/Flop/PLO-6max-USD-0.05-0.10-202611.past.midnight.cashout.rit.txt",
    "regression/Stars/Flop/2025-NL-6max-USD-0.05-0.10.cashout.txt",
    "regression/Stars/Flop/6+Holdem-6max-USD-0.25-0.25.multiple.Cash.Out.txt",
    "regression/Stars/Flop/6-Card-PLO-6max-USD-0.05-0.10-202111.cash.out.txt",
    "regression/Stars/Flop/6-Card-PLO-6max-USD-0.10-0.25-202201.multiway.allin.deadcards.txt",
    "regression/Stars/Flop/6-Card-PLO-6max-USD-0.50-1.00-202004.Cash.Out.txt",
    "regression/Stars/Flop/6-Card-PLO-6max-USD-1.00-2.00-202004.Cash.Out.2.txt",
    "regression/Stars/Flop/NLHE-10max-USD-1.00-2.00-200910.HM1.export.raiseTo.txt",
    "regression/Stars/Flop/NLHE-10max-USD-1.00-2.00-200910.HM1.shows.one.txt",
    "regression/Stars/Flop/NLHE-6-max-USD-10-20-201701.converted.split.summary.txt",
    "regression/Stars/Flop/NLHE-6-max-USD-10-20-201701.pot1.converted.walk.txt",
    "regression/Stars/Flop/NLHE-6-max-USD-10-20-201701.pot2.converted.walk.txt",
    "regression/Stars/Flop/NLHE-6max-USD-3.00-6.00-201310.old.converted.walk.txt",
    # Tournament files whose source summary itself does not award the pot:
    # a fold-out win the PacificPoker summary records as "did not show his
    # hand" with no collected line, two third-party "converted" re-exports
    # whose summary lines are already a lossy rendering (the same class as
    # the cash conversions above), and a Winning export whose anonymised
    # summary records Collects: 0 for every player.
    "regression-tour/PacificPoker/Flop/PLO8-USD-STT-10-1-201308.no.pot.awarded.txt",
    "regression-tour/Stars/Flop/NLHE-6max-MTT-USD-125-201505.old.converted.tourney.txt",
    "regression-tour/Stars/Flop/NLHE-6max-MTT-USD-125-201505.old.converted.walk.no.sb.txt",
    "regression-tour/Winning/NLHE-NA-0-0 HH00000000 T1-G0-201601.unknown.player.acts.txt",
}


@pytest.fixture(scope="module")
def parser_config() -> Config:
    return Config()


@pytest.fixture(scope="module")
def golden_manifest() -> dict:
    return json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))


@pytest.mark.parametrize(("key", "parser_class", "hand_file"), CASES, ids=[case[0] for case in CASES])
def test_live_parser_file_matches_golden_snapshot(
    key: str,
    parser_class,
    hand_file: Path,
    parser_config: Config,
    golden_manifest: dict,
) -> None:
    parser = parser_class(config=parser_config, in_path=str(hand_file), autostart=True)
    snapshot = file_snapshot(parser.getProcessedHands())
    expected = golden_manifest[key]

    assert len(snapshot) == expected["hand_count"]
    assert snapshot_digest(snapshot) == expected["sha256"], json.dumps(snapshot, indent=2, sort_keys=True)


def test_live_parser_manifest_covers_every_fixture(golden_manifest: dict) -> None:
    expected_keys = {key for key, _, _ in CASES}
    assert set(golden_manifest) == expected_keys


def test_only_the_listed_fixtures_yield_no_hand(golden_manifest: dict) -> None:
    empty = {key for key, entry in golden_manifest.items() if entry["hand_count"] == 0}

    assert empty == KNOWN_EMPTY


def test_every_listed_refusal_is_still_a_fixture() -> None:
    assert KNOWN_EMPTY <= {key for key, _, _ in CASES}


def test_partypoker_conversion_does_not_open_a_database(parser_config: Config) -> None:
    hand_file = FIXTURES / "partypoker" / "stud" / "7stud.txt"
    parser = PartyPoker(config=parser_config, in_path=str(hand_file), autostart=True)

    assert parser.getProcessedHands()
    assert not hasattr(parser, "db")


def test_every_listed_pot_exception_is_still_a_fixture() -> None:
    assert POT_EQUATION_EXCEPTIONS <= {key for key, _, _ in CASES}


@pytest.mark.parametrize(
    ("key", "parser_class", "hand_file"),
    [case for case in CASES if case[0] not in POT_EQUATION_EXCEPTIONS],
    ids=[case[0] for case in CASES if case[0] not in POT_EQUATION_EXCEPTIONS],
)
def test_collected_plus_rake_matches_the_total_pot(key, parser_class, hand_file, parser_config) -> None:
    parser = parser_class(config=parser_config, in_path=str(hand_file), autostart=True)

    for hand in parser.getProcessedHands():
        collected = sum(Decimal(str(amount)) for amount in hand.collectees.values())
        rake = Decimal(str(hand.rake))
        total = Decimal(str(hand.totalpot))

        assert rake >= 0, f"{key} hand {hand.handid}: negative rake {rake}"
        assert abs((collected + rake) - total) <= Decimal("0.05"), (
            f"{key} hand {hand.handid}: collected {collected} + rake {rake} != pot {total}"
        )
