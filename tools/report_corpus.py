"""A small synthetic study of the eight report screens, built from repository fixtures (#1086).

The report tests need a database that looks like somebody's: two rooms, both games and
two currencies, the hero under more than one alias, several stakes, and tournaments with
and without a summary. They also need to know what the numbers should be, which a report
cannot answer on its own.

This module builds that database and says what is in it. It imports hand histories and
one tournament summary that already live in ``tests/fixtures`` -- nothing here invents a
hand, no personal database is opened, and the configuration it writes is a copy of the
repository's ``HUD_config.xml`` under a working directory. The same corpus feeds the
tests (``tests/qt/test_report_data.py``) and the screenshots of
``tools/render_report_screens.py``, so a picture and an assertion describe one dataset.

What the fixtures hold, hand by hand, and why each one is there:

=========================  ======================  ===========================  ===========================================
fixture                    room / alias            game and stakes              what it adds
=========================  ======================  ===========================  ===========================================
cash_nl_6max               PokerStars/Player1      NLHE $0.50/$1.00             the hero loses a big pot
cashed_out                 PokerStars/Player1_eu   NLHE $0.05/$0.10             a second alias of that room, a second stake
omaha_hilo                 PokerStars/Player1      Omaha Hi/Lo $0.50/$1.00      a second game family, a split pot
multi_pot                  PokerStars/Player1      NLHE $0.50/$1.00             a side pot
nlhe_cash                  Winamax/betsenvrac      NLHE EUR 2/4                 a second room in another currency
plo_escape_splash          Winamax/carol           PLO EUR 0.01/0.02            a third game family, a second alias there
sng_9max (summary)         PokerStars/Player1      NLHE $10+$1                  a finished tournament, with a prize
tournament_ko              PokerStars/Player1      NLHE $10+$1+$2.50            a tournament whose summary was never imported
expresso_2026              Winamax/Hero            NLHE EUR 0.93+0.07           a tournament in the other currency
=========================  ======================  ===========================  ===========================================

The money below was read from those fixtures, not recorded from a run: the comment on
each entry is the arithmetic the file spells out -- the blinds posted, the bets made, the
pots collected -- so an expectation can be checked by reading the hand. Two consequences are
worth knowing before asserting on them: the Hi/Lo hand splits its pot between the two
halves, which the hero takes both of, and ``plo_escape_splash`` sees the hero fold her big
blind, so that hand costs a couple of cents rather than nothing.
"""

from __future__ import annotations

import re
import shutil
import sys
import tempfile
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Any, Final

REPO = Path(__file__).resolve().parent.parent
if str(REPO) not in sys.path:  # a tool run as a script imports fpdb before anything else
    sys.path.insert(0, str(REPO))

FIXTURES: Final = REPO / "tests" / "fixtures" / "hands"
SUMMARIES: Final = REPO / "tests" / "fixtures" / "summaries"

# The hero's aliases, room by room: the reports read every alias of a room as the same
# person (#434), and Player1_eu and carol are imported accounts of that person.
ALIASES: Final[dict[str, tuple[str, ...]]] = {
    "PokerStars": ("Player1", "Player1_eu"),
    "Winamax": ("betsenvrac", "carol"),
}

# The hero as the reports select it: one profile spanning both rooms, because selecting a
# room alias narrows the filters to that room -- which is right for a player and wrong
# for a corpus meant to show two rooms side by side (#434).
PROFILE: Final = "Me"
# Every alias of both rooms, so the corpus exercises the alias resolution the reports do:
# one person, four accounts, two rooms (#434).
PROFILE_LINKS: Final[tuple[tuple[str, str], ...]] = (
    ("PokerStars", "Player1"),
    ("PokerStars", "Player1_eu"),
    ("Winamax", "betsenvrac"),
    ("Winamax", "carol"),
)


@dataclass(frozen=True)
class CashHand:  # pylint: disable=too-many-instance-attributes
    """One imported cash hand and what the reports must show for the hero in it."""

    site: str
    site_hand_no: str
    game: str
    limit: str
    currency: str
    pot: Decimal
    rake: Decimal
    hero_net: Decimal


@dataclass(frozen=True)
class Tourney:
    """One imported tournament, with its prize when the fixture brings a summary."""

    site: str
    tourney_no: str
    currency: str
    buy_in: Decimal | None
    fee: Decimal | None
    prize: Decimal | None
    hands: int


# The hero's net per hand, from each fixture's own arithmetic:
#
# cash_nl_6max   Player1 puts in 3.00 preflop, 4.00 on the flop, 10.00 + 10.00 on the
#                turn and 20.00 on the river -- 47.00 -- and Player2 takes the 95.00 pot.
# cashed_out     Player1_eu is all in for 10.00 and collects 19.00 from a 20.00 pot.
# omaha_hilo     Player1 takes both halves of the 74.00 pot (37.00 twice) after putting
#                in 37.00 of it: 37.00 up.
# multi_pot      everyone is all in: the 175.00 pot splits into Player3's 75.00 main
#                pot and two 50.00 side pots, one of which comes back to Player1, so his
#                100.00 stack leaves 50.00 behind.
# nlhe_cash      betsenvrac posts the 4.00 big blind and collects the 6.00 pot.
# plo_escape     carol pays the 0.02 big blind and folds; alice collects the 0.26 pot.
CASH_HANDS: Final[tuple[CashHand, ...]] = (
    CashHand(
        "PokerStars", "1234567890", "holdem", "0.50/1.00", "USD", Decimal("95.00"), Decimal("0.00"), Decimal("-47.00")
    ),
    CashHand(
        "PokerStars", "1000000000", "holdem", "0.05/0.10", "USD", Decimal("20.00"), Decimal("1.00"), Decimal("9.00")
    ),
    CashHand(
        "PokerStars", "1111111111", "omaha", "0.50/1.00", "USD", Decimal("74.00"), Decimal("0.00"), Decimal("37.00")
    ),
    CashHand(
        "PokerStars",
        "111111111111",
        "holdem",
        "0.50/1.00",
        "USD",
        Decimal("175.00"),
        Decimal("0.00"),
        Decimal("-50.00"),
    ),
    CashHand(
        "Winamax", "14404225-40-1589534802", "holdem", "2/4", "EUR", Decimal("6.00"), Decimal("0.00"), Decimal("2.00")
    ),
    CashHand(
        "Winamax",
        "22754010-6939-1786139990",
        "omaha",
        "0.01/0.02",
        "EUR",
        Decimal("0.26"),
        Decimal("0.01"),
        Decimal("-0.02"),
    ),
)

# sng_9max pays Player1 45.00 for first place out of a 90.00 prize pool; the knockout
# hand's tournament (#12345678) arrived without its summary, so its prize is unknown; the
# Expresso hand brings its own tournament and no summary either.
TOURNEYS: Final[tuple[Tourney, ...]] = (
    Tourney("PokerStars", "123456789", "USD", Decimal("10.00"), Decimal("1.00"), Decimal("45.00"), 0),
    Tourney("PokerStars", "12345678", "USD", Decimal("10.00"), Decimal("1.00"), None, 1),
    Tourney("Winamax", "1096056742", "EUR", Decimal("0.93"), Decimal("0.07"), None, 1),
)

# The hero's cash profit, in the currency each room plays in.
HERO_NET: Final[dict[str, Decimal]] = {"USD": Decimal("-51.20"), "EUR": Decimal("1.98")}

# Which fixture files make up each room's import, and the alias one is imported under when
# the hero has two accounts there: (file, (name in the file, name to import it as)).
CASH_FILES: Final[dict[str, tuple[tuple[str, tuple[str, str] | None], ...]]] = {
    "PokerStars": (
        ("pokerstars/holdem/cash_nl_6max.txt", None),
        ("pokerstars/holdem/cashed_out.txt", ("Player1", "Player1_eu")),
        ("pokerstars/holdem/omaha_hilo.txt", None),
        ("pokerstars/holdem/multi_pot.txt", None),
    ),
    "Winamax": (
        ("winamax/nlhe_cash.txt", None),
        ("winamax/plo_escape_splash.txt", None),
    ),
}

TOURNEY_FILES: Final[dict[str, tuple[str, ...]]] = {
    "PokerStars": ("pokerstars/holdem/tournament_ko.txt",),
    "Winamax": ("winamax/expresso_2026.txt",),
}

TOURNEY_SUMMARIES: Final[tuple[str, ...]] = ("pokerstars/text/sng_9max.txt",)


@dataclass
class Corpus:
    """A populated database, the configuration that names the hero in it, and its money."""

    db: Any
    config: Any
    work: Path
    cash_hands: tuple[CashHand, ...] = CASH_HANDS
    tourneys: tuple[Tourney, ...] = TOURNEYS
    cash_by_id: dict[int, CashHand] = field(default_factory=dict)
    #: The importer that built the database, kept alive because it owns the connection.
    importer: Any | None = None

    @property
    def hero_net(self) -> dict[str, Decimal]:
        """The hero's cash profit, room by room currency."""
        return dict(HERO_NET)

    @property
    def cash_hands_count(self) -> int:
        """How many cash hands the hero played: one row per hand in the Hand Viewer."""
        return len(self.cash_hands)

    @property
    def pots_by_hand(self) -> dict[str, Decimal]:
        """The pot of each imported hand, keyed by the site's hand number."""
        return {hand.site_hand_no: hand.pot for hand in self.cash_hands}

    @property
    def tourney_prizes(self) -> dict[str, Decimal | None]:
        """The prize of each imported tournament, keyed by the site's tournament number."""
        return {tourney.tourney_no: tourney.prize for tourney in self.tourneys}


def _configured(work: Path) -> Any:
    """A copy of the repository's configuration, pointed at a throwaway database."""
    from fpdb_3_legacy.Configuration import Config

    config_file = work / "HUD_config.xml"
    shutil.copy(REPO / "HUD_config.xml", config_file)  # a copy: the real file is never opened
    config = Config(file=str(config_file))
    database = work / "corpus.sqlite3"
    parameters = config.get_db_parameters()
    parameters.update(
        {
            "db-server": "sqlite",
            "db-backend": 4,
            "db-name": str(database),
            "db-databaseName": str(database),
            "db-host": "localhost",
            "db-path": "",
        }
    )
    config.get_db_parameters = lambda: parameters
    for room, aliases in ALIASES.items():
        # The site has to be on for the reports to offer it, and named after its primary
        # alias: a room the user's configuration leaves off would keep its hands out of
        # every report.
        site = config.supported_sites[room]
        site.enabled = True
        site.screen_name = aliases[0]
        site.hero_aliases = list(aliases)
    config.save_hero_profile(PROFILE, list(PROFILE_LINKS))
    # The sidebar remembers its collapsed state in the configuration. A corpus shared by
    # several screens must not: one report collapsed in a test would come back collapsed in
    # the next one, and the geometry of that test would describe the leftover state.
    config.get_table_layout = lambda _name: None
    config.set_table_layout = lambda _name, _value: None
    return config


def _renamed(text: str, old: str, new: str) -> str:
    """The hand history with one seat's name replaced, to import it under another alias."""
    if old == new:
        return text
    return re.sub(rf"\b{re.escape(old)}\b", new, text)


def _import(
    importer: Any,
    work: Path,
    root: Path,
    room: str,
    name: str,
    files: tuple[tuple[str, tuple[str, str] | None], ...],
) -> None:
    """Import one room's files in a single run, as the Importer's file queue does."""
    texts = []
    for relative, rename in files:
        text = (root / relative).read_text(encoding="utf-8")
        if rename is not None:
            text = _renamed(text, *rename)
        texts.append(text.strip())
    path = work / f"{name}-{room}.txt"
    path.write_text("\n\n\n".join(texts) + "\n", encoding="utf-8")
    importer.addImportFile(str(path), room)  # type: ignore[attr-defined]
    importer.runImport()  # type: ignore[attr-defined]


def select_hero(filters: object) -> None:
    """Point a report's filters at the corpus hero, the profile spanning both rooms."""
    combo = filters.heroList  # type: ignore[attr-defined]
    for index in range(combo.count()):
        data = combo.itemData(index)
        if isinstance(data, tuple) and data and data[0] == "profile" and data[1] == PROFILE:
            combo.setCurrentIndex(index)
            return
    raise LookupError(f"these filters offer no hero profile named {PROFILE!r}")


def build_corpus(work: Path | None = None) -> Corpus:
    """Build the corpus under ``work`` (a temporary directory when not given).

    The importer is kept on the corpus it returns: it owns the database connection, and
    letting it be collected would close the file the reports are reading.
    """
    from fpdb_3_legacy.Database import Database
    from fpdb_3_legacy.Importer import Importer

    target = Path(work) if work is not None else Path(tempfile.mkdtemp(prefix="fpdb-report-corpus-"))
    target.mkdir(parents=True, exist_ok=True)
    config = _configured(target)
    db = Database(config)
    db.recreate_tables()
    importer = Importer(caller=None, settings={"testData": False, "threads": 1}, config=config, sql=None)
    importer.database = db
    for room, cash_files in CASH_FILES.items():
        _import(importer, target, FIXTURES, room, "cash", cash_files)
    for room, tourney_files in TOURNEY_FILES.items():
        _import(importer, target, FIXTURES, room, "tourney", _unrenamed(tourney_files))
    _import(importer, target, SUMMARIES, "PokerStars", "summary", _unrenamed(TOURNEY_SUMMARIES))
    corpus = Corpus(db=db, config=config, work=target, importer=importer)
    corpus.cash_by_id = _cash_by_id(db)
    return corpus


def _unrenamed(relative_files: tuple[str, ...]) -> tuple[tuple[str, tuple[str, str] | None], ...]:
    """Fixture files imported as they are, in the shape the importer takes."""
    return tuple((relative, None) for relative in relative_files)


def _cash_by_id(db: Any) -> dict[int, CashHand]:
    """The corpus' cash hands, keyed by the id the database gave them.

    The ids follow the import order -- one room's file at a time, single-threaded -- which
    is the order of :data:`CASH_HANDS`. A mis-ordered fixture shows up immediately, since
    every report then prints a pot that belongs to another hand.
    """
    rows = db.get_cursor().execute("SELECT id FROM Hands WHERE tourneyId IS NULL ORDER BY id").fetchall()
    ids = [int(row[0]) for row in rows]
    if len(ids) != len(CASH_HANDS):
        raise RuntimeError(f"the corpus imported {len(ids)} cash hands, not the {len(CASH_HANDS)} it documents")
    return dict(zip(ids, CASH_HANDS, strict=True))
