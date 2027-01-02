"""GGPoker hand history parser for FPDB.
This module provides parsing functionality for GGPoker hand history files.
Handles Hold'em, Omaha, Short Deck and other game types from GGPoker.
"""

#
#    Copyright 2008-2011, Carl Gherardi
#
#    This program is free software; you can redistribute it and/or modify
#    it under the terms of the GNU General Public License as published by
#    the Free Software Foundation; either version 2 of the License, or
#    (at your option) any later version.
#
#    This program is distributed in the hope that it will be useful,
#    but WITHOUT ANY WARRANTY; without even the implied warranty of
#    MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the
#    GNU General Public License for more details.
#
#    You should have received a copy of the GNU General Public License
#    along with this program; if not, write to the Free Software
#    Foundation, Inc., 59 Temple Place, Suite 330, Boston, MA 02111-1307 USA
########################################################################

from __future__ import annotations

import datetime
import re
from dataclasses import replace
from decimal import Decimal
from pathlib import Path
from typing import Any, ClassVar, TypeAlias

import pytz

from fpdb_3_legacy.autonotes_aof import is_aof_category
from fpdb_3_legacy.hand_provenance import SourceKind, resolve_provenance
from fpdb_3_legacy.HandHistoryConverter import FpdbHandPartial, FpdbParseError, HandHistoryConverter
from fpdb_3_legacy.loggingFpdb import get_logger

Hand: TypeAlias = Any

# GGpoker HH Format
log = get_logger("ggpoker_parser")

# GGPoker names a hand-history file after the session start in UTC
# ("GG20261106-1747 - RushAndCash3490473 - ..."), but stamps the hands inside
# with the player's local wall-clock time, with no zone: that session's first
# hand reads 18:47 in Paris. The parser used to read the stamps as US Eastern
# time, which put every hand five or six hours late -- and on the next day for
# anything played in the evening.
RE_FILE_SESSION_START = re.compile(r"^GG(?P<STAMP>\d{8}-\d{4})\b")
RE_HAND_NUMBER = re.compile(r"^Poker[ \t]+Hand[ \t]+#[A-Z]{0,2}(?P<HID>\d+):", re.MULTILINE)
RE_HAND_TIME = re.compile(
    r"^Poker[ \t]+Hand[ \t]+#[A-Z]{0,2}(?P<HID>\d+):.* - (?P<TIME>\d{4}/\d{2}/\d{2} \d{1,2}:\d{2}:\d{2})\s*$",
    re.MULTILINE,
)
HAND_TIME_FORMAT = "%Y/%m/%d %H:%M:%S"
# The first hand follows the session start by seconds, a few minutes at most.
SESSION_START_LAG = datetime.timedelta(minutes=30)
# Zone offsets are whole quarter hours, from UTC-12 to UTC+14.
OFFSET_STEP = datetime.timedelta(minutes=15)
MIN_OFFSET = datetime.timedelta(hours=-12)
MAX_OFFSET = datetime.timedelta(hours=14)


def local_utc_offset(wall_clock: datetime.datetime) -> datetime.timedelta:
    """Offset of this computer's time zone at a naive local wall-clock time."""
    return wall_clock.astimezone().utcoffset() or datetime.timedelta(0)


def hand_time_offset(file_name: str, first_hand: datetime.datetime | None) -> datetime.timedelta | None:
    """UTC offset of the hand times in a GGPoker file, or None for this computer's zone.

    The file name holds the session start in UTC and the first hand its local
    time, so the gap between them is the zone offset plus the few seconds
    before the first deal. When this computer's zone explains that gap, it is
    used (None) so a session that spans a daylight-saving change follows it;
    otherwise -- a file written on another computer, or a test run in UTC --
    the gap rounded down to a quarter hour is the offset. Without a GG file
    name there is nothing to compare: the client writes local time, so the
    local zone is the best guess.
    """
    m = RE_FILE_SESSION_START.match(Path(file_name).name)
    if not m or first_hand is None:
        return None
    try:
        session_start = datetime.datetime.strptime(m.group("STAMP"), "%Y%m%d-%H%M")  # noqa: DTZ007 - UTC
    except ValueError:
        return None
    gap = first_hand - session_start
    if datetime.timedelta(0) <= gap - local_utc_offset(first_hand) < SESSION_START_LAG:
        return None
    offset = (gap // OFFSET_STEP) * OFFSET_STEP
    if MIN_OFFSET <= offset <= MAX_OFFSET:
        return offset
    log.warning("GGPoker file %s: first hand %s is too far from the session start", file_name, first_hand)
    return None


def hand_time_to_utc(
    wall_clock: datetime.datetime,
    offset: datetime.timedelta | None,
    not_before: datetime.datetime | None = None,
) -> datetime.datetime:
    """Convert a naive GGPoker hand time to UTC, from a fixed offset or the local zone.

    When the clocks go back, the local zone reads one hour twice. The first
    reading is taken unless it falls before ``not_before`` -- the hand dealt
    just before this one -- which makes it the second.
    """
    if offset is not None:
        return (wall_clock - offset).replace(tzinfo=pytz.utc)
    first = wall_clock.replace(fold=0).astimezone().astimezone(pytz.utc)
    if not_before is not None and first < not_before:
        second = wall_clock.replace(fold=1).astimezone().astimezone(pytz.utc)
        if second >= not_before:
            return second
    return first


def session_hand_times(file_name: str, stamps: list[tuple[int, datetime.datetime]]) -> dict[int, datetime.datetime]:
    """The UTC start of every hand in a GGPoker file, by hand number.

    Hand numbers follow the order the hands are dealt in, wall-clock times do
    not: when the clocks go back, a hand at 02:00 CET follows one at 02:50
    CEST. So the session's first hand is its lowest number, and each repeated
    hour is placed after the hand before it.
    """
    if not stamps:
        return {}
    ordered = sorted(stamps, key=lambda stamp: stamp[0])
    offset = hand_time_offset(file_name, ordered[0][1])
    times: dict[int, datetime.datetime] = {}
    previous = None
    for number, wall_clock in ordered:
        previous = times[number] = hand_time_to_utc(wall_clock, offset, previous)
    return times


class GGPoker(HandHistoryConverter):
    """GGPoker hand history converter.

    Parses GGPoker hand history files and converts them to FPDB format.
    Supports Hold'em, Omaha, Short Deck and other game variations.
    """

    sitename = "GGPoker"
    # Constants
    MIN_HOLDEM_CARDS = 2  # Minimum cards for Hold'em display
    filetype = "text"
    codepage = ("utf8", "cp1252")
    site_id = 27  # Needs to match id entry in Sites database
    sym: ClassVar[dict[str, str]] = {
        "USD": r"\$",
        "T$": "",
        "play": "",
    }  # ADD Euro, Sterling, etc HERE
    substitutions: ClassVar[dict[str, str]] = {
        "LEGAL_ISO": "USD|CNY",  # legal ISO currency codes
        "LS": r"\$|\¥|",  # legal currency symbols - Euro(cp1252, utf-8)
        "PLYR": r"\s?(?P<PNAME>.+?)",
        "CUR": r"(\$|\¥|)",
        "BRKTS": (
            r"(\(button\) |\(small blind\) |\(big blind\) |\(button blind\) |"
            r"\(button\) \(small blind\) |\(small blind/button\) |\(button\) \(big blind\) )?"
        ),
    }

    # translations from captured groups to fpdb info strings
    Lim_Blinds: ClassVar[dict[str, tuple[str, str]]] = {
        "0.04": ("0.01", "0.02"),
        "0.08": ("0.02", "0.04"),
        "0.10": ("0.02", "0.05"),
        "0.20": ("0.05", "0.10"),
        "0.40": ("0.10", "0.20"),
        "0.50": ("0.10", "0.25"),
        "1.00": ("0.25", "0.50"),
        "1": ("0.25", "0.50"),
        "2.00": ("0.50", "1.00"),
        "2": ("0.50", "1.00"),
        "4.00": ("1.00", "2.00"),
        "4": ("1.00", "2.00"),
        "6.00": ("1.00", "3.00"),
        "6": ("1.00", "3.00"),
        "8.00": ("2.00", "4.00"),
        "8": ("2.00", "4.00"),
        "10.00": ("2.00", "5.00"),
        "10": ("2.00", "5.00"),
        "16.00": ("4.00", "8.00"),
        "16": ("4.00", "8.00"),
        "20.00": ("5.00", "10.00"),
        "20": ("5.00", "10.00"),
        "30.00": ("10.00", "15.00"),
        "30": ("10.00", "15.00"),
        "40.00": ("10.00", "20.00"),
        "40": ("10.00", "20.00"),
        "50.00": ("10.00", "25.00"),
        "50": ("10.00", "25.00"),
        "60.00": ("15.00", "30.00"),
        "60": ("15.00", "30.00"),
        "80.00": ("20.00", "40.00"),
        "80": ("20.00", "40.00"),
        "100.00": ("25.00", "50.00"),
        "100": ("25.00", "50.00"),
        "150.00": ("50.00", "75.00"),
        "150": ("50.00", "75.00"),
        "200.00": ("50.00", "100.00"),
        "200": ("50.00", "100.00"),
        "400.00": ("100.00", "200.00"),
        "400": ("100.00", "200.00"),
        "500.00": ("100.00", "250.00"),
        "500": ("100.00", "250.00"),
        "600.00": ("150.00", "300.00"),
        "600": ("150.00", "300.00"),
        "800.00": ("200.00", "400.00"),
        "800": ("200.00", "400.00"),
        "1000.00": ("250.00", "500.00"),
        "1000": ("250.00", "500.00"),
        "2000.00": ("500.00", "1000.00"),
        "2000": ("500.00", "1000.00"),
        "4000.00": ("1000.00", "2000.00"),
        "4000": ("1000.00", "2000.00"),
        "10000.00": ("2500.00", "5000.00"),
        "10000": ("2500.00", "5000.00"),
        "20000.00": ("5000.00", "10000.00"),
        "20000": ("5000.00", "10000.00"),
        "40000.00": ("10000.00", "20000.00"),
        "40000": ("10000.00", "20000.00"),
    }

    limits: ClassVar[dict[str, str]] = {
        "No Limit": "nl",
        "Pot Limit": "pl",
        "Fixed Limit": "fl",
        "Limit": "fl",
        "(NL postflop)": "pn",
    }
    games: ClassVar[dict[str, tuple[str, str]]] = {  # base, category
        "Hold'em": ("hold", "holdem"),
        "ShortDeck": ("hold", "6_holdem"),
        "Omaha": ("hold", "omahahi"),
        "Omaha Hi/Lo": ("hold", "omahahilo"),
        "PLO": ("hold", "omahahi"),
        "PLO-5": ("hold", "5_omahahi"),
        "PLO-6": ("hold", "6_omahahi"),
        "Omaha5": ("hold", "5_omahahi"),  # "PLO-5 Bounty $3.20 Omaha5 Pot Limit"
        "Omaha6": ("hold", "6_omahahi"),
        "OM": ("hold", "omahahi"),  # Pot Limit Omaha
    }

    currencies: ClassVar[dict[str, str]] = {"$": "USD", "": "T$", "¥": "CNY"}
    compiledPlayers: set[str] = set()
    # (in_path, {hand number: UTC start}) of the file being read; see _session_time.
    _session_times: tuple[str, dict[int, datetime.datetime]] | None = None

    # Poker Hand #TM316262814: Tournament #9364957, WSOP #77: $5,000 No Limit Hold'em Main Event [Flight W],
    # $25M GTD Hold'em No Limit - Level10 (1,000/2,000) - 2020/08/30 15:49:08
    # Poker Hand #TM247771977: Tournament #5259595, Daily Special $250 Hold'em No Limit - Level2 (60/120) -
    # 2020/06/02 19:17:33
    # Static regexes
    re_game_info = re.compile(
        """
          Poker\\sHand\\s\\#[A-Z]{{0,2}}(?P<HID>[0-9]+):\\s+
          (\\{{.*\\}}\\s+)?((?P<TOUR>((Zoom|Rush)\\s)?(Tournament))\\s\\#                # open paren of tournament info
          (?P<TOURNO>\\d+),\\s
          # here's how I plan to use LS
          (?P<TOURNAME>.+?)\\s
          )?
          # close paren of tournament info
          (?P<GAME>Holdem|Hold\'em|ShortDeck|Omaha5|Omaha6|Omaha|PLO|Omaha\\sHi/Lo|PLO\\-(5|6)|OM)\\s
          (?P<LIMIT>No\\sLimit|Fixed\\sLimit|Limit|Pot\\sLimit|\\(NL\\spostflop\\))?,?\\s*
          (-\\s)?
          (?P<SHOOTOUT>Match.*,\\s)?
          (Level\\s*(?P<LEVEL>[IVXLC\\d]+)\\s?)?
          \\(?                            # open paren of the stakes
          (?P<CURRENCY>{LS}|)?
          (ante\\s\\d+,\\s)?
          ((?P<SB>[,.0-9]+)/({LS})?(?P<BB>[,.0-9]+)|(?P<BUB>[,.0-9]+))
          (\\((?P<ANTE>[,.0-9]+)\\))?   # ante in newer headers: Level5(100/200(20))
          (?P<CAP>\\s-\\s[{LS}]?(?P<CAPAMT>[,.0-9]+)\\sCap\\s-\\s)?        # Optional Cap part
          \\s?(?P<ISO>{LEGAL_ISO})?
          \\)                        # close paren of the stakes
          (?P<BLAH2>\\s\\[AAMS\\sID:\\s[A-Z0-9]+\\])?         # AAMS ID: in .it HH's
          \\s-\\s
          (?P<DATETIME>.*$)
        """.format(**substitutions),
        re.MULTILINE | re.VERBOSE | re.IGNORECASE,
    )

    re_player_info = re.compile(
        r"""
          ^\s?Seat\s(?P<SEAT>[0-9]+):\s
          (?P<PNAME>.*)\s
          \(({LS})?(?P<CASH>[,.0-9]+)\sin\schips
          (,\s({LS})?(?P<BOUNTY>[,.0-9]+)\sbounty)?
          \)
          (?P<SITOUT>\sis\ssitting\sout)?""".format(**substitutions),
        re.MULTILINE | re.VERBOSE | re.IGNORECASE,
    )

    re_hand_info = re.compile(
        """
          ^\\s?Table\\s(ID\\s)?\'(?P<TABLE>.+?)\'(\\(\\d+\\))?\\s
          ((?P<MAX>\\d+)-max\\s)?
          (?P<PLAY>\\(Play\\sMoney\\)\\s)?
          (\\(Real\\sMoney\\)\\s)?
          (Seat\\s\\#(?P<BUTTON>\\d+)\\sis\\sthe\\sbutton)?""",
        re.MULTILINE | re.VERBOSE,
    )

    # At the start of a line: "CoinPoker Hand #...", "SwCPoker Hand #..." and
    # "BetRivers Poker Hand #..." are other rooms, and IdentifySite asks GGPoker
    # first (#732, #731). A BOM may precede the first hand.
    re_identify = re.compile(r"^\ufeff?Poker\sHand\s\#[A-Z]{0,2}?\d+:", re.MULTILINE)
    re_split_hands = re.compile("(?:\\s?\n){2,}")
    re_tail_split_hands = re.compile("(\n\n\n+)")
    re_button = re.compile(r"Seat\s*#?\s*(?P<BUTTON>\d+)\s*is\s*the\s*button", re.MULTILINE | re.IGNORECASE)
    re_board = re.compile(r"\[(?P<CARDS>.+)\]")
    re_board2 = re.compile(r"\[(?P<C1>\S\S)\] \[(\S\S)?(?P<C2>\S\S) (?P<C3>\S\S)\]")
    re_board3 = re.compile(
        r"Board\s\[(?P<FLOP>\S\S \S\S \S\S) (?P<TURN>\S\S) (?P<RIVER>\S\S)\]",
    )
    re_date_time1 = re.compile(
        r"""(?P<Y>[0-9]{4})\/(?P<M>[0-9]{2})\/(?P<D>[0-9]{2})[\- ]+(?P<H>[0-9]+):(?P<MIN>[0-9]+):(?P<S>[0-9]+)""",
        re.MULTILINE,
    )
    re_date_time2 = re.compile(
        r"""(?P<Y>[0-9]{4})\/(?P<M>[0-9]{2})\/(?P<D>[0-9]{2})[\- ]+(?P<H>[0-9]+):(?P<MIN>[0-9]+)""",
        re.MULTILINE,
    )

    # These used to be compiled per player, but regression tests say
    # we don't have to, and it makes life faster.
    re_post_sb = re.compile(
        r"^{PLYR}: posts small blind {CUR}(?P<SB>[,.0-9]+)".format(**substitutions),
        re.MULTILINE,
    )
    re_post_bb = re.compile(
        r"^{PLYR}: posts big blind {CUR}(?P<BB>[,.0-9]+)".format(**substitutions),
        re.MULTILINE,
    )
    re_post_bub = re.compile(
        r"^{PLYR}: posts button blind {CUR}(?P<BUB>[,.0-9]+)".format(**substitutions),
        re.MULTILINE,
    )
    re_antes = re.compile(
        r"^{PLYR}: posts the ante {CUR}(?P<ANTE>[,.0-9]+)".format(**substitutions),
        re.MULTILINE,
    )
    re_bring_in = re.compile(
        r"^{PLYR}: brings[- ]in( low|) for {CUR}(?P<BRINGIN>[,.0-9]+)".format(**substitutions),
        re.MULTILINE,
    )
    re_post_missed = re.compile(
        r"^{PLYR}: posts missed blind {CUR}(?P<SBBB>[,.0-9]+)".format(**substitutions),
        re.MULTILINE,
    )
    re_post_straddle = re.compile(
        r"^{PLYR}: (?:posts )?straddle {CUR}(?P<STRADDLE>[,.0-9]+)".format(**substitutions),
        re.MULTILINE,
    )
    re_action = re.compile(
        r"""
                        ^{PLYR}:(?P<ATYPE>\sbets|\schecks|\sraises|\scalls|\sfolds|\sdiscards|\sstands\spat|\sChooses\sto\sEV\sCashout|\sReceives\sCashout)
                        (\s{CUR}(?P<BET>[,.\d]+))?(\sto\s{CUR}(?P<BETTO>[,.\d]+))?  # the number discarded goes in <BET>
                        \s*(and\sis\sall.in)?
                        (and\shas\sreached\sthe\s[{CUR}\d\.,]+\scap)?
                        (\son|\scards?)?
                        (\s\(disconnect\))?
                        (\s\[(?P<CARDS>.+?)\])?\s*$""".format(**substitutions),
        re.MULTILINE | re.VERBOSE | re.IGNORECASE,
    )
    re_showdown_action = re.compile(
        r"^{}: shows \[(?P<CARDS>.*)\]".format(substitutions["PLYR"]),
        re.MULTILINE,
    )
    re_sits_out = re.compile("^{} sits out".format(substitutions["PLYR"]), re.MULTILINE)
    re_collect_pot = re.compile(
        r"Seat (?P<SEAT>[0-9]+): {PLYR} {BRKTS}(collected|showed \[.*\] and (won|collected)) "
        r"\(?{CUR}(?P<POT>[,.\d]+)\)?(, mucked| with.*|)".format(**substitutions),
        re.MULTILINE,
    )
    # Vinsand88 cashed out the hand for $2.19 | Cash Out Fee $0.02
    re_collect_pot2 = re.compile(
        r"^{PLYR} collected {CUR}(?P<POT>[,.\d]+)".format(**substitutions),
        re.MULTILINE,
    )
    re_collect_pot3 = re.compile(
        r"^{PLYR}: Receives Cashout \({CUR}(?P<POT>[,.\d]+)\)".format(**substitutions),
        re.MULTILINE,
    )
    re_collect_pot4 = re.compile(
        r"^{PLYR}: Pays Cashout Risk \({CUR}(?P<POT>[,.\d]+)\)".format(**substitutions),
        re.MULTILINE,
    )
    re_cashed_out = re.compile(r"(Chooses\sto\sEV\sCashout|Receives\sCashout)")
    re_winning_rank_one = re.compile(
        r"^{PLYR} wins the tournament and receives {CUR}(?P<AMT>[,\.0-9]+) - congratulations!$".format(**substitutions),
        re.MULTILINE,
    )
    re_winning_rank_other = re.compile(
        r"^{PLYR} finished the tournament in (?P<RANK>[0-9]+)(st|nd|rd|th) place "
        r"and received {CUR}(?P<AMT>[,.0-9]+)\.$".format(**substitutions),
        re.MULTILINE,
    )
    re_rank_other = re.compile(
        "^{PLYR} finished the tournament in (?P<RANK>[0-9]+)(st|nd|rd|th) place$".format(**substitutions),
        re.MULTILINE,
    )
    re_cancelled = re.compile(r"Hand\scancelled", re.MULTILINE)
    re_uncalled = re.compile(
        r"Uncalled bet \({CUR}(?P<BET>[,.\d]+)\) returned to {PLYR}$".format(**substitutions),
        re.MULTILINE,
    )
    # APTEM-89 wins the $0.27 bounty for eliminating Hero
    # ChazDazzle wins the 22000 bounty for eliminating berkovich609
    # JKuzja, vecenta split the $50 bounty for eliminating ODYSSES
    re_bounty = re.compile(
        r"^{PLYR} (?P<SPLIT>split|wins) the {CUR}(?P<AMT>[,\.0-9]+) bounty "
        r"for eliminating (?P<ELIMINATED>.+?)$".format(**substitutions),
        re.MULTILINE,
    )
    # Amsterdam71 wins $19.90 for eliminating MuKoJla and their own bounty increases by $19.89 to $155.32
    # Amsterdam71 wins $4.60 for splitting the elimination of Frimble11
    # and their own bounty increases by $4.59 to $41.32
    # Amsterdam71 wins the tournament and receives $230.36 - congratulations!
    re_progressive = re.compile(
        r"""
                        ^{PLYR}\swins\s{CUR}(?P<AMT>[,\.0-9]+)\s
                        for\s(splitting\sthe\selimination\sof|eliminating)\s(?P<ELIMINATED>.+?)\s
                        and\stheir\sown\sbounty\sincreases\sby\s{CUR}(?P<INCREASE>[\.0-9]+)\sto\s{CUR}(?P<ENDAMT>[\.0-9]+)$""".format(
            **substitutions
        ),
        re.MULTILINE | re.VERBOSE,
    )
    # GGPoker skims more than the rake off a pot; the summary reads
    #   Total pot $9.87 | Rake $0.29 | Jackpot $0.02 | Bingo $0 | Fortune $0 | Tax $0
    # Every one of those is money that leaves the pot, so all of them have to be
    # accounted for or the hand stops balancing.
    re_rake = re.compile(
        r"""Total\s+pot\s+{CUR}(?P<POT>[,\.0-9]+)(\s+\|\s+Rake\s+{CUR}(?P<RAKE>[,\.0-9]+))?"""
        r"""(\s+\|\s+Jackpot\s+{CUR}(?P<JACKPOT>[,\.0-9]+))?"""
        r"""(\s+\|\s+Bingo\s+{CUR}(?P<BINGO>[,\.0-9]+))?"""
        r"""(\s+\|\s+Fortune\s+{CUR}(?P<FORTUNE>[,\.0-9]+))?"""
        r"""(\s+\|\s+Tax\s+{CUR}(?P<TAX>[,\.0-9]+))?""".format(**substitutions),
        re.MULTILINE | re.VERBOSE,
    )

    re_stp = re.compile(
        r"""
                        Cash\sDrop\sto\sPot\s:\stotal\s{CUR}(?P<AMOUNT>[,\.0-9]+)""".format(**substitutions),
        re.MULTILINE | re.VERBOSE,
    )

    def compilePlayerRegexs(self, hand: Hand) -> None:
        """Compile player-specific regex patterns for the hand."""
        players = {player[1] for player in hand.players}
        if not players <= self.compiledPlayers:  # x <= y means 'x is subset of y'
            self.compiledPlayers = players
            ordered = sorted(players, key=lambda name: (-len(name), name))
            player_re = "(?P<PNAME>" + "|".join(map(re.escape, ordered)) + ")"
            subst = {
                "PLYR": player_re,
                "BRKTS": (
                    r"(\(button\) |\(small blind\) |\(big blind\) |"
                    r"\(button\) \(small blind\) |\(button\) \(big blind\) )?"
                ),
                "CUR": "(\\$|\xe2\x82\xac|\u20ac||\\£|)",
            }
            self.re_HeroCards = re.compile(
                r"^Dealt to {PLYR}(?: \[(?P<OLDCARDS>.+?)\])?( \[(?P<NEWCARDS>.+?)\])".format(**subst),
                re.MULTILINE,
            )
            # Regex to detect all players dealt cards (even if cards are hidden)
            self.re_dealt_cards = re.compile(
                r"^Dealt to {PLYR}".format(**subst),
                re.MULTILINE,
            )
            self.re_ShownCards = re.compile(
                r"^Seat (?P<SEAT>[0-9]+): {PLYR} {BRKTS}(?P<SHOWED>showed|mucked) \[(?P<CARDS>.*)\]"
                r"( and (lost|(won|collected) \({CUR}(?P<POT>[,\.\d]+)\)) with (?P<STRING>.+?)"
                r"(,\sand\s(won\s\({CUR}[\.\d]+\)|lost)\swith\s(?P<STRING2>.*))?)?$".format(**subst),
                re.MULTILINE,
            )

    def readSupportedGames(self) -> list[list[str]]:
        """Return list of supported game types."""
        return [
            ["ring", "hold", "nl"],
            ["ring", "hold", "pl"],
            ["ring", "hold", "fl"],
            ["ring", "hold", "pn"],
            ["ring", "stud", "fl"],
            ["ring", "draw", "fl"],
            ["ring", "draw", "pl"],
            ["ring", "draw", "nl"],
            ["tour", "hold", "nl"],
            ["tour", "hold", "pl"],
            ["tour", "hold", "fl"],
            ["tour", "hold", "pn"],
            ["tour", "stud", "fl"],
            ["tour", "draw", "fl"],
            ["tour", "draw", "pl"],
            ["tour", "draw", "nl"],
        ]

    def _parse_basic_game_info(self, mg: dict) -> dict[str, str]:
        """Parse basic game information from match groups."""
        info = {}

        # Limit type
        limit = mg.get("LIMIT")
        info["limitType"] = self.limits.get(limit, "pl") if isinstance(limit, str) else "pl"

        # Game base and category
        if "GAME" in mg:
            info["base"], info["category"] = self.games[mg["GAME"]]

        # Blinds
        if mg.get("SB"):
            info["sb"] = self.clearMoneyString(mg["SB"])
        if mg.get("BB"):
            info["bb"] = self.clearMoneyString(mg["BB"])
        if mg.get("BUB"):
            info["sb"] = "0"
            info["bb"] = self.clearMoneyString(mg["BUB"])

        return info

    def _parse_game_type_and_currency(self, mg: dict) -> dict[str, Any]:
        """Parse game type and currency information."""
        info: dict[str, Any] = {}

        # Currency
        if "CURRENCY" in mg:
            info["currency"] = self.currencies[mg["CURRENCY"]]

        # Buyin type
        info["buyinType"] = "cap" if mg.get("CAP") else "regular"

        # Split games
        info["split"] = mg.get("SPLIT") == "Split"

        # Game type (ring vs tournament)
        if mg.get("TOURNO") is None:
            info["type"] = "ring"
        else:
            info["type"] = "tour"
            if "ZOOM" in mg.get("TOUR", ""):
                info["fast"] = True

        return info

    def _adjust_fixed_limit_blinds(self, info: dict, mg: dict, hand_text: str) -> None:
        """Adjust blinds for fixed limit games."""
        if info["limitType"] != "fl" or not info.get("bb"):
            return

        if info["type"] == "ring":
            try:
                bb_key = self.clearMoneyString(mg["BB"])
                info["sb"] = self.Lim_Blinds[bb_key][0]
                info["bb"] = self.Lim_Blinds[bb_key][1]
            except KeyError as e:
                tmp = hand_text[0:200]
                log.exception("Lim_Blinds has no lookup for '%s' - '%s'", mg["BB"], tmp)
                raise FpdbParseError from e
        else:
            sb_decimal = Decimal(self.clearMoneyString(mg["SB"]))
            info["sb"] = str((sb_decimal / 2).quantize(Decimal("0.01")))
            info["bb"] = str(sb_decimal.quantize(Decimal("0.01")))

    @staticmethod
    def _normalize_header(text):
        """Normalize alternate GG stake formats on the header line only."""
        head, separator, tail = text.partition("\n")
        if head.startswith("Poker Hand #"):
            head = re.sub(
                r"\((?P<sb>[,.\d]+)\s*(?P<c>[$¥])/\s*(?P<bb>[,.\d]+)\s*(?P=c)\)",
                r"(\g<c>\g<sb>/\g<c>\g<bb>)",
                head,
            )
        if head.startswith("Poker Hand #") and "Tournament #" in head:
            head = re.sub(
                r"\((?P<sb>[,.\d]+)/(?P<bb>[,.\d]+) ante (?P<a>[,.\d]+) play\)"
                r"\s+(?:-\s+)?(?P<date>\d{4}/\d{2}/\d{2}\s)",
                r"(\g<sb>/\g<bb>(\g<a>)) - \g<date>",
                head,
                flags=re.IGNORECASE,
            )
        return head + separator + tail

    @staticmethod
    def _normalize_money_suffixes(text):
        """Move currency symbols after amounts to the position used by GG's parser."""
        stack = re.compile(r"(?m)^Seat \d+: (?P<name>.+?) \([\d,.]+ (?P<c>[$¥]) in chips\)")
        stacks = list(stack.finditer(text))
        symbols = {m["c"] for m in stacks}
        if not symbols:
            return text
        header = text.partition("\n")[0]
        if len(symbols) != 1 or any(c not in symbols for c in re.findall(r"[$¥]", header)):
            raise FpdbParseError("Conflicting GG currency symbols")
        amount = re.compile(
            r"(?<![\w.,])(?P<n>\d+(?:,\d{3})*(?:\.\d+)?) (?P<c>[$¥])"
            r"(?= in chips\b| to\b| and\b| from\b| \||\)|$)"
        )
        names = sorted((m["name"] for m in stacks), key=len, reverse=True)

        def normalize_line(line):
            # Player names can themselves contain amount-like text.
            seat = re.match(r"Seat \d+: ", line)
            start = seat.end() if seat else 0
            for name in names:
                if line.startswith(name, start) and line[start + len(name) :].startswith((" ", ":")):
                    end = start + len(name)
                    return line[:end] + amount.sub(lambda m: m["c"] + m["n"], line[end:])
            # Preserve names in dealt-card and returned-bet lines as well.
            for marker in ("Dealt to ", " returned to "):
                pos = line.find(marker)
                if pos < 0:
                    continue
                start = pos + len(marker)
                for name in names:
                    end = start + len(name)
                    if line.startswith(name, start) and (end == len(line) or line[end] in " :"):
                        return (
                            amount.sub(lambda m: m["c"] + m["n"], line[:start])
                            + line[start:end]
                            + amount.sub(lambda m: m["c"] + m["n"], line[end:])
                        )
            return amount.sub(lambda m: m["c"] + m["n"], line)

        head, separator, body = text.partition("\n")
        return head + separator + "\n".join(normalize_line(line) for line in body.split("\n"))

    def processHand(self, handText):
        generic = re.match(r"^Poker[ \t]+Hand[ \t]+#\d+:", handText) is not None
        declaration = self.source_declaration
        if declaration and (declaration.room != "GGPoker" or declaration.kind != SourceKind.NATIVE):
            raise FpdbParseError("Conflicting GG source declaration")
        if generic and not declaration and not re.search(r"\| (?:Jackpot|Bingo|Fortune|Tax) ", handText):
            raise FpdbParseError("Ambiguous Poker Hand header requires a source declaration")
        hand = super().processHand(self._normalize_money_suffixes(self._normalize_header(handText)))
        # A letter prefix in a generic "Poker Hand" ID identifies a format
        # family, not the room that produced it. Persist the provisional
        # decision for prefixed IDs as well so new imports cannot enter
        # canonical statistics as legacy rows with missing provenance.
        provenance = resolve_provenance(
            text_format="GGPoker", compatible_room="GGPoker", declaration=declaration
        )
        # The legacy numeric column drops the prefix. Retain the exact source
        # token so admission can distinguish different IDs with equal digits.
        source_id = re.search(r"^Poker[ \t]+Hand[ \t]+#([A-Z]{0,2}[0-9]+):", handText.removeprefix("\ufeff"),
                              re.MULTILINE | re.IGNORECASE)
        if source_id is None:
            raise FpdbParseError("Missing GGPoker source hand identifier")
        hand.source_provenance = replace(provenance, source_hand_id=source_id.group(1))
        return hand

    def determineGameType(self, hand_text: str) -> dict[str, str]:
        """Parse hand text to determine game type information."""
        hand_text = self._normalize_header(hand_text)
        m = self.re_game_info.search(hand_text)
        if not m:
            tmp = hand_text[0:200]
            log.error("determineGameType not found: '%s'", tmp)
            raise FpdbParseError

        mg = m.groupdict()

        # Parse different aspects of game info
        info = {}
        info.update(self._parse_basic_game_info(mg))
        info.update(self._parse_game_type_and_currency(mg))

        # Handle special currency case
        if info.get("currency") in ("T$", None) and info["type"] == "ring":
            info["currency"] = "play"

        # Adjust fixed limit blinds
        self._adjust_fixed_limit_blinds(info, mg, hand_text)

        # All-in or Fold detection via table name prefix
        m_table = self.re_hand_info.search(hand_text)
        if m_table and "AFO" in m_table.groupdict().get("TABLE", ""):
            game = mg.get("GAME", "")
            if game and ("Omaha" in game or "PLO" in game or game == "OM"):
                info["category"] = "aof_omaha"
            elif game and ("Hold" in game or "ShortDeck" in game):
                info["category"] = "aof_holdem"

        return info

    def _parse_datetime(self, hand: Hand, datetime_str: str) -> None:
        """Parse and set hand start time from datetime string."""
        # 2008/11/12 10:00:48 CET [2008/11/12 4:00:48 ET]
        # (both dates are parsed so ET date overrides the other)
        datetimestr = "2000/01/01 00:00:00"  # default used if time not found
        m1 = self.re_date_time1.finditer(datetime_str)
        for a in m1:
            datetimestr = "{}/{}/{} {}:{}:{}".format(
                a.group("Y"),
                a.group("M"),
                a.group("D"),
                a.group("H"),
                a.group("MIN"),
                a.group("S"),
            )
        wall_clock = datetime.datetime.strptime(datetimestr, HAND_TIME_FORMAT)  # noqa: DTZ007 - zone resolved below
        m = RE_HAND_NUMBER.match(hand.handText)
        utc = self._session_time(int(m.group("HID"))) if m else None
        hand.startTime = utc if utc is not None else hand_time_to_utc(wall_clock, None)

    def _session_time(self, number: int) -> datetime.datetime | None:
        """The UTC start of hand ``number``, from its file's session (worked out once per file)."""
        in_path = str(getattr(self, "in_path", "") or "")
        cached = self._session_times
        # A hand not seen yet was appended since: an auto-import pass rereads the file.
        if cached is None or cached[0] != in_path or number not in cached[1]:
            # The whole file, not self.obs: an auto-import pass only reads the
            # hands appended since the last one, and the first hand is not there.
            text = getattr(self, "whole_file", "") or getattr(self, "obs", "") or ""
            stamps = []
            for m in RE_HAND_TIME.finditer(text):
                try:
                    wall_clock = datetime.datetime.strptime(m.group("TIME"), HAND_TIME_FORMAT)  # noqa: DTZ007
                except ValueError:
                    continue
                stamps.append((int(m.group("HID")), wall_clock))
            cached = self._session_times = (in_path, session_hand_times(in_path, stamps))
        return cached[1].get(number)

    def _detect_currency(self, buyin_str: str, hand: Hand) -> None:
        """Detect and set currency from buyin string."""
        currency_mapping = {
            "$": "USD",
            "£": "GBP",
            "€": "EUR",
            "₹": "INR",
            "¥": "CNY",
        }

        for symbol, currency in currency_mapping.items():
            if symbol in buyin_str:
                hand.buyinCurrency = currency
                return

        if "FPP" in buyin_str or "SC" in buyin_str:
            hand.buyinCurrency = "PSFP"
        elif re.match("^[0-9+]*$", buyin_str.strip()):
            hand.buyinCurrency = "play"
        else:
            log.error("Failed to detect currency. Hand ID: %s: '%s'", hand.handid, buyin_str)
            raise FpdbParseError

    def _process_buyin_info(self, hand: Hand, info: dict) -> None:
        """Process tournament buyin information."""
        buyin_str = info["BUYIN"].strip()

        if buyin_str == "Freeroll":
            hand.buyin = hand.fee = 0
            hand.buyinCurrency = "FREE"
            return
        if buyin_str == "":
            hand.buyin = hand.fee = 0
            hand.buyinCurrency = "NA"
            return

        self._detect_currency(buyin_str, hand)

        # Remove currency symbols
        currency_chars = str.maketrans("", "", "$€£FPPSC₹")
        info["BIAMT"] = info["BIAMT"].translate(currency_chars)

        if hand.buyinCurrency != "PSFP":
            self._handle_bounty_and_fees(hand, info)
        else:
            hand.buyin = int(100 * Decimal(info["BIAMT"]))
            hand.fee = 0

    def _handle_bounty_and_fees(self, hand: Hand, info: dict) -> None:
        """Handle bounty tournaments and fee calculation."""
        if info["BOUNTY"] is not None:
            # Swap BOUNTY and BIRAKE values for bounty tournaments
            info["BOUNTY"], info["BIRAKE"] = info["BIRAKE"], info["BOUNTY"]
            info["BOUNTY"] = info["BOUNTY"].strip("$€£₹")
            hand.koBounty = int(100 * Decimal(info["BOUNTY"]))
            hand.isKO = True
        else:
            hand.isKO = False

        info["BIRAKE"] = info["BIRAKE"].strip("$€£₹")
        hand.buyin = int(100 * Decimal(info["BIAMT"])) + hand.koBounty
        hand.fee = int(100 * Decimal(info["BIRAKE"]))

    def readHandInfo(self, hand: Hand) -> None:
        """Read and parse hand information from hand text."""
        self._validate_hand_summary(hand)
        info = self._extract_hand_info(hand)
        self._process_hand_info(hand, info)
        self._check_special_conditions(hand)

    def _validate_hand_summary(self, hand: Hand) -> None:
        """Validate that hand has proper summary structure."""
        if hand.handText.count("*** SUMMARY ***") != 1:
            self.raise_summary_partial(hand, "*** SUMMARY ***")

    def _extract_hand_info(self, hand: Hand) -> dict[str, str]:
        """Extract hand information using regex patterns."""
        info = {}
        # search()'s second positional argument is pos, not flags: passing re.DOTALL
        # started the scan 16 characters in. Harmless so far -- the table line sits
        # further down -- but it silently skips the head of every hand.
        m = self.re_hand_info.search(hand.handText)
        m2 = self.re_game_info.search(hand.handText)
        if m is None or m2 is None:
            tmp = hand.handText[0:200]
            log.error("readHandInfo not found: '%s'", tmp)
            raise FpdbParseError

        info.update(m.groupdict())
        info.update(m2.groupdict())
        return info

    def _process_hand_info(self, hand: Hand, info: dict[str, str]) -> None:
        """Process extracted hand information into hand object."""
        for key in info:
            if key == "DATETIME":
                self._parse_datetime(hand, info[key])
            elif key == "HID":
                hand.handid = info[key]
            elif key == "TOURNO":
                hand.tourNo = info[key]
            elif key == "TABLE":
                # re_hand_info has always captured the name off "Table 'PLOWhite4'
                # 6-max", but nothing read it, so every hand was stored with the
                # empty default. Tournament hands showed the damage: Hand prefixes
                # the tournament number, which left a bare "249773363 ".
                hand.tablename = info[key]
            elif key == "BUYIN" and hand.tourNo is not None:
                self._process_buyin_info(hand, info)
            elif key == "LEVEL":
                hand.level = info[key]
            elif key == "SHOOTOUT" and info[key] is not None:
                hand.isShootout = True
            elif key == "MAX" and info[key] is not None:
                hand.maxseats = int(info[key])
                hand.gametype["maxSeats"] = hand.maxseats

        # Process rake and pot information from summary
        self._process_rake_info(hand)

    def _process_rake_info(self, hand: Hand) -> None:
        """Process rake and pot information from summary section."""
        # Extract rake and pot information from summary
        rake_match = self.re_rake.search(hand.handText)
        if rake_match:
            pot_total = self.clearMoneyString(rake_match.group("POT"))
            rake_amount = rake_match.group("RAKE")

            # Set rake if found in hand history (rake group is optional).
            # The jackpot/bingo/fortune/tax drops leave the pot just like the
            # rake does; leaving them out made that money vanish from the hand
            # (money in no longer matched money out), which is what pushed
            # Hand.totalPot() into miscounting pots elsewhere.
            if rake_amount:
                total_taken = Decimal(self.clearMoneyString(rake_amount))
                for extra in ("JACKPOT", "BINGO", "FORTUNE", "TAX"):
                    amount = rake_match.group(extra)
                    if amount:
                        total_taken += Decimal(self.clearMoneyString(amount))
                hand.rake = total_taken

            # Store total pot for validation (this helps with pot calculation)
            if pot_total:
                hand.totalpot = Decimal(pot_total)

    def _check_special_conditions(self, hand: Hand) -> None:
        """Check for special game conditions."""
        if "Zoom" in self.in_path or "Rush" in self.in_path:
            hand.gametype["fast"], hand.isFast = True, True

        if self.re_cancelled.search(hand.handText):
            msg = f"Hand '{hand.handid}' was cancelled."
            raise FpdbHandPartial(msg)

    def readButton(self, hand: Hand) -> None:
        """Read and set button position from hand text."""
        m = self.re_button.search(hand.handText)
        if m:
            hand.buttonpos = int(m.group("BUTTON"))
        else:
            hand.buttonpos = 0

    def readPlayerStacks(self, hand: Hand) -> None:
        """Read and set player stack information from hand text."""
        log.debug("readPlayerStacks")
        pre, _post = hand.handText.split("*** SUMMARY ***")
        m = self.re_player_info.finditer(pre)
        for a in m:
            hand.addPlayer(
                int(a.group("SEAT")),
                a.group("PNAME"),
                self.clearMoneyString(a.group("CASH")),
                sitout=bool(a.group("SITOUT")),
            )

    def markStreets(self, hand: Hand) -> None:
        """Mark different streets in the hand text."""
        log.debug(f"markStreets: gametype base = {hand.gametype.get('base')}")

        # All-in or Fold format: no FLOP marker; PREFLOP contains all actions,
        # board is in the SUMMARY line. Map PREFLOP actions to FLOP (AoF model)
        # and populate board streets from the summary board line.
        if is_aof_category(hand.gametype.get("category")):
            self._mark_aof_streets(hand)
            return

        if hand.gametype["base"] in ("hold"):
            log.debug(f"markStreets: processing hold game, handText length = {len(hand.handText)}")
            log.debug(f"markStreets: handText preview = {hand.handText[:200]}")
            log.debug(f"markStreets: checking for HOLE CARDS: {'*** HOLE CARDS ***' in hand.handText}")
            log.debug(f"markStreets: checking for FLOP: {'*** FLOP ***' in hand.handText}")
            m = re.search(
                r"\*\*\* HOLE CARDS \*\*\*(?P<PREFLOP>(.+(?P<FLOPET>\[\S\S\]))?.+(?=\*\*\* (FIRST\s)?FLOP \*\*\*)|.+)"
                r"(\*\*\* FLOP \*\*\*(?P<FLOP>  ?(\[\S\S\] )?\[(\S\S ?)?\S\S \S\S\]"
                r".+(?=\*\*\* (FIRST\s)?TURN \*\*\*)|.+))?"
                r"(\*\*\* TURN \*\*\* \[\S\S \S\S \S\S] (?P<TURN>\[\S\S\].+(?=\*\*\* (FIRST\s)?RIVER \*\*\*)|.+))?"
                r"(\*\*\* RIVER \*\*\* \[\S\S \S\S \S\S \S\S] (?P<RIVER>\[\S\S\].+))?"
                r"(\*\*\* FIRST FLOP \*\*\*(?P<FLOP1>  ?(\[\S\S\] )?\[\S\S \S\S \S\S\]"
                r".+(?=\*\*\* FIRST TURN \*\*\*)|.+))?"
                r"(\*\*\* FIRST TURN \*\*\* \[\S\S \S\S \S\S] (?P<TURN1>\[\S\S\].+(?=\*\*\* FIRST RIVER \*\*\*)|.+))?"
                r"(\*\*\* FIRST RIVER \*\*\* \[\S\S \S\S \S\S \S\S] (?P<RIVER1>\[\S\S\]"
                r".+?(?=\*\*\* SECOND (FLOP|TURN|RIVER) \*\*\*)|.+))?"
                r"(\*\*\* SECOND FLOP \*\*\*(?P<FLOP2>  ?(\[\S\S\] )?\[\S\S \S\S \S\S\]"
                r".+(?=\*\*\* SECOND TURN \*\*\*)|.+))?"
                r"(\*\*\* SECOND TURN \*\*\* \[\S\S \S\S \S\S] (?P<TURN2>\[\S\S\].+(?=\*\*\* SECOND RIVER \*\*\*)|.+))?"
                r"(\*\*\* SECOND RIVER \*\*\* \[\S\S \S\S \S\S \S\S] "
                r"(?P<RIVER2>\[\S\S].+?(?=\*\*\* THIRD (FLOP|TURN|RIVER) \*\*\*)|.+))?"
                r"(\*\*\* THIRD FLOP \*\*\*(?P<FLOP3>  ?(\[\S\S] )?"
                r"\[\S\S \S\S \S\S].+(?=\*\*\* THIRD TURN \*\*\*)|.+))?"
                r"(\*\*\* THIRD TURN \*\*\* \[\S\S \S\S \S\S] (?P<TURN3>\[\S\S\].+(?=\*\*\* THIRD RIVER \*\*\*)|.+))?"
                r"(\*\*\* THIRD RIVER \*\*\* \[\S\S \S\S \S\S \S\S] (?P<RIVER3>\[\S\S\].+))?",
                hand.handText,
                re.DOTALL,
            )

            # Store the matched streets in hand.streets
            if m:
                log.debug(f"markStreets: regex matched, updating hand.streets with {list(m.groupdict().keys())}")
                hand.streets.update(m.groupdict())
                # A hand run twice has its shared streets labelled FIRST, so the
                # betting lands in FLOP1/TURN1/RIVER1 while FLOP/TURN/RIVER keep
                # at most the board. readAction only ever visits the plain
                # streets, so every post-flop bet of such a hand was dropped and
                # its players were recorded as having paid their pre-flop chips
                # and nothing more -- one hand showed 0.71 put in for a 9.71 pot.
                # The betting moves to the plain street, where the street stats
                # expect it; the FIRST street keeps its board line, which
                # readCommunityCards needs to build the first run's board. It
                # must not keep the betting too: a hand run twice turns
                # FLOP1/TURN1/RIVER1 into action streets of their own, and the
                # bets would then be counted on both.
                for street in ("FLOP", "TURN", "RIVER"):
                    run_first = hand.streets.get(street + "1")
                    if run_first and not (hand.streets.get(street) or "").strip():
                        hand.streets[street] = run_first
                        hand.streets[street + "1"] = run_first.split("\n", 1)[0]
                log.debug(f"markStreets: hand.streets now has keys {list(hand.streets.keys())}")
            else:
                log.debug("markStreets: regex did not match")

            # Only use re_board3 as fallback if main regex didn't capture streets
            if not hand.streets.get("FLOP") and (m1 := self.re_board3.search(hand.handText)):
                hand.streets.update(
                    {
                        "FLOP": "[{}]".format(m1.group("FLOP")),
                        "TURN": "[{}]".format(m1.group("TURN")),
                        "RIVER": "[{}]".format(m1.group("RIVER")),
                    },
                )

            # Detect run-it-twice / run-it-three from the FIRST/SECOND/THIRD
            # board streets so the extra boards get stored and replayed.
            # A hand run twice from the turn shares its flop, so counting FLOPn
            # alone missed it: every street the run reaches has to be looked at.
            runs = sum(
                1
                for run in ("1", "2", "3")
                if any(hand.streets.get(street + run) for street in ("FLOP", "TURN", "RIVER"))
            )
            if runs >= 2:
                hand.runItTimes = runs

    @staticmethod
    def _mark_aof_streets(hand: Hand) -> None:
        """Street markers for All-in or Fold hands.

        GG AoF format has no FLOP marker; the PREFLOP section holds all
        actions.  Board cards come from the SUMMARY line.  Remap PREFLOP
        actions to the FLOP street (the AoF model has no PREFLOP) and set
        board streets from the summary board line.
        """
        hand.streets["FLOP"] = ""
        # Extract the PREFLOP section text for actions
        m = re.search(
            r"\*\*\* PREFLOP \*\*\*(.+?)(?=\*\*\* TURN|\*\*\* SHOWDOWN|Hero: shows|\w+: shows)",
            hand.handText,
            re.DOTALL,
        )
        if m:
            hand.streets["FLOP"] = m.group(1).strip()
        # Board from SUMMARY line
        board_m = re.search(r"Board\s+\[(.+?)\]", hand.handText)
        if board_m:
            cards = board_m.group(1).split()
            if len(cards) >= 3:
                hand.streets["FLOP"] += "\n[" + " ".join(cards[:3]) + "]"
            if len(cards) >= 4:
                hand.streets["TURN"] = "[" + cards[3] + "]"
            if len(cards) >= 5:
                hand.streets["RIVER"] = "[" + cards[4] + "]"

    def readCommunityCards(
        self,
        hand: Hand,
        street: str,
    ) -> None:  # street has been matched by markStreets, so exists in this hand
        """Read and set community cards for a given street."""
        if (
            street != "FLOPET" or hand.streets.get("FLOP") is None
        ):  # a list of streets which get dealt community cards (i.e. all but PREFLOP)
            m = self.re_board.search(hand.streets[street])
            hand.setCommunityCards(street, m.group("CARDS").split()) if m else None

    def readSTP(self, hand: Hand) -> None:
        """Read straight to play information from hand text."""
        log.debug("readSTP")
        m = self.re_stp.search(hand.handText)
        if m:
            hand.tourneyTypeId = 0
            # "Cash Drop to Pot : total $1" is house money seeded into the pot:
            # nobody posts it, but the summary's total pot and the winner's
            # collection include it, so without it the hand did not balance.
            hand.addSTP(self.clearMoneyString(m.group("AMOUNT")))

    def readAntes(self, hand: Hand) -> None:
        """Read and add ante information from hand text."""
        log.debug("readAntes")
        m = self.re_antes.finditer(hand.handText)
        for player in m:
            hand.addAnte(player.group("PNAME"), self.clearMoneyString(player.group("ANTE")))

    def readBringIn(self, hand: Hand) -> None:
        """Read and add bring-in information from hand text."""
        m = self.re_bring_in.search(hand.handText, re.DOTALL)
        if m:
            hand.addBringIn(m.group("PNAME"), self.clearMoneyString(m.group("BRINGIN")))

    def readBlinds(self, hand: Hand) -> None:
        """Read and add blind information from hand text."""
        live_blind = True
        # Collected up front: the straddle loop below only fills this after the
        # blind loops have run, so their "did this player straddle?" test could
        # never fire. A straddler's blind was therefore charged twice -- once as
        # the blind, once inside the straddle, which is the total they put up.
        straddles = {a.group("PNAME"): True for a in self.re_post_straddle.finditer(hand.handText)}

        for a in self.re_post_sb.finditer(hand.handText):
            if a.group("PNAME") in straddles:
                live_blind = False
                continue
            if live_blind:
                hand.addBlind(a.group("PNAME"), "small blind", self.clearMoneyString(a.group("SB")))
                live_blind = False
            else:
                # Post dead blinds as ante
                hand.addBlind(a.group("PNAME"), "secondsb", self.clearMoneyString(a.group("SB")))

        for a in self.re_post_missed.finditer(hand.handText):
            hand.addBlind(a.group("PNAME"), "secondsb", self.clearMoneyString(a.group("SBBB")))

        # A re-straddle prints one line per step for the same seat -- $0.04, then
        # $0.08, then $0.16 -- and each states that player's running total, not
        # an increment. Adding every line charged them the whole ladder (0.28
        # instead of 0.16), so keep only the last figure per player.
        last_straddle: dict[str, str] = {}
        for a in self.re_post_straddle.finditer(hand.handText):
            last_straddle[a.group("PNAME")] = self.clearMoneyString(a.group("STRADDLE"))
        for pname, amount in last_straddle.items():
            hand.addBlind(pname, "straddle", amount)
            straddles[pname] = True

        live_blind = True

        for a in self.re_post_bb.finditer(hand.handText):
            # The post was only ever used to clear live_blind for the button-blind
            # branch below; the blind itself was never added to the hand. Every
            # GGPoker hand was therefore stored one big blind short, which made
            # totalcollected exceed the pot and pushed Hand.totalPot() to book an
            # uncalled bet as a collectable pot (and the surplus as phantom rake).
            if a.group("PNAME") in straddles:
                # A straddler's blind is already covered: GGPoker prints both
                # "posts big blind $0.02" and "straddle $0.04" for them, and the
                # straddle is the total they put up, not an increment on top.
                # Adding both charged them one big blind twice.
                live_blind = False
                continue
            # NB: a hand can carry several "posts big blind" lines (a player
            # joining the table posts one too). Recording the extra ones as dead
            # blinds ("secondsb", as the small-blind loop does) was measured on
            # the full 26 428-hand corpus and made things worse -- 76.8 % of
            # hands conserving money against 79.8 % when every post is added as
            # a live blind -- so they are all added the same way here.
            hand.addBlind(a.group("PNAME"), "big blind", self.clearMoneyString(a.group("BB")))
            live_blind = False

        # The final straddle includes the button blind, even when another
        # blind was processed first.
        posts = list(self.re_post_bub.finditer(hand.handText))
        hand._straddled_button_blinds = [post.group("PNAME") for post in posts if post.group("PNAME") in straddles]
        button_posts = (post for post in posts if post.group("PNAME") not in straddles)
        for a in button_posts:
            if live_blind:
                hand.addBlind(a.group("PNAME"), "button blind", self.clearMoneyString(a.group("BUB")))
            else:
                hand.addBlind(a.group("PNAME"), "secondsb", self.clearMoneyString(a.group("BUB")))

    def readHoleCards(self, hand: Hand) -> None:
        """Read and set hole cards for players from hand text."""
        # First, mark all players who were dealt cards (even if hidden)
        self._mark_dealt_players(hand)

        self._process_initial_streets(hand)
        self._process_remaining_streets(hand)
        self._fix_draw_games(hand)

    def _mark_dealt_players(self, hand: Hand) -> None:
        """Mark all players who were dealt cards (even if cards are hidden)."""
        # Find all "Dealt to" lines and mark those players as dealt
        for m in self.re_dealt_cards.finditer(hand.handText):
            player_name = m.group("PNAME")
            # Mark player as dealt by adding to the dealt set
            # Don't add empty cards as it causes issues with holecards processing
            hand.dealt.add(player_name)

    def _process_initial_streets(self, hand: Hand) -> None:
        """Process PREFLOP and DEAL streets for hero cards."""
        # First mark the streets in the hand text
        self.markStreets(hand)

        for street in ("PREFLOP", "DEAL"):
            if street in hand.streets:
                self._process_hero_cards_for_street(hand, street)

    def _process_remaining_streets(self, hand: Hand) -> None:
        """Process all other streets for hole cards."""
        for street, text in hand.streets.items():
            if not text or street in ("PREFLOP", "DEAL"):
                continue  # already done these
            self._process_hero_cards_for_street(hand, street)

    def _process_hero_cards_for_street(self, hand: Hand, street: str) -> None:
        """Process hero cards for a specific street."""
        m = self.re_HeroCards.finditer(hand.streets[street])
        for found in m:
            player = found.group("PNAME")
            newcards = found.group("NEWCARDS").split(" ")
            oldcards = [] if found.group("OLDCARDS") is None else found.group("OLDCARDS").split(" ")

            hand.hero = player
            self._add_hole_cards_by_game_type(hand, street, player, newcards, oldcards)

    def _add_hole_cards_by_game_type(
        self,
        hand: Hand,
        street: str,
        player: str,
        newcards: list[str],
        oldcards: list[str],
    ) -> None:
        """Add hole cards based on game type and street."""
        stud_initial_cards = 3

        if street == "THIRD" and len(newcards) == stud_initial_cards:
            # Hero in stud game
            hand.addHoleCards(street, player, closed=newcards, shown=False, mucked=False, dealt=True)
        elif (street == "PREFLOP" and hand.gametype["base"] == "hold") or street == "DEAL":
            if hand.gametype["category"] in ("studhi", "studhilo") and street == "DEAL":
                hand.addHoleCards(
                    street,
                    player,
                    closed=oldcards,
                    open=newcards,
                    shown=False,
                    mucked=False,
                    dealt=True,
                )
            else:
                hand.addHoleCards(street, player, closed=newcards, shown=False, mucked=False, dealt=True)

    def _fix_draw_games(self, hand: Hand) -> None:
        """Fix draw games by inserting DRAW marker."""
        if hand.gametype["category"] in ("27_1draw", "fivedraw"):
            # isolate the first discard/stand pat line (thanks Carl for the regex)
            discard_split = re.split(
                r"(?:(.+(?: stands pat|: discards).+))",
                hand.handText,
                maxsplit=0,
                flags=re.DOTALL,
            )
            if len(hand.handText) != len(discard_split[0]):
                # DRAW street found, reassemble, with DRAW marker added
                discard_split[0] += "*** DRAW ***"
                hand.handText = "".join(discard_split)

    @staticmethod
    def _action_text(hand: Hand, street: str) -> str:
        """The text a street's betting is read from, empty when it has none.

        A split hand deals two boards and bets them together. Unlike the rooms
        that print a street's betting after the second board's line, GGPoker
        prints it under the FIRST label, which markStreets moves onto the plain
        street; the SECOND block carries the other board's cards alone. So a
        numbered board street has no betting of its own -- reading it under its
        own name stored every postflop action of the hand a second time -- and
        the plain street reads the betting it now holds.
        """
        if hand.gametype["split"] and street[-1:].isdigit() and street[:-1] in hand.communityStreets:
            return ""
        if hand.gametype["split"] and street in hand.communityStreets and not hand.streets.get(street):
            # A hand that does print the betting after the second board's line
            # keeps it in the numbered block.
            return hand.streets.get(street + "2") or ""
        return hand.streets.get(street) or ""

    def readAction(self, hand: Hand, street: str) -> None:
        """Read and parse player actions for a given street."""
        log.debug(f"readAction: CALLED for street {street}")
        text = self._action_text(hand, street)
        log.debug(f"readAction: processing street {street}, {len(text)} characters")
        m = self.re_action.finditer(text)
        action_count = 0
        for action in m:
            action_count += 1
            log.debug("readAction: found action %s: %s", action_count, action.groupdict())
        log.debug(f"readAction: total actions found for {street}: {action_count}")
        log.debug(f"readAction: hand.actions[{street}] before processing: {len(hand.actions.get(street, []))} actions")
        # Reset iterator for actual processing
        m = self.re_action.finditer(text)
        processed_count = 0
        for action in m:
            player_name = action.group("PNAME")
            amount = self.clearMoneyString(action.group("BET")) if action.group("BET") else None
            action_type = action.group("ATYPE").strip()
            processed_count += 1

            log.debug("readAction: processing action %s: %s %s %s", processed_count, player_name, action_type, amount)

            if action_type == "raises":
                # Only some sites provide the target amount for raises
                log.debug(f"readAction: calling hand.addRaiseBy({street}, {player_name}, {amount})")
                hand.addRaiseBy(street, player_name, amount)
            elif action_type == "calls":
                log.debug(f"readAction: calling hand.addCall({street}, {player_name}, {amount})")
                hand.addCall(street, player_name, amount)
            elif action_type == "bets":
                log.debug(f"readAction: calling hand.addBet({street}, {player_name}, {amount})")
                hand.addBet(street, player_name, amount)
            elif action_type == "folds":
                log.debug(f"readAction: calling hand.addFold({street}, {player_name})")
                hand.addFold(street, player_name)
            elif action_type == "checks":
                log.debug(f"readAction: calling hand.addCheck({street}, {player_name})")
                hand.addCheck(street, player_name)
            elif action_type == "discards":
                hand.addDiscard(street, player_name, action.group("BET").split(" "), action.group("DISCARDED"))
            elif action_type == "stands pat":
                hand.addStandsPat(street, player_name, action.group("CARDS"))
            elif action_type in ("shows", "shows down"):
                hand.addShownCards(
                    cards=action.group("CARDS").split(" "),
                    player=player_name,
                    shown=True,
                    mucked=False,
                    string=action.group("STRING"),
                )

        # Give an uncalled bet back. re_uncalled was declared but never used, so
        # the money a player bet and nobody called stayed in pot.committed: their
        # winning hand was booked as a loss. Hand.totalPot() cannot repair it here
        # either, since readHandInfo sets hand.totalpot from the summary line and
        # totalPot() then trusts it and skips its own uncalled-bet detection.
        if uncalled := self.re_uncalled.search(text):
            hand.addUncalled(street, uncalled.group("PNAME").strip(), self.clearMoneyString(uncalled.group("BET")))

        log.debug(f"readAction: hand.actions[{street}] after processing: {len(hand.actions.get(street, []))} actions")
        street_actions = hand.actions.get(street, [])
        if street_actions:
            log.debug(f"readAction: first action: {street_actions[0]}")

    def readShowdownActions(self, hand: Hand) -> bool:
        """Read and parse showdown actions from hand text."""
        for shows in self.re_showdown_action.finditer(hand.handText):
            cards = shows.group("CARDS")
            cards = [c.strip() for c in cards.split(" ")]
            if (
                hand.gametype["category"] in ("holdem")
                and len(cards) > self.MIN_HOLDEM_CARDS
                and hand.gametype["base"] == "hold"
            ):
                hand.addShownCards(cards=cards[0:2], player=shows.group("PNAME"), shown=True, mucked=False)

        for shows in self.re_ShownCards.finditer(hand.handText):
            if shows.group("CARDS") is not None:
                cards = shows.group("CARDS")
                cards = [c.strip() for c in cards.split(" ")]

                (
                    shown,
                    mucked,
                ) = (True, False) if shows.group("SHOWED") == "showed" else (False, True)

                if (
                    hand.gametype["category"] in ("holdem")
                    and len(cards) > self.MIN_HOLDEM_CARDS
                    and hand.gametype["base"] == "hold"
                ):
                    hand.addShownCards(cards=cards[0:2], player=shows.group("PNAME"), shown=shown, mucked=mucked)
                elif len(cards) > 0:
                    hand.addShownCards(cards=cards, player=shows.group("PNAME"), shown=shown, mucked=mucked)

                if (
                    shows.group("STRING") is not None
                    and hand.gametype["category"] in ("holdem", "omahahi", "omahahilo")
                    and len(cards) > 0
                ):
                    hand.addShownCards(
                        cards=cards,
                        player=shows.group("PNAME"),
                        shown=shown,
                        mucked=mucked,
                        string=shows.group("STRING"),
                    )

        if self.re_bounty.search(hand.handText) is None:
            m = self.re_winning_rank_one.search(hand.handText)
            if m:
                hand.addShownCards(
                    cards=[],
                    player=m.group("PNAME"),
                    shown=False,
                    mucked=False,
                    string="Tournament Winner",
                )
        return True

    def readTourneyResults(self, hand: Hand) -> None:
        """Reads knockout bounties and add them to the koCounts dict."""
        if self.re_bounty.search(hand.handText) is None:
            return

        ko_amounts = {}
        for a in self.re_progressive.finditer(hand.handText):
            if a.group("PNAME") not in ko_amounts:
                ko_amounts[a.group("PNAME")] = 0
            ko_amounts[a.group("PNAME")] += int(100 * Decimal(a.group("AMT")))

        if ko_amounts:
            hand.koCounts.update(ko_amounts)

        ko_amounts = {}
        for a in self.re_bounty.finditer(hand.handText):
            if a.group("PNAME") not in ko_amounts:
                ko_amounts[a.group("PNAME")] = 0
            if a.group("SPLIT") == "split":
                ko_amounts[a.group("PNAME")] += int(50 * Decimal(a.group("AMT")))
            else:
                ko_amounts[a.group("PNAME")] += int(100 * Decimal(a.group("AMT")))

        if ko_amounts:
            hand.koCounts.update(ko_amounts)

    def readCollectPot(self, hand: Hand) -> None:
        """Read and parse pot collection information from hand text."""
        i = 0
        pre, post = hand.handText.split("*** SUMMARY ***")
        hand.cashedOut = self.re_cashed_out.search(pre) is not None

        if hand.runItTimes == 0 and hand.cashedOut is False:
            for line in post.splitlines():
                if not line.startswith("Seat "):
                    continue
                collect_match = self.re_collect_pot.search(line)
                if collect_match:
                    player = collect_match.group("PNAME")
                    win_matches = re.finditer(
                        rf"(?:won|collected)\s+\(?{self.substitutions['CUR']}(?P<POT>[,.\d]+)\)?",
                        line,
                        re.IGNORECASE,
                    )
                    for wm in win_matches:
                        pot = self.clearMoneyString(wm.group("POT"))
                        hand.addCollectPot(player=player, pot=pot)
                        i += 1
        if i == 0:
            risks = self._cashout_risks(pre)
            won_by_cashed_out: dict[str, Decimal] = {}
            for m in self.re_collect_pot2.finditer(pre):
                player = m.group("PNAME")
                pot = self.clearMoneyString(m.group("POT"))
                if player in risks:
                    # A cashed-out player is not awarded the pot (see below).
                    won_by_cashed_out[player] = won_by_cashed_out.get(player, Decimal(0)) + Decimal(pot)
                    continue
                hand.addCollectPot(player=player, pot=pot)
            self._read_ev_cashouts(hand, pre, risks, won_by_cashed_out)

    def _cashout_risks(self, pre: str) -> dict[str, Decimal]:
        """The "Pays Cashout Risk" of each player who cashed out and won the pot."""
        risks: dict[str, Decimal] = {}
        for m in self.re_collect_pot4.finditer(pre):
            player = m.group("PNAME")
            risks[player] = risks.get(player, Decimal(0)) + Decimal(self.clearMoneyString(m.group("POT")))
        return risks

    def _read_ev_cashouts(
        self,
        hand: Hand,
        pre: str,
        risks: dict[str, Decimal],
        won_by_cashed_out: dict[str, Decimal],
    ) -> None:
        """Credit each EV Cashout the way PokerStars' "cashed out the hand" is.

        PokerStars does not award the pot to a player who cashed out: the
        cash-out amount is their only collection, recorded with addCashOutPot
        (collectees and cashOutAmounts, never totalcollected). A GGPoker player
        who cashes out is likewise paid their equity whatever the river brings,
        written one of two ways:
        - losing the pot: "Receives Cashout ($6.72)" -- the cash-out is $6.72;
        - winning it: "collected $20.85 from pot", then "Pays Cashout Risk
          ($3.89)" handed back -- the cash-out is the $16.96 left.
        Crediting the pot instead gave the winner the risk they paid back, and
        the loser nothing for the stake their cash-out had saved.

        GGPoker prints no cash-out fee (it is taken out of the equity), and the
        risk is not one, so cashOutFees stays empty.
        """
        for m in self.re_collect_pot3.finditer(pre):
            hand.addCashOutPot(m.group("PNAME"), self.clearMoneyString(m.group("POT")))
        for player, risk in risks.items():
            won = won_by_cashed_out.get(player)
            if won is None:
                log.warning("Hand %s: %s pays a cashout risk without winning the pot", hand.handid, player)
                continue
            hand.addCashOutPot(player, str(won - risk))

    def readOther(self, hand: Hand) -> None:
        """Read other information from hand text."""

    @staticmethod
    def getTableTitleRe(
        type_: str,
        table_name: str | None = None,
        tournament: str | None = None,
        table_number: str | None = None,
    ) -> str:
        """Returns string to search in windows titles."""
        regex = re.escape(str(table_name))
        if type_ == "tour":
            regex = re.escape(str(tournament)) + ".* (Table|Tisch) " + re.escape(str(table_number))
        log.info(
            "table_name='%s' tournament='%s' table_number='%s'",
            table_name,
            tournament,
            table_number,
        )
        log.info("returns: '%s'", regex)
        return regex

    def readSummaryInfo(self, summary_info_list: list) -> bool:  # noqa: ARG002
        """Read summary info from tournament summary."""
        log.info("enter method readSummaryInfo.")
        log.debug("Method readSummaryInfo non implemented.")
        return True

    def readShownCards(self, hand: Hand) -> None:
        """Read shown cards from hand text."""
        for m in self.re_ShownCards.finditer(hand.handText):
            if m.group("CARDS") is not None:
                cards = m.group("CARDS")
                cards = cards.split(" ")  # needs to be a list, not a set--stud needs the order
                string = m.group("STRING")
                if m.group("STRING2"):
                    string += "|" + m.group("STRING2")

                (shown, mucked) = (False, False)
                if m.group("SHOWED") == "showed":
                    shown = True
                elif m.group("SHOWED") == "mucked":
                    mucked = True

                hand.addShownCards(
                    cards=cards,
                    player=m.group("PNAME"),
                    shown=shown,
                    mucked=mucked,
                    string=string,
                )
