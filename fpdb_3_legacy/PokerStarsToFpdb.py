#    Copyright 2008-2011, Carl Gherardi
from __future__ import annotations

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

"""PokerStars hand history converter for FPDB.

This module provides functionality to parse PokerStars hand history files
and convert them into FPDB database format. It supports multiple PokerStars
skins including .COM, .FR, .IT, .ES, .PT, .EU, and .DE variants, and Paddy
Power's, Sky Poker's, Sisal's and SNAI's clients on PokerStars software (filed
by their configured folders, #888, #887, #893).

The converter handles various game types including Hold'em, Omaha, Stud,
Draw games, and tournaments across different betting structures.
"""


import contextlib
import datetime
import os
import re
from dataclasses import replace
from decimal import Decimal
from pathlib import Path
from typing import TYPE_CHECKING, Any, ClassVar

from fpdb_3_legacy.draw_exchange import DrawExchangeKey, reconstruct_exchange
from fpdb_3_legacy.evenbet_rooms import EVENBET_ROOMS, canonical_evenbet_room, normalize_evenbet
from fpdb_3_legacy.hand_provenance import HandProvenance, SourceKind, SourceReason, resolve_provenance
from fpdb_3_legacy.HandHistoryConverter import FpdbHandPartial, FpdbParseError, HandHistoryConverter
from fpdb_3_legacy.loggingFpdb import get_logger
from fpdb_3_legacy.offline_stars_rooms import OFFLINE_STARS_SITES, canonical_stars_room

if TYPE_CHECKING:
    from fpdb_3_legacy.Hand import Hand

# PokerStars HH Format
log = get_logger("pokerstars_parser")

_CLUBGG_BOMB_HEADER = re.compile(
    r"^(?P<prefix>ClubGG Hand #\d+:[ \t]+)Bomb Pot (?P<game>Hold'em No Limit) "
    r"\((?P<c>[¥$€£])(?P<sb>\d+(?:\.\d+)?)/(?P=c)(?P<bb>\d+(?:\.\d+)?)"
    r" - Ante (?P=c)(?P<ante>\d+(?:\.\d+)?) (?P<iso>CNY|USD|EUR|GBP)\)"
)
_CLUBGG_CURRENCIES = {"¥": "CNY", "$": "USD", "€": "EUR", "£": "GBP"}


def _clubgg_bomb_header(text: str):
    match = _CLUBGG_BOMB_HEADER.match(text)
    if match and _CLUBGG_CURRENCIES[match["c"]] == match["iso"]:
        return match
    return None


def _clubgg_bomb_evidence_matches(text: str, currency: str) -> bool:
    """Compare explicit source currencies and awards before shared parsing."""
    body, _, summary = text.partition("*** SUMMARY ***")
    money = r"\d+(?:,\d{3})*(?:\.\d+)?"
    symbols = r"[¥$€£]"
    action = re.compile(r"\b(?:posts|calls|bets|raises|collected|won)\b|^Total pot\b|^Uncalled bet\b")
    for line in text.splitlines()[1:]:
        marker = action.search(line)
        if marker and any(symbol != currency for symbol in re.findall(r"([¥$€£])(?=\d)", line[marker.end() :])):
            return False

    seats = {
        int(seat): name for seat, name in re.findall(r"^Seat (\d+): (.+?) \([^\n]*? in chips\)", body, re.MULTILINE)
    }
    awards: dict[str, Decimal] = {}
    for name, amount in re.findall(rf"^(.+?) collected {symbols}({money}) from ", body, re.MULTILINE):
        awards[name] = awards.get(name, Decimal(0)) + Decimal(amount.replace(",", ""))
    summaries = re.findall(
        rf"^Seat (\d+): (.+?)(?: collected| showed \[[^\]]*\] and (?:won|collected)) \({symbols}({money})\)",
        summary,
        re.MULTILINE,
    )
    if not awards or not summaries or not seats:
        return True
    if not set(awards).issubset(seats.values()):
        return False
    expected: dict[str, Decimal] = {}
    for seat, name, amount in summaries:
        player = seats.get(int(seat))
        if player is None or (name != player and not name.startswith(player + " (")):
            return False
        expected[player] = expected.get(player, Decimal(0)) + Decimal(amount.replace(",", ""))
    return awards == expected

# Site ID constants
SITE_POKERSTARS_COM = 32
SITE_POKERSTARS_FR = 33
SITE_POKERSTARS_IT = 34
SITE_POKERSTARS_ES = 35
SITE_POKERSTARS_PT = 36
SITE_POKERSTARS_EU = 37
SITE_POKERSTARS_DE = 130
# PokerStars on Betfair (2026): PokerStars histories headed "Betfair" (#733, #854).
SITE_POKERSTARS_BETFAIR = 143
# The standalone PokerStars UK client, retired on 7 October 2026 when its players
# moved to PokerStars on Betfair (143, #733). Historical imports only (#889).
SITE_POKERSTARS_UK = 145
# Paddy Power Poker's client on PokerStars software, opened on 28 October 2026
# (#888). The older iPoker client keeps its own room, Paddy Power Poker (65).
SITE_POKERSTARS_PADDY_POWER = 146
# Sky Poker's client on PokerStars software, opened on 19 November 2026 (#887).
# The older iPoker client keeps its own room, Sky Poker (72).
SITE_POKERSTARS_SKY = 147
# Sisal's and SNAI's Italian clients on the PokerStars Italy network (#893):
# Sisal since December 2024, SNAI since May 2026. Their older iPoker clients keep
# their own rooms, Sisal Poker (73) and Snai Poker (76), and PokerStars' own
# Italian client stays PokerStars.IT (34).
SITE_POKERSTARS_SISAL = 148
SITE_POKERSTARS_SNAI = 149
# PokerStars' Romanian client (#990), apart from PokerStars.COM (32), where a
# Romanian hand was filed before it had a room of its own. 150 is PHH's data
# source, 151 and 152 are iPoker rooms.
SITE_POKERSTARS_RO = 153
SITE_BOVADA = 19
SITE_MERGE = 26
STUD_HOLE_CARDS_COUNT = 3

# PokerStars skin ID mapping
POKERSTARS_SKIN_IDS = {
    "PokerStars.COM": SITE_POKERSTARS_COM,
    "PokerStars.FR": SITE_POKERSTARS_FR,
    "PokerStars.IT": SITE_POKERSTARS_IT,
    "PokerStars.ES": SITE_POKERSTARS_ES,
    "PokerStars.PT": SITE_POKERSTARS_PT,
    "PokerStars.EU": SITE_POKERSTARS_EU,
    "PokerStars.DE": SITE_POKERSTARS_DE,
    "PokerStars on Betfair": SITE_POKERSTARS_BETFAIR,
    "PokerStars.UK": SITE_POKERSTARS_UK,
    "PokerStars on Paddy Power": SITE_POKERSTARS_PADDY_POWER,
    "PokerStars on Sky": SITE_POKERSTARS_SKY,
    "PokerStars on Sisal": SITE_POKERSTARS_SISAL,
    "PokerStars on SNAI": SITE_POKERSTARS_SNAI,
    "PokerStars.RO": SITE_POKERSTARS_RO,
}

# Skins whose client no longer exists, with the last day it dealt a hand. A hand
# dated after it cannot come from that client, whatever its folder or hero
# mapping says: a UK player's PokerStars on Betfair hands keep the same screen
# name, and may be saved next to the old ones (#889).
POKERSTARS_RETIRED_SKINS: dict[str, datetime.date] = {
    "PokerStars.UK": datetime.date(2026, 10, 7),
}

# Skins whose client opened after PokerStars' own, with the first day it dealt a
# hand. A hand dated before it cannot come from that client, whatever its folder
# or hero mapping says: a Paddy Power player may have played PokerStars under
# the same screen name before the move (#888), and so may a Sky player (#887).
# Sisal's and SNAI's moves are known to the month only (#893): Sisal's players
# were migrated through December 2024, and SNAI's client is reported on the
# network from 2 May 2026. Their first day is the first of that month, so no
# hand of the new client is turned away; a hand from the months before is.
POKERSTARS_SKIN_FIRST_DAYS: dict[str, datetime.date] = {
    "PokerStars on Paddy Power": datetime.date(2026, 10, 28),
    "PokerStars on Sky": datetime.date(2026, 11, 19),
    "PokerStars on Sisal": datetime.date(2024, 12, 1),
    "PokerStars on SNAI": datetime.date(2026, 5, 1),
}

# Skins filed by the folder the user configured for them. Nothing in their files
# names the skin and no default client folder is documented, so fpdb guesses
# none: the folder the user set as the skin's HH or TS path is the provenance
# (#888, #887, #893). A copy of the files anywhere else is filed by its
# content, as PokerStars.COM for GBP stakes or PokerStars.IT for an Italian
# (ADM ID) header, unless its hero is mapped to the skin.
POKERSTARS_CONFIGURED_PATH_SKINS: tuple[str, ...] = (
    "PokerStars on Paddy Power",
    "PokerStars on Sky",
    "PokerStars on Sisal",
    "PokerStars on SNAI",
    "PokerStars.RO",
)

# Rooms whose folder name gives way to the folder the user configured for an
# enabled PokerStars room, while the room itself is off. Before PokerStars.RO
# existed (#990), the Romanian client could only be set up as another PokerStars
# site, its PokerStars.RO folder as that site's HH path; filing those hands
# under a room that is off left them with no hero and no HUD. The other
# regional folders keep their room: their hands have been filed there all
# along, and moving the new ones would split a player's history.
POKERSTARS_FOLDER_SKINS_YIELDING_TO_CONFIG: tuple[str, ...] = ("PokerStars.RO",)

_HEADER_DATE = re.compile(r"\b(?P<Y>\d{4})/(?P<M>\d{1,2})/(?P<D>\d{1,2})\b")
# PokerStars on Betfair writes PokerStars histories under its own name:
# "Betfair Hand #N: ..." and "Betfair Tournament #N, ..." (#733, #854). The
# 2010s Betfair Poker client's "***** Betfair Poker Hand History" is BetfairToFpdb's.
_BETFAIR_HEADER = re.compile(r"^\ufeff?Betfair\s(?:Hand|Tournament)\s\#\d+", re.MULTILINE)

# Path patterns for skin detection
POKERSTARS_PATH_PATTERNS = [
    # Betfair's client writes under %LOCALAPPDATA%\Betfair.UK\HandHistory and
    # \TournSummary. Its own headers name it (_BETFAIR_HEADER, #854); the
    # folder files the PokerStars-headed files kept there (#733). Matched as a
    # whole folder name: a screen name or Windows user containing "Betfair" is
    # not the client.
    ("/betfair.uk/", "PokerStars on Betfair"),
    # The UK client wrote under %LOCALAPPDATA%\PokerStars.UK\HandHistory and
    # \TournSummary. Its histories name no skin, so only that folder tells them
    # from PokerStars.COM's (#889). Matched as a whole folder name, and never
    # "pokerstarsuk": no client is known to have used that spelling.
    ("/pokerstars.uk/", "PokerStars.UK"),
    # The Romanian client (#990), matched as a whole folder name like the UK one:
    # its histories name no skin, so the folder is what tells them from .COM's.
    ("/pokerstars.ro/", "PokerStars.RO"),
    ("pokerstars.fr", "PokerStars.FR"),
    ("pokerstars.it", "PokerStars.IT"),
    ("pokerstars.es", "PokerStars.ES"),
    ("pokerstars.pt", "PokerStars.PT"),
    ("pokerstars.eu", "PokerStars.EU"),
    ("pokerstars.de", "PokerStars.DE"),
    ("pokerstars.com", "PokerStars.COM"),
    ("pokerstarsfr", "PokerStars.FR"),
    ("pokerstarsit", "PokerStars.IT"),
    ("pokerstarses", "PokerStars.ES"),
    ("pokerstarspt", "PokerStars.PT"),
    ("pokerstarseu", "PokerStars.EU"),
    ("pokerstarsde", "PokerStars.DE"),
    ("pokerstarscom", "PokerStars.COM"),
]

# Hero name suffixes for skin detection
POKERSTARS_HERO_SUFFIXES = [
    (".fr", "_fr", "PokerStars.FR"),
    (".it", "_it", "PokerStars.IT"),
    (".es", "_es", "PokerStars.ES"),
    (".pt", "_pt", "PokerStars.PT"),
    (".eu", "_eu", "PokerStars.EU"),
    (".de", "_de", "PokerStars.DE"),
    (".com", "_com", "PokerStars.COM"),
]

# Regex patterns for parsing poker hand phases
PREFLOP_PATTERN = (
    r"\*\*\* HOLE CARDS \*\*\*(?P<PREFLOP>(.+(?P<FLOPET>\[\S\S\]))?" r".+(?=\*\*\* (FIRST\s)?FLOP \*\*\*)|.+)"
)
FLOP_PATTERN = (
    r"(\*\*\* FLOP \*\*\*(?P<FLOP> (\[\S\S\] )?\[(\S\S ?)?\S\S \S\S\]" r".+(?=\*\*\* (FIRST\s)?TURN \*\*\*)|.+))?"
)
TURN_PATTERN = r"(\*\*\* TURN \*\*\* \[\S\S \S\S \S\S] (?P<TURN>\[\S\S\]" r".+(?=\*\*\* (FIRST\s)?RIVER \*\*\*)|.+))?"
RIVER_PATTERN = r"(\*\*\* RIVER \*\*\* \[\S\S \S\S \S\S \S\S] (?P<RIVER>\[\S\S\].+))?"
FIRST_FLOP_PATTERN = (
    r"(\*\*\* FIRST FLOP \*\*\*(?P<FLOP1> (\[\S\S\] )?\[(\S\S ?)?\S\S \S\S\]" r".+(?=\*\*\* FIRST TURN \*\*\*)|.+))?"
)
FIRST_TURN_PATTERN = (
    r"(\*\*\* FIRST TURN \*\*\* \[\S\S \S\S \S\S] (?P<TURN1>\[\S\S\]" r".+(?=\*\*\* FIRST RIVER \*\*\*)|.+))?"
)
FIRST_RIVER_PATTERN = (
    r"(\*\*\* FIRST RIVER \*\*\* \[\S\S \S\S \S\S \S\S] (?P<RIVER1>\[\S\S\]"
    r".+?(?=\*\*\* SECOND (FLOP|TURN|RIVER) \*\*\*)|.+))?"
)
SECOND_FLOP_PATTERN = (
    r"(\*\*\* SECOND FLOP \*\*\*(?P<FLOP2> (\[\S\S\] )?\[\S\S ?\S\S \S\S\]" r".+(?=\*\*\* SECOND TURN \*\*\*)|.+))?"
)
SECOND_TURN_PATTERN = (
    r"(\*\*\* SECOND TURN \*\*\* \[\S\S \S\S \S\S] (?P<TURN2>\[\S\S\]" r".+(?=\*\*\* SECOND RIVER \*\*\*)|.+))?"
)
SECOND_RIVER_PATTERN = r"(\*\*\* SECOND RIVER \*\*\* \[\S\S \S\S \S\S \S\S] (?P<RIVER2>\[\S\S\].+))?"

# Run-it-twice patterns for split pots
RIT_PREFLOP_PATTERN = r"\*\*\* HOLE CARDS \*\*\*(?P<PREFLOP>.+(?=\*\*\* FIRST\sFLOP \*\*\*)|.+)"
RIT_FIRST_FLOP_PATTERN = (
    r"(\*\*\* FIRST FLOP \*\*\* (?P<FLOP1>\[(\S\S ?)?\S\S \S\S\]" r".+(?=\*\*\* SECOND\sFLOP \*\*\*)|.+))?"
)
RIT_SECOND_FLOP_PATTERN = (
    r"(\*\*\* SECOND FLOP \*\*\* (?P<FLOP2>\[(\S\S ?)?\S\S \S\S\]" r".+(?=\*\*\* FIRST\sTURN \*\*\*)|.+))?"
)
RIT_FIRST_TURN_PATTERN = (
    r"(\*\*\* FIRST TURN \*\*\* \[\S\S \S\S \S\S] (?P<TURN1>\[\S\S\]" r".+(?=\*\*\* SECOND TURN \*\*\*)|.+))?"
)
RIT_SECOND_TURN_PATTERN = (
    r"(\*\*\* SECOND TURN \*\*\* \[\S\S \S\S \S\S] (?P<TURN2>\[\S\S\]" r".+(?=\*\*\* FIRST RIVER \*\*\*)|.+))?"
)
RIT_FIRST_RIVER_PATTERN = (
    r"(\*\*\* FIRST RIVER \*\*\* \[\S\S \S\S \S\S \S\S] (?P<RIVER1>\[\S\S\]" r".+?(?=\*\*\* SECOND RIVER \*\*\*)|.+))?"
)
RIT_SECOND_RIVER_PATTERN = r"(\*\*\* SECOND RIVER \*\*\* \[\S\S \S\S \S\S \S\S] (?P<RIVER2>\[\S\S\].+))?"


class PokerStars(HandHistoryConverter):
    _evenbet_room = None
    _evenbet_generic = False
    """PokerStars hand history converter.

    Converts PokerStars hand history text files into FPDB database format.
    Supports multiple PokerStars skins and automatic skin detection based on
    file paths, content patterns, and hero names.

    Attributes:
        sitename: Name of the poker site
        filetype: Type of input files (text)
        codepage: Supported character encodings
        siteId: Numeric site identifier (overridden by skin detection)
        sym: Currency symbol mappings
        substitutions: Regex substitution patterns
        Lim_Blinds: Blind level mappings
    """

    # Class Variables

    sitename = "PokerStars"
    compiledPlayers: set[str] = set()
    hand_provenance: HandProvenance | None = None
    filetype = "text"
    codepage = ("utf8", "cp1252", "ISO-8859-1")
    site_id = 32  # Default to PokerStars.COM, will be overridden by detectPokerStarsSkin
    sym: ClassVar[dict[str, str]] = {
        "USD": r"\$",
        "CAD": r"\$",
        "T$": "",
        "EUR": "\xe2\x82\xac",
        "GBP": r"\£",
        "play": "",
        "INR": r"\₹",
        "CNY": r"\¥",
    }  # ADD Euro, Sterling, etc HERE
    substitutions: ClassVar[dict[str, str]] = {
        "LEGAL_ISO": "USD|EUR|GBP|CAD|FPP|SC|INR|CNY|COP|RSD",  # legal ISO currency codes
        "LS": r"\$|\xe2\x82\xac|\u20ac|\£|\u20b9|\¥|Rs\.\s|РСД|",  # legal currency symbols - Euro(cp1252, utf-8)
        "PLYR": r"[ \t]*(?P<PNAME>.+?)",
        "CUR": r"(\$|\xe2\x82\xac|\u20ac||\£|\u20b9|\¥|Rs\.\s|РСД|)",
        "LSC": r"\$\xe2\x82\xac\u20ac\£\u20b9\¥Rs\.РСД",
        "BRKTS": (
            r"(\(button\) |\(small blind\) |\(big blind\) |\(button blind\) |"
            r"\(button\) \(small blind\) |\(small blind\) \(button\) |"
            r"\(big blind\) \(button\) |\(small blind/button\) |"
            r"\(button\) \(big blind\) )?"
        ),
    }

    # translations from captured groups to fpdb info strings
    lim_blinds: ClassVar[dict[str, tuple[str, str]]] = {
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
        "NO LIMIT": "nl",
        "Pot Limit": "pl",
        "POT LIMIT": "pl",
        "Fixed Limit": "fl",
        "Limit": "fl",
        "LIMIT": "fl",
        "Pot Limit Pre-Flop, No Limit Post-Flop": "pn",
    }
    games: ClassVar[dict[str, tuple[str, str]]] = {  # base, category
        "Hold'em": ("hold", "holdem"),
        "HOLD'EM": ("hold", "holdem"),
        "6+ Hold'em": ("hold", "6_holdem"),
        "Omaha": ("hold", "omahahi"),
        "Fusion": ("hold", "fusion"),
        "OMAHA": ("hold", "omahahi"),
        "Omaha Hi/Lo": ("hold", "omahahilo"),
        "OMAHA HI/LO": ("hold", "omahahilo"),
        "5 Card Omaha": ("hold", "5_omahahi"),
        "5-Card Omaha High": ("hold", "5_omahahi"),
        "Omaha 5 Cards": ("hold", "5_omahahi"),
        "5 Card Omaha Hi/Lo": ("hold", "5_omaha8"),
        "6 Card Omaha": ("hold", "6_omahahi"),
        "6 Card Omaha Hi/Lo": ("hold", "6_omaha8"),
        "Omaha 6 Cards": ("hold", "6_omahahi"),
        "Courchevel": ("hold", "cour_hi"),
        "Courchevel Hi/Lo": ("hold", "cour_hilo"),
        "Razz": ("stud", "razz"),
        "RAZZ": ("stud", "razz"),
        "7 Card Stud": ("stud", "studhi"),
        "7 CARD STUD": ("stud", "studhi"),
        "7 Card Stud Hi/Lo": ("stud", "studhilo"),
        "7 CARD STUD HI/LO": ("stud", "studhilo"),
        "7 Card Stud Hi / Lo": ("stud", "studhilo"),
        "7 CARD STUD HI / LO": ("stud", "studhilo"),
        "Badugi": ("draw", "badugi"),
        "A-5 Triple Draw": ("draw", "a5_3draw"),
        "A-5 Single Draw": ("draw", "a5_1draw"),
        "Triple Draw 2-7 Lowball": ("draw", "27_3draw"),
        "Single Draw 2-7 Lowball": ("draw", "27_1draw"),
        "5 Card Draw": ("draw", "fivedraw"),
    }
    mixes: ClassVar[dict[str, str]] = {
        "HORSE": "horse",
        "8-Game": "8game",
        "8-GAME": "8game",
        "HOSE": "hose",
        "Mixed PLH/PLO": "plh_plo",
        "Mixed NLH/PLO": "nlh_plo",
        "Mixed Omaha H/L": "plo_lo",
        "Mixed Hold'em": "mholdem",
        "Mixed Omaha": "momaha",
        "Triple Stud": "3stud",
    }  # Legal mixed games
    currencies: ClassVar[dict[str, str]] = {
        "€": "EUR",
        "$": "USD",
        "": "T$",
        "£": "GBP",
        "¥": "CNY",
        "₹": "INR",
        "Rs. ": "INR",
        "РСД": "RSD",
    }

    @staticmethod
    def _normalize_game_header(text: str) -> str:
        """Normalize cosmetic separators on the header line only.

        PokerStars can write both ``$2.50 / $5`` and ``Hi / Lo``. Applying
        these substitutions to the complete hand history can corrupt player
        or table names containing the same text, so leave all later lines
        byte-for-byte unchanged.
        """
        if not isinstance(text, str):
            raise TypeError("PokerStars hand text must be a string")
        head, separator, tail = text.partition("\n")
        currency = r"(?:\$|€|£|¥|₹|Rs\.\s)?"
        if bomb := _clubgg_bomb_header(head):
            head = (
                f"{bomb['prefix']}{bomb['game']} ({bomb['c']}ante {bomb['ante']}, "
                f"{bomb['sb']}/{bomb['c']}{bomb['bb']} {bomb['iso']})" + head[bomb.end():]
            )
        if head.startswith("ClubGG Hand #"):
            # ClubGG puts the ante after the blinds. Convert the header to
            # the shared parser's ante-before-blinds representation.
            def club_cash_stakes(match):
                if {"¥": "CNY", "$": "USD", "€": "EUR", "£": "GBP"}[match["c"]] != match["iso"]:
                    return match[0]
                return f"({match['c']}ante {match['a']}, {match['sb']}/{match['c']}{match['bb']} {match['iso']})"

            head = re.sub(
                r"\((?P<c>[¥$€£])(?P<sb>[\d.]+)/(?P=c)(?P<bb>[\d.]+)"
                r" - Ante (?P=c)(?P<a>[\d.]+) (?P<iso>CNY|USD|EUR|GBP)\)",
                club_cash_stakes,
                head,
            )
        if re.match(rf"^{PokerStars._room_header} Hand #", head):
            # Some skins print Level without a level number.
            head = re.sub(
                r" - Level\s+\((?P<sb>[\d.]+)/(?P<bb>[\d.]+) - Ante (?P<a>[\d.]+)\)",
                r" (ante \g<a>, \g<sb>/\g<bb>)",
                head,
            )
            head = re.sub(r" - Level\s+(?=\([\d.]+/[\d.]+\))", " ", head)
            # Grouping separators in the blind amounts are not decimals.
            head = re.sub(
                r"\((?P<stakes>[$€£¥]?[\d,]+(?:\.\d+)?/[$€£¥]?[\d,]+(?:\.\d+)?)"
                r"(?P<suffix> (?:USD|EUR|GBP|CNY|COP))?\)",
                lambda m: "(" + re.sub(r"(?<=\d),(?=\d{3}(?:\D|$))", "", m["stakes"]) + (m["suffix"] or "") + ")",
                head,
            )
        head = re.sub(rf"(?<=\d)\s*/\s*(?={currency}\d)", "/", head)
        # Some exports label Chinese yuan as RMB instead of the ISO code CNY.
        head = re.sub(r"\bRMB(?=\))", "CNY", head)
        # The game regex accepts distinct title-case and uppercase labels.
        head = re.sub(r"(Hi)\s*/\s*(Lo)", r"\1/\2", head, flags=re.IGNORECASE)
        return head + (separator + tail if separator else "")

    # Static regexes
    re_game_info = re.compile(
        """
          (?P<SITE>PokerStars|POKERSTARS|Betfair|888Poker|Hive\\sPoker|Full\\sTilt|PokerMaster|Run\\sIt\\sOnce\\sPoker|BetOnline|(?i:PokerBros|ClubGG|PPPoker|Pokerrr[ ]?2|RedDragon)|MPLPoker|SupremaPoker|1WinPoker|BetPlay|PokerPlanets|StockPoker|Weplay)(?P<TITLE>\\sGame|\\sHand|\\sHome\\sGame|\\sHome\\sGame\\sHand|Game|\\s(Zoom|Rush)\\sHand|\\sGAME|\\s\\#\\sVersion:)\\s\\#?(?P<HID>[0-9]+):?\\s+
          (\\{{.*\\}}\\s+)?((?P<TOUR>((Zoom|Rush)\\s)?(Tournament|TOURNAMENT))\\s\\#                # tournament info
          (?P<TOURNO>\\d+),\\s(Table\\s\\#(?P<HIVETABLE>\\d+),\\s)?
          # here's how I plan to use LS
          (?P<BUYIN>(?P<BIAMT>[{LS}\\d\\.]+)?\\+?(?P<BIRAKE>[{LS}\\d\\.]+)?\\+?(?P<BOUNTY>[{LS}\\d\\.]+)?\\s?(?P<TOUR_ISO>{LEGAL_ISO})?|Freeroll|)(\\s+)?(-\\s)?
          (\\s.+?,)?
          )?
          # close paren of tournament info
          (?P<MIXED>HORSE|8\\-Game|8\\-GAME|HOSE|Mixed\\sOmaha\\sH/L|Mixed\\sHold\'em|Mixed\\sPLH/PLO|Mixed\\sNLH/PLO|Mixed\\sOmaha|Triple\\sStud)?\\s?\\(?
          (?P<SPLIT>Split)?\\s?
          (?P<GAME>Hold\'em|HOLD\'EM|Hold\'em|6\\+\\sHold\'em|Razz|RAZZ|Fusion|7\\sCard\\sStud|7\\sCARD\\sSTUD|7\\sCard\\sStud\\sHi/Lo|7\\sCARD\\sSTUD\\sHI/LO|Omaha|OMAHA|Omaha\\sHi/Lo|OMAHA\\sHI/LO|Badugi|A-5[ ]Triple[ ]Draw|A-5[ ]Single[ ]Draw|Triple\\sDraw\\s2\\-7\\sLowball|Single\\sDraw\\s2\\-7\\sLowball|5\\sCard\\sDraw|5\\-Card\\sOmaha\\sHigh|(5|6)\\sCard\\sOmaha(\\sHi/Lo)?|Omaha\\s(5|6)\\sCards|Courchevel(\\sHi/Lo)?)\\s
          (?P<LIMIT>No\\sLimit|NO\\sLIMIT|Fixed\\sLimit|Limit|LIMIT|Pot\\sLimit|POT\\sLIMIT|Pot\\sLimit\\sPre\\-Flop,\\sNo\\sLimit\\sPost\\-Flop)\\)?,?\\s
          (-\\s)?
          (?P<SHOOTOUT>Match.*,\\s)?
          ((Level|LEVEL)\\s(?P<LEVEL>[IVXLC\\d]+)\\s)?
          \\(?                            # open paren of the stakes
          (?P<CURRENCY>{LS}|)?
          (ante\\s[.0-9]+,\\s)?
          ((?P<SB>[.0-9]+)/({LS})?(?P<BB>[.0-9]+)|Button\\sBlind\\s(?P<CURRENCY1>{LS}|)(?P<BUB>[.0-9]+)\\s\\-\\sAnte\\s({LS})?[.0-9]+\\s)
          (?P<CAP>\\s-\\s[{LS}]?(?P<CAPAMT>[.0-9]+)\\sCap\\s-\\s)?        # Optional Cap part
          \\s?(?P<ISO>{LEGAL_ISO})?
          \\)                        # close paren of the stakes
          (?P<BLAH2>\\s\\[(ADM|AAMS)\\sID:\\s[A-Z0-9]+\\])?         # AAMS/ADM ID: in .it HH's
          \\s-\\s
          (?P<DATETIME>.*$)
        """.format(**substitutions),
        re.MULTILINE | re.VERBOSE,
    )

    re_player_info = re.compile(
        r"""
          \s?Seat\s(?P<SEAT>[0-9]+):\s
          (?P<PNAME>.*)\s
          \(({LS})?(?P<CASH>[,.0-9]+)\sin\schips
          (,\s({LS})?(?P<BOUNTY>[,.0-9]+)\sbounty)?
          \)
          (?P<SITOUT>\sis\ssitting\sout)?""".format(**substitutions),
        re.MULTILINE | re.VERBOSE,
    )

    re_hand_info = re.compile(
        """
          \\s?Table\\s(ID\\s)?\'(?P<TABLE>.+?)\'(\\(\\d+\\))?\\s
          ((?P<MAX>\\d+)-[Mm]ax\\s)?
          (?P<PLAY>\\(Play\\sMoney\\)\\s)?
          (\\(Real\\sMoney\\)\\s)?
          (Seat\\s\\#(?P<BUTTON>\\d+)\\sis\\sthe\\sbutton)?""",
        re.MULTILINE | re.VERBOSE,
    )

    _room_header = (
        r"(?:PokerStars|POKERSTARS|Betfair|888Poker|Hive\sPoker|Full\sTilt|PokerMaster|Run\sIt\sOnce\sPoker|BetOnline|(?i:PokerBros|ClubGG|PPPoker|Pokerrr[ ]?2|RedDragon)|MPLPoker|SupremaPoker|1WinPoker|BetPlay|PokerPlanets|StockPoker|Weplay)"
    )
    _hand_header = r"(?:\sGame|\sHand|\sHome\sGame|\sHome\sGame\sHand|Game|\s(?:Zoom|Rush)\sHand|\sGAME)\s\#\d+:"
    # Keep the existing capture groups used by room identification callers.
    re_identify = re.compile(
        rf"({_room_header})(\sGame|\sHand|\sHome\sGame|\sHome\sGame\sHand|Game|\s(Zoom|Rush)\sHand|\sGAME)\s\#\d+:"
    )
    # Blank lines can occur inside an exported hand. Split at the next
    # recognized header instead of treating every blank line as a boundary.
    # An unrecognized room can still delimit a hand. Keep it separate so it
    # cannot damage or lend evidence to the preceding recognized hand.
    _unknown_hand_header = (
        r"[A-Za-z][A-Za-z0-9_]{0,40}(?:[ \t]+[A-Za-z0-9_]{1,41}){0,3}"
        r"[ \t]+(?:Hand|Game|GAME|Home[ \t]+Game(?:[ \t]+Hand)?|(?:Zoom|Rush)[ \t]+Hand) #\d+:"
    )
    # Unknown room headers must also delimit hands. Parsing still requires
    # supported provenance, so an unknown hand is rejected independently.
    # Bound the room name and anchor at the start of a line to avoid splitting
    # on ordinary action text containing a hand number.
    # An unknown room needs a dated header. Player names can themselves end
    # in "Hand #123", followed by an ordinary action and a colon.
    _unknown_header = rf"[A-Za-z0-9][A-Za-z0-9 ._+\-]{{0,80}}?{_hand_header}(?=[^\r\n]*\b\d{{4}}[/.-]\d{{2}}[/.-]\d{{2}}\b)"
    _boundary_header = rf"(?:{_room_header}{_hand_header}|{_unknown_header})"
    re_split_hands = re.compile(rf"\n(?=[ \t]*{_boundary_header})")
    re_hand_boundary = re.compile(rf"^[ \t]*(?={_boundary_header})", re.MULTILINE)
    re_tail_split_hands = re.compile("(\n\n\n+)")
    re_button = re.compile(r"Seat #(?P<BUTTON>\d+) is the button", re.MULTILINE)
    re_board = re.compile(r"\[(?P<CARDS>.+)\]")
    re_board2 = re.compile(r"\[(?P<C1>\S\S)\] \[(\S\S)?(?P<C2>\S\S) (?P<C3>\S\S)\]")
    # Final board listed in the SUMMARY, used to recover a community card that
    # PokerStars occasionally omits on the street line (e.g. "*** TURN *** [...] []").
    re_board_summary = re.compile(r"^Board \[(?P<CARDS>[^\]]+)\]", re.MULTILINE)
    re_date_time1 = re.compile(
        r"""(?P<Y>[0-9]{4})\/(?P<M>[0-9]{2})\/(?P<D>[0-9]{2})[\- ]+(?P<H>[0-9]+):(?P<MIN>[0-9]+):(?P<S>[0-9]+)""",
        re.MULTILINE,
    )
    re_date_time2 = re.compile(
        r"""(?P<Y>[0-9]{4})\/(?P<M>[0-9]{2})\/(?P<D>[0-9]{2})[\- ]+(?P<H>[0-9]+):(?P<MIN>[0-9]+)""",
        re.MULTILINE,
    )
    # revised re including timezone (not currently used)

    # These used to be compiled per player, but regression tests say
    # we don't have to, and it makes life faster.
    re_post_sb = re.compile(
        r"{PLYR}: posts small blind {CUR}(?P<SB>[,.0-9]+)".format(**substitutions),
        re.MULTILINE,
    )
    re_post_bb = re.compile(
        r"{PLYR}: posts big blind {CUR}(?P<BB>[,.0-9]+)".format(**substitutions),
        re.MULTILINE,
    )
    re_post_bub = re.compile(
        r"{PLYR}: posts button blind {CUR}(?P<BUB>[,.0-9]+)".format(**substitutions),
        re.MULTILINE,
    )
    re_antes = re.compile(
        r"{PLYR}: posts the ante {CUR}(?P<ANTE>[,.0-9]+)".format(**substitutions),
        re.MULTILINE,
    )
    re_bring_in = re.compile(
        r"{PLYR}: brings[- ]in( low|) for {CUR}(?P<BRINGIN>[,.0-9]+)".format(**substitutions),
        re.MULTILINE,
    )
    re_post_both = re.compile(
        r"{PLYR}: posts small \& big blinds {CUR}(?P<SBBB>[,.0-9]+)".format(**substitutions),
        re.MULTILINE,
    )
    re_post_straddle = re.compile(
        r"{PLYR}: posts straddle {CUR}(?P<STRADDLE>[,.0-9]+)".format(**substitutions),
        re.MULTILINE,
    )
    try:
        re_action = re.compile(
            r"""{PLYR}:(?P<ATYPE>\sbets|\schecks|\sraises|\scalls|\sfolds|\sdiscards|\sstands\spat)(\s{CUR}(?P<BET>[,.\d]+))?(\sto\s{CUR}(?P<BETTO>[,.\d]+))?\s*(and\sis\sall.in)?(and\shas\sreached\sthe\s[{LSC}\d\.,]+\scap)?(\son|\scards?)?(\s\(disconnect\))?(\s\[(?P<CARDS>.+?)\])?\s*$""".format(
                **substitutions,
            ),
            re.MULTILINE | re.VERBOSE,
        )
    except re.error:
        log.exception("Error compiling re_action")

    re_showdown_action = re.compile(
        r"{}: (shows|mucks|mucked|showed) \[(?P<CARDS>.*)\]".format(substitutions["PLYR"]),
        re.MULTILINE,
    )
    re_sits_out = re.compile("{} sits out".format(substitutions["PLYR"]), re.MULTILINE)
    re_collect_pot = re.compile(
        r"Seat (?P<SEAT>[0-9]+): {PLYR} {BRKTS}"
        r"(collected|showed \[.*\] and (won|collected)) "
        r"\(?{CUR}(?P<POT>[,.\d]+)\)?(, mucked| with.*|)".format(
            **substitutions,
        ),
        re.MULTILINE,
    )
    # Vinsand88 cashed out the hand for $2.19 | Cash Out Fee $0.02
    re_collect_pot2 = re.compile(
        r"{PLYR} collected {CUR}(?P<POT>[,.\d]+)".format(**substitutions),
        re.MULTILINE,
    )
    re_collect_pot3 = re.compile(
        r"{PLYR} cashed out the hand for {CUR}(?P<POT>[,.\d]+)(?: \| Cash Out Fee {CUR}(?P<FEE>[,.\d]+))?[ \t\r]*$".format(
            **substitutions
        ),
        re.MULTILINE,
    )
    re_cashed_out = re.compile(r"cashed\sout\sthe\shand")
    re_winning_rank_one = re.compile(
        r"{PLYR} wins the tournament and receives {CUR}(?P<AMT>[,\.0-9]+) - congratulations!$".format(**substitutions),
        re.MULTILINE,
    )
    re_winning_rank_other = re.compile(
        r"{PLYR} finished the tournament in (?P<RANK>[0-9]+)(st|nd|rd|th) place "
        r"and received {CUR}(?P<AMT>[,.0-9]+)\.$".format(
            **substitutions,
        ),
        re.MULTILINE,
    )
    re_rank_other = re.compile(
        r"{PLYR} finished the tournament in (?P<RANK>[0-9]+)(st|nd|rd|th) place$".format(**substitutions),
        re.MULTILINE,
    )
    re_cancelled = re.compile(r"Hand\scancelled", re.MULTILINE)
    re_uncalled = re.compile(
        r"Uncalled bet \({CUR}(?P<BET>[,.\d]+)\) returned to {PLYR}$".format(**substitutions),
        re.MULTILINE,
    )
    re_empty_card = re.compile(r"\[\]", re.MULTILINE)
    # APTEM-89 wins the $0.27 bounty for eliminating Hero
    # ChazDazzle wins the 22000 bounty for eliminating berkovich609
    # JKuzja, vecenta split the $50 bounty for eliminating ODYSSES
    re_bounty = re.compile(
        r"{PLYR} (?P<SPLIT>split|wins) the {CUR}(?P<AMT>[,\.0-9]+) bounty for eliminating (?P<ELIMINATED>.+?)$".format(
            **substitutions,
        ),
        re.MULTILINE,
    )
    # Amsterdam71 wins $19.90 for eliminating MuKoJla and their own bounty increases by $19.89 to $155.32
    # Amsterdam71 wins $4.60 for splitting the elimination of Frimble11 and their own bounty
    # increases by $4.59 to $41.32
    # Amsterdam71 wins the tournament and receives $230.36 - congratulations!
    re_progressive = re.compile(
        r"""
                        {PLYR}\swins\s{CUR}(?P<AMT>[,\.0-9]+)\s
                        for\s(splitting\sthe\selimination\sof|eliminating)\s(?P<ELIMINATED>.+?)\s
                        and\stheir\sown\sbounty\sincreases\sby\s{CUR}(?P<INCREASE>[\.0-9]+)\sto\s{CUR}(?P<ENDAMT>[\.0-9]+)$""".format(
            **substitutions,
        ),
        re.MULTILINE | re.VERBOSE,
    )
    re_rake = re.compile(
        r"""
                        Total\spot\s{CUR}(?P<POT>[,\.0-9]+)(.+?)?\s\|\sRake\s{CUR}(?P<RAKE>[,\.0-9]+)""".format(
            **substitutions,
        ),
        re.MULTILINE | re.VERBOSE,
    )

    re_stp = re.compile(
        r"""
                        STP\sadded:\s{CUR}(?P<AMOUNT>[,\.0-9]+)""".format(**substitutions),
        re.MULTILINE | re.VERBOSE,
    )

    # Regex patterns to detect the different PokerStars skins
    re_pokerstars_fr = re.compile(r"PokerStars\.fr", re.IGNORECASE)
    re_pokerstars_it = re.compile(r"PokerStars\.it", re.IGNORECASE)
    re_pokerstars_es = re.compile(r"PokerStars\.es", re.IGNORECASE)
    re_pokerstars_pt = re.compile(r"PokerStars\.pt", re.IGNORECASE)
    re_pokerstars_eu = re.compile(r"PokerStars\.eu", re.IGNORECASE)
    re_pokerstars_de = re.compile(r"PokerStars\.de", re.IGNORECASE)
    re_pokerstars_com = re.compile(r"PokerStars\.com", re.IGNORECASE)

    def loadHeroMappings(self) -> dict[str, str]:
        """Loads hero-to-skin mappings from configuration file.

        Reads the 'pokerstars_skin_mapping.conf' file and returns a dictionary mapping hero names to PokerStars skin names.

        Returns:
            dict[str, str]: Mapping of hero names (lowercase) to skin names.
        """
        import configparser

        mappings = {}
        config_file = Path(__file__).parent / "pokerstars_skin_mapping.conf"

        if config_file.exists():
            config = configparser.ConfigParser()
            try:
                config.read(config_file)
                if "hero_mapping" in config:
                    for hero, skin in config["hero_mapping"].items():
                        mappings[hero.lower()] = skin
            except (FileNotFoundError, KeyError, ValueError) as e:
                log.warning("Error loading mapping file: %s", e)

        return mappings

    def _detectSkinByHero(self, hand_text: str) -> tuple[str, int] | None:
        """Detects PokerStars skin using hero name mapping.

        Checks the hand text for the hero name and returns the corresponding skin and site ID if a mapping exists.

        Args:
            hand_text (str): The hand history text to search for the hero name.

        Returns:
            tuple[str, int] | None: The skin name and site ID if found, otherwise None.
        """
        hero_match = re.search(r"Dealt to ([^\[]+)", hand_text[:500])
        if not hero_match:
            return None

        hero_name = hero_match[1].strip()

        # Load mappings if not already done
        if not hasattr(self, "_hero_mappings"):
            self._hero_mappings = self.loadHeroMappings()

        # Check whether the hero has a mapping
        hero_lower = hero_name.lower()
        if hero_lower in self._hero_mappings:
            skin = self._hero_mappings[hero_lower]
            if skin in POKERSTARS_SKIN_IDS:
                return skin, POKERSTARS_SKIN_IDS[skin]
        return None

    def _detectSkinByPath(self, file_path: str) -> tuple[str, int] | None:
        """Detects PokerStars skin using the file path.

        Searches the file path for known patterns to identify the PokerStars skin and its site ID.

        Args:
            file_path (str): The file path to check for skin patterns.

        Returns:
            tuple[str, int] | None: The skin name and site ID if found, otherwise None.
        """
        # Normalise the path for comparison
        path_lower = file_path.lower().replace("\\", "/")

        # Search for typical path patterns for each skin
        try:
            return next(
                (skin_name, POKERSTARS_SKIN_IDS[skin_name])
                for pattern, skin_name in POKERSTARS_PATH_PATTERNS
                if pattern in path_lower
            )
        except StopIteration:
            return None

    def detectPokerStarsSkin(self, hand_text: str, file_path: str | None = None) -> tuple[str, int]:
        """Detects the PokerStars skin and site ID from hand text and file path.

        Determines the PokerStars skin by checking hero mappings, file path patterns, and hand text content.

        Args:
            hand_text (str): The hand history text to analyze.
            file_path (str | None): The file path to check for skin patterns.

        Returns:
            tuple[str, int]: The detected skin name and site ID.
        """
        # Betfair's client names itself in every header: nothing can override that.
        if _BETFAIR_HEADER.search(hand_text[:2000]):
            return "PokerStars on Betfair", SITE_POKERSTARS_BETFAIR

        # Then, check whether the hero has a mapping configured
        if (hero_result := self._detectSkinByHero(hand_text)) and self._skinWasOpen(hero_result[0], hand_text):
            return hero_result

        # Then the folder the user configured for a skin with no known folder
        if (
            file_path
            and (configured := self._detectSkinByConfiguredPath(file_path))
            and self._skinWasOpen(configured[0], hand_text)
        ):
            return configured

        # Then try to detect the path
        if (
            file_path
            and (path_result := self._detectSkinByPath(file_path))
            and self._skinWasOpen(path_result[0], hand_text)
        ):
            # The folder's name points to a room the user has not enabled, while
            # the file lies in the folder they configured for one they have:
            # that room is where they look for the hand (#990).
            if (
                path_result[0] in POKERSTARS_FOLDER_SKINS_YIELDING_TO_CONFIG
                and (owner := self._detectEnabledSkinByConfiguredPath(file_path, path_result[0]))
                and self._skinWasOpen(owner[0], hand_text)
            ):
                return owner
            return path_result

        # Finally, analyze content
        return self._detectSkinByContent(hand_text)

    def _detectSkinByConfiguredPath(self, file_path: str) -> tuple[str, int] | None:
        """The skin whose configured HH or TS folder holds ``file_path``, for skins filed that way.

        Only :data:`POKERSTARS_CONFIGURED_PATH_SKINS` are looked up: their client
        folder is not known, so the user's configuration is the only place it is
        named. The folder must hold the file, not merely share a prefix with
        its path. The most specific configured folder wins.
        """
        return self._skinOwningFolder(file_path, POKERSTARS_CONFIGURED_PATH_SKINS)

    def _detectEnabledSkinByConfiguredPath(self, file_path: str, folder_skin: str) -> tuple[str, int] | None:
        """The enabled skin whose configured folder holds ``file_path``, when ``folder_skin`` is not enabled.

        ``folder_skin`` is the room the folder's name points to. It keeps the
        file whenever the user enabled it, or when no enabled room claims the
        folder: this only settles a folder the user gave to another room.
        """
        supported = getattr(getattr(self, "config", None), "supported_sites", None) or {}
        named = supported.get(folder_skin)
        if named is not None and getattr(named, "enabled", False):
            return None
        return self._skinOwningFolder(
            file_path,
            tuple(name for name in POKERSTARS_SKIN_IDS if name != folder_skin),
            enabled_only=True,
        )

    def _skinOwningFolder(
        self,
        file_path: str,
        skin_names: tuple[str, ...],
        *,
        enabled_only: bool = False,
    ) -> tuple[str, int] | None:
        """The skin among ``skin_names`` whose configured HH or TS folder holds ``file_path``.

        The folder must hold the file, not merely share a prefix with its path.
        The most specific configured folder wins.
        """
        supported = getattr(getattr(self, "config", None), "supported_sites", None) or {}
        norm_path = os.path.normcase(os.path.abspath(file_path))
        best: tuple[int, str] | None = None
        for skin_name in skin_names:
            site = supported.get(skin_name)
            if site is None or (enabled_only and not getattr(site, "enabled", False)):
                continue
            for cfg_path in (getattr(site, "HH_path", ""), getattr(site, "TS_path", "")):
                if not cfg_path or not str(cfg_path).strip():
                    continue
                folder = os.path.normcase(os.path.abspath(os.path.expanduser(str(cfg_path))))
                if norm_path.startswith(folder.rstrip(os.sep) + os.sep) and (best is None or len(folder) > best[0]):
                    best = (len(folder), skin_name)
        if best is None:
            return None
        return best[1], POKERSTARS_SKIN_IDS[best[1]]

    @staticmethod
    def _skinWasOpen(skin_name: str, hand_text: str) -> bool:
        """Whether ``skin_name``'s client could have dealt the hand in ``hand_text``.

        A skin with a first day or a last day can say no. A hand whose every
        header date is before a skin's first day, or after its last day, comes
        from somewhere else (for the UK client, PokerStars on Betfair). The
        latest date counts against a first day and the earliest against a last
        day, so a hand dealt across midnight in one of the header's two zones is
        not turned away. A hand with no readable date is given the benefit of
        the doubt: its folder or hero mapping is all there is to go on.
        """
        first_day = POKERSTARS_SKIN_FIRST_DAYS.get(skin_name)
        last_day = POKERSTARS_RETIRED_SKINS.get(skin_name)
        if first_day is None and last_day is None:
            return True
        dates = []
        for match in _HEADER_DATE.finditer(hand_text[:2000]):
            with contextlib.suppress(ValueError):
                dates.append(datetime.date(int(match["Y"]), int(match["M"]), int(match["D"])))
        if not dates:
            return True
        if first_day is not None and max(dates) < first_day:
            log.warning(
                "Hand dated %s is before %s opened on %s: not filed under it",
                max(dates).isoformat(),
                skin_name,
                first_day.isoformat(),
            )
            return False
        if last_day is not None and min(dates) > last_day:
            log.warning(
                "Hand dated %s is after %s closed on %s: not filed under it",
                min(dates).isoformat(),
                skin_name,
                last_day.isoformat(),
            )
            return False
        return True

    def _detectSkinByContent(self, hand_text: str) -> tuple[str, int]:
        """Detects PokerStars skin using hand text content.

        Analyzes the hand text for country-specific IDs, hero name clues, regex patterns, and currency to determine the PokerStars skin and site ID.

        Args:
            hand_text (str): The hand history text to analyze.

        Returns:
            tuple[str, int]: The detected skin name and site ID.
        """
        search_text = hand_text[:2000]

        # Verification of AAMS/ADM ID for Italy
        if "AAMS ID:" in search_text or "ADM ID:" in search_text:
            return "PokerStars.IT", SITE_POKERSTARS_IT

        # Try to detect via hero name if it contains clues
        if hero_match := re.search(r"Dealt to ([^\[]+)", hand_text[:500]):
            hero_name = hero_match[1].strip()
            hero_lower = hero_name.lower()
            # CSome players include the skin in their name.
            for suffix1, suffix2, skin_name in POKERSTARS_HERO_SUFFIXES:
                if suffix1 in hero_lower or suffix2 in hero_lower:
                    return skin_name, POKERSTARS_SKIN_IDS[skin_name]

        # Search for specific patterns in content using regex
        regex_tests = [
            (self.re_pokerstars_fr, "PokerStars.FR"),
            (self.re_pokerstars_it, "PokerStars.IT"),
            (self.re_pokerstars_es, "PokerStars.ES"),
            (self.re_pokerstars_pt, "PokerStars.PT"),
            (self.re_pokerstars_eu, "PokerStars.EU"),
            (self.re_pokerstars_de, "PokerStars.DE"),
            (self.re_pokerstars_com, "PokerStars.COM"),
        ]

        if match := next(((regex, skin_name) for regex, skin_name in regex_tests if regex.search(search_text)), None):
            regex, skin_name = match
            return skin_name, POKERSTARS_SKIN_IDS[skin_name]

        # As a last resort, use the currency
        if "€" in search_text or "EUR" in search_text:
            return "PokerStars.EU", SITE_POKERSTARS_EU
        # The default setting is PokerStars.COM
        return "PokerStars.COM", SITE_POKERSTARS_COM

    def readOther(self, hand: Hand) -> None:
        """Read other information from hand text."""
        self._reconcile_converted_blind_walk(hand)
        # A side-pot summary and its collections can survive a missing action.
        # Restrict this check to explicit side-pot totals, since legacy
        # single-pot exports can have incomplete action ledgers.
        ordinary = (
            self.sitename.startswith("PokerStars") or self.sitename in EVENBET_ROOMS or self.sitename in OFFLINE_STARS_SITES
        ) and hand.gametype.get("base") == "hold"
        declared = ordinary and getattr(hand, "rake_parsed", False) and hand.totalpot is not None
        single_board = declared and not getattr(hand, "cashedOut", False) and not hand.runItTimes and not hand.pot.stp
        side_pot = re.search(r"(?m)^Total pot .+ Main pot .+ Side pot(?:-\d+)? ", hand.handText)
        if single_board and side_pot and hand.totalpot is not None and hand.rake is not None:
            committed = sum(hand.pot.committed.values(), Decimal(0))
            common = sum(hand.pot.common.values(), Decimal(0))
            collected = sum(hand.collectees.values(), Decimal(0))
            if collected + hand.rake == hand.totalpot and committed + common < hand.totalpot:
                msg = "PokerStars action contributions disagree with the declared pot"
                raise FpdbHandPartial(msg)
        if (
            ordinary
            and side_pot
            and hand.gametype.get("type") == "ring"
            and not getattr(hand, "cashedOut", False)
            and not hand.runItTimes
            and not hand.pot.stp
            and not hand.gametype.get("split")
        ):
            self._validate_declared_side_pots(hand)

    def _reconcile_converted_blind_walk(self, hand: Hand) -> None:
        """Return the unmatched big-blind excess on a fully evidenced walk."""
        if (
            hand.gametype.get("base") != "hold"
            or hand.gametype.get("type") != "ring"
            or not getattr(hand, "rake_parsed", False)
            or hand.rake != 0
            or hand.totalpot is None
            or hand.sb is None
            or hand.bb is None
            or hand.pot.stp
            or getattr(hand, "cashedOut", False)
            or hand.runItTimes
        ):
            return
        converted, _, _, _ = self._calculateBovadaAdjustments(hand)
        posts = hand.actions.get("BLINDSANTES", [])
        if not converted or len(posts) != 2 or {post[1] for post in posts} != {"small blind", "big blind"}:
            return
        by_type = {post[1]: (post[0], Decimal(post[2])) for post in posts}
        small_player, small = by_type["small blind"]
        winner, big = by_type["big blind"]
        if small != Decimal(str(hand.sb)) or big != Decimal(str(hand.bb)) or not 0 < small < big:
            return
        matched = small * 2
        # A recognized converted walk must reconcile even when the collection
        # contradicts the blinds. Returning here would persist an invalid hand.
        if (
            small_player == winner
            or hand.collectees != {winner: matched}
            or {player: amount for player, amount in hand.pot.committed.items() if amount}
            != {small_player: small, winner: big}
            or hand.pot.returned
        ):
            raise FpdbHandPartial("Converted walk collection disagrees with the blind contributions")
        if hand.totalpot not in (small + big, matched):
            raise FpdbHandPartial("Converted walk summary disagrees with the blind contributions")
        before_summary = hand.handText.partition("*** SUMMARY ***")[0]
        collections = list(self.re_collect_pot2.finditer(before_summary))
        if collections and (
            len(collections) != 1
            or collections[0]["PNAME"] != winner
            or Decimal(collections[0]["POT"].replace(",", "")) not in (small + big, matched)
        ):
            raise FpdbHandPartial("Converted walk collection disagrees with the winner")
        fold_actions = [action[0] for action in hand.actions.get("PREFLOP", []) if action[1] == "folds"]
        folds = set(fold_actions)
        other_players = {player[1] for player in hand.players} - hand.sitout - {winner}
        if (
            winner not in {player[1] for player in hand.players} - hand.sitout
            or small_player not in other_players
            or folds != other_players
            or len(fold_actions) != len(folds)
        ):
            raise FpdbHandPartial("Converted walk is missing a valid fold")
        # A seat summary can independently contradict the collection line.
        summary = hand.handText.partition("*** SUMMARY ***")[2]
        seats = {str(player[0]): player[1] for player in hand.players}
        for result in re.finditer(r"(?m)^Seat\s+(\d+):\s+(.+)$", summary):
            award = re.search(r"\b(?:won|collected)\s+\(?[$€£¥]([\d,.]+)", result[2])
            if not award:
                continue
            name = seats.get(result[1])
            amount = Decimal(award[1].replace(",", ""))
            if name is None or name != winner or not result[2].startswith(name + " ") or amount not in (small + big, matched):
                raise FpdbHandPartial("Converted walk seat summary disagrees with the winner")
        hand.addUncalled("PREFLOP", winner, str(big - small))
        hand.totalpot = matched

    def _validate_declared_side_pots(self, hand: Hand) -> None:
        """Check independent evidence in ordinary single-board cash exports."""
        summary = hand.handText.split("*** SUMMARY ***", 1)
        if len(summary) != 2:
            return
        before, after = summary
        money = r"([$€£¥])([0-9][0-9,]*(?:\.[0-9]+)?)"
        total_match = re.search(r"(?m)^Total pot " + money, after)
        if not total_match:
            return

        def amount(value: str) -> Decimal:
            return Decimal(value.replace(",", ""))

        symbol = total_match[1]
        total = amount(total_match[2])
        declaration = total_match.string[total_match.start() :].splitlines()[0]
        parts = re.findall(r"(?:Main pot|Side pot(?:-\d+)?) " + money, declaration)
        if not parts or any(currency != symbol for currency, _ in parts):
            self._reject_side_pot_evidence()
        declared_parts = [amount(value) for _, value in parts]
        rake_match = re.search(r"\|\s*Rake\s+" + money, declaration)
        if "| Rake" in declaration and not rake_match:
            self._reject_side_pot_evidence()
        if rake_match and rake_match[1] != symbol:
            self._reject_side_pot_evidence()
        rake = amount(rake_match[2]) if rake_match else None
        # A missing rake is acceptable only when the independent amounts balance.
        contributions = sum(hand.pot.committed.values(), Decimal(0)) + sum(hand.pot.common.values(), Decimal(0))
        payouts = sum(hand.collectees.values(), Decimal(0))
        if contributions != total or payouts + (rake if rake is not None else Decimal(0)) != total or not hand.collectees:
            self._reject_side_pot_evidence()
        if sum(declared_parts, Decimal(0)) not in (total, total - (rake if rake is not None else Decimal(0))):
            self._reject_side_pot_evidence()
        if re.search(r"(?m)^(Uncalled bet .+)\n\1$", before):
            self._reject_side_pot_evidence()

        if any(symbol not in match.group() for match in self.re_collect_pot.finditer(after)):
            self._reject_side_pot_evidence()
        self._validate_side_pot_awards(hand, before, symbol, rake, declared_parts)

    def _validate_side_pot_awards(
        self, hand: Hand, before: str, symbol: str, rake: Decimal | None, declared_parts: list[Decimal]
    ) -> None:
        awards: dict[str, Decimal] = {}
        by_pot: dict[str, Decimal] = {}
        winners: dict[str, set[str]] = {}
        for match in self.re_collect_pot2.finditer(before):
            name = match["PNAME"].strip()
            value = Decimal(match["POT"].replace(",", ""))
            if symbol not in match.group():
                self._reject_side_pot_evidence()
            awards[name] = awards.get(name, Decimal(0)) + value
            suffix = before[match.end():].split("\n", 1)[0]
            pot = re.search(r"from (main|side) pot(?:-(\d+))?", suffix)
            if pot:
                key = "main" if pot[1] == "main" else "side" + (pot[2] or "1")
                by_pot[key] = by_pot.get(key, Decimal(0)) + value
                winners.setdefault(key, set()).add(name)
        if awards and awards != hand.collectees:
            self._reject_side_pot_evidence()
        if any(name in hand.folded or name not in hand.pot.contenders for name in hand.collectees):
            self._reject_side_pot_evidence()
        if by_pot and not any(hand.pot.common.values()):
            self._validate_side_pot_layers(hand, by_pot, winners, rake, declared_parts)

    def _validate_side_pot_layers(
        self,
        hand: Hand,
        by_pot: dict[str, Decimal],
        winners: dict[str, set[str]],
        rake: Decimal | None,
        declared_parts: list[Decimal],
    ) -> None:
        # The ledger determines eligibility. Rake allocation is only known when zero.
        eligible = hand.pot.contenders - hand.folded
        levels = sorted({hand.pot.committed.get(name, Decimal(0)) for name in eligible} - {Decimal(0)})
        if not rake and len(levels) != len(declared_parts):
            self._reject_side_pot_evidence()
        previous = Decimal(0)
        seen = set()
        for index, level in enumerate(levels):
            key = "main" if index == 0 else f"side{index}"
            layer = sum(
                (min(value, level) - min(value, previous) for value in hand.pot.committed.values()),
                Decimal(0),
            )
            seen.add(key)
            if not rake and declared_parts[index] != layer:
                self._reject_side_pot_evidence()
            if key in by_pot and (
                by_pot[key] > layer
                or by_pot[key] < layer - (rake or Decimal(0))
                or any(hand.pot.committed.get(name, Decimal(0)) < level for name in winners[key])
            ):
                self._reject_side_pot_evidence()
            previous = level
        if set(by_pot) - seen:
            self._reject_side_pot_evidence()

    @staticmethod
    def _reject_side_pot_evidence() -> None:
        msg = "PokerStars side-pot evidence is inconsistent"
        raise FpdbHandPartial(msg)

    def allHandsAsList(self) -> list[str]:
        """Returns a cleaned list of all hand texts.

        Processes the raw hand list to remove empty hands, split multiple hands, and clean up archive formats.

        Returns:
            list[str]: A list of cleaned hand history texts.
        """
        # Call parent implementation first
        handlist = super().allHandsAsList()

        # Log what we got
        log.info("PokerStars allHandsAsList: got %d hands", len(handlist))

        # Clean up archive formats and handle multiple hands
        cleaned_handlist = []
        for i, hand_text in enumerate(handlist):
            log.debug("Processing hand %d/%d", i + 1, len(handlist))

            # Skip empty hands
            if not hand_text.strip():
                log.debug("Skipping empty hand %d", i + 1)
                continue

            # Check for multiple hands in a single text block (common with partial files)
            summary_count = hand_text.count("*** SUMMARY ***")
            if summary_count > 1:
                log.info(f"Hand {i + 1} contains {summary_count} summaries, attempting to split...")
                # Try to split multiple hands more intelligently
                sub_hands = self._split_multiple_hands(hand_text)
                cleaned_handlist.extend(sub_hands)
                continue

            # Check if this hand has the problematic archive format with stars
            if "*" * 10 in hand_text:
                log.info("Found archive format in hand %d, cleaning...", i + 1)
                # Remove the star line and clean up leading spaces
                lines = hand_text.split("\n")
                cleaned_lines = []
                for original_line in lines:
                    # Skip star delimiter lines
                    if original_line.strip().startswith("*" * 10):
                        continue
                    # Remove leading space that causes " Player1" issue
                    cleaned_line = original_line
                    if cleaned_line.startswith(" ") and not cleaned_line.startswith("  "):
                        cleaned_line = cleaned_line[1:]
                    cleaned_lines.append(cleaned_line)
                if cleaned_text := "\n".join(cleaned_lines).strip():
                    cleaned_handlist.append(cleaned_text)
            else:
                cleaned_handlist.append(hand_text)

        log.info("PokerStars allHandsAsList: returning %d cleaned hands", len(cleaned_handlist))
        return cleaned_handlist

    def _split_multiple_hands(self, text: str) -> list[str]:
        """Splits a text block containing multiple PokerStars hands into individual hand texts.

        Finds hand boundaries using PokerStars hand headers and returns a list of complete hand texts containing a summary.

        Args:
            text (str): The raw hand history text block to split.

        Returns:
            list[str]: A list of individual hand history texts with summaries.
        """
        hands = []

        # Use the same boundaries as the file splitter, including unsupported
        # rooms, so a foreign hand cannot be folded into a native hand.
        hand_starts = list(self.re_hand_boundary.finditer(text))

        if len(hand_starts) <= 1:
            # Only one or no hand headers found, return as is
            return [text.strip()] if text.strip() else []

        # Split based on hand boundaries
        for i, match in enumerate(hand_starts):
            start_pos = match.start()
            if i + 1 < len(hand_starts):
                # Not the last hand
                end_pos = hand_starts[i + 1].start()
                hand_text = text[start_pos:end_pos].strip()
            else:
                # Last hand
                hand_text = text[start_pos:].strip()

            if hand_text and "*** SUMMARY ***" in hand_text:
                hands.append(hand_text)
                log.debug(f"Extracted hand: {hand_text[:50]}...")
            elif hand_text:
                # Hand without summary - might be incomplete
                log.warning(f"Found hand without summary, skipping: {hand_text[:50]}...")

        log.info(f"Split multiple hands: {len(hands)} valid hands extracted")
        return hands

    def compilePlayerRegexs(self, hand: Hand) -> None:  # type: ignore[override]
        """Compiles player-specific regular expressions for parsing hand text.

        Generates and stores regex patterns for hero cards and shown cards based on the current set of players in the hand.

        Args:
            hand ("Hand"): The hand object containing player information.

        Returns:
            None
        """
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
            if self.siteId == SITE_MERGE:
                self.re_hero_cards = re.compile(
                    r"Dealt\sto\s(?P<PNAME>(?![A-Z][a-z]+\s[A-Z]).+?)"
                    r"(?: \[(?P<OLDCARDS>.+?)\])?( \[(?P<NEWCARDS>.+?)\])".format(),
                    re.MULTILINE,
                )
                self.re_shown_cards = re.compile(
                    r"Seat (?P<SEAT>[0-9]+): {PLYR} {BRKTS}(?P<SHOWED>showed|mucked) \[(?P<CARDS>.*)\]"
                    r"( and (lost|(won|collected) {CUR}(?P<POT>[,\.\d]+) with (?P<STRING>.+?))"
                    r"(,\sand\s(lost|won\s{CUR}[\.\d]+\swith\s(?P<STRING2>.*)))?)?$".format(
                        **subst,
                    ),
                    re.MULTILINE,
                )
            else:
                self.re_hero_cards = re.compile(
                    r"Dealt to {PLYR}(?: \[(?P<OLDCARDS>.+?)\])?( \[(?P<NEWCARDS>.+?)\])".format(**subst),
                    re.MULTILINE,
                )
                self.re_shown_cards = re.compile(
                    r"Seat (?P<SEAT>[0-9]+): {PLYR} {BRKTS}(?P<SHOWED>showed|mucked) \[(?P<CARDS>.*)\]"
                    r"( and (lost|(won|collected) \({CUR}(?P<POT>[,\.\d]+)\)) with (?P<STRING>.+?)"
                    r"(,\sand\s(won\s\({CUR}[\.\d]+\)|lost)\swith\s(?P<STRING2>.*))?)?$".format(
                        **subst,
                    ),
                    re.MULTILINE,
                )
                # Stud/Hi-Lo summaries use ``with HI: ...; LO: ...``
                # without the usual ``showed`` verb. Keep the complete
                # high/low description for the replayer and hand viewer.
                self.re_summary_showdown = re.compile(
                    r"Seat (?P<SEAT>[0-9]+): {PLYR} {BRKTS}\([^)]*\) with (?P<STRING>HI: .+)$".format(
                        **subst,
                    ),
                    re.MULTILINE,
                )

    def readSupportedGames(self) -> list[list[str]]:
        """Returns a list of supported game types for PokerStars.

        Provides all combinations of game format, base game, and limit type that are supported for parsing.

        Returns:
            list[list[str]]: A list of supported game type descriptors.
        """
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

    def _parseBasicGameInfo(self, mg: dict) -> dict[str, str]:
        """Parses basic game information from regex match groups.

        Extracts limit type, base game, category, blinds, currency, and mix type from the provided match group dictionary.

        Args:
            mg (dict): Dictionary of regex match groups containing game info.

        Returns:
            dict[str, str]: Dictionary of parsed basic game information.
        """
        info = {}

        if "LIMIT" in mg:
            info["limitType"] = self.limits[mg["LIMIT"]]
        if "GAME" in mg:
            (info["base"], info["category"]) = self.games[mg["GAME"]]
        if "SB" in mg and mg["SB"] is not None:
            info["sb"] = mg["SB"]
        if "BB" in mg and mg["BB"] is not None:
            info["bb"] = mg["BB"]
        if "BUB" in mg and mg["BUB"] is not None:
            info["sb"] = "0"
            info["bb"] = mg["BUB"]
        if "CURRENCY1" in mg and mg["CURRENCY1"] is not None:
            info["currency"] = self.currencies[mg["CURRENCY1"]]
        elif "CURRENCY" in mg:
            info["currency"] = self.currencies[mg["CURRENCY"]]
        if "MIXED" in mg and mg["MIXED"] is not None:
            info["mix"] = self.mixes[mg["MIXED"]]

        return info

    def _parseGameFlags(self, mg: dict) -> dict[str, bool | str]:
        """Parses game flags from match group dictionary.

        Determines game attributes such as fast format, home game, split game, and buyin type from the provided match group.

        Args:
            mg (dict): Dictionary of regex match groups containing game info.

        Returns:
            dict[str, bool]: Dictionary of parsed game flags.
        """
        return {
            "fast": "Zoom" in mg["TITLE"] or "Rush" in mg["TITLE"],
            "homeGame": "Home" in mg["TITLE"],
            "split": "SPLIT" in mg and mg["SPLIT"] == "Split",
            "buyinType": "cap" if "CAP" in mg and mg["CAP"] is not None else "regular",
        }

    def _detectSiteType(self, mg: dict, hand_text: str, info: dict) -> None:
        """Detects the poker site type and updates site information.

        Sets the sitename and site_id based on the SITE value in the match group, and updates game category for specific sites.

        Args:
            mg (dict): Dictionary of regex match groups containing site info.
            hand_text (str): The hand history text to analyze.
            info (dict): Dictionary to update with site-specific game info.

        Returns:
            None
        """
        if mg["SITE"] == "PokerMaster":
            self.sitename = "PokerMaster"
            self.site_id = 25
            m1 = self.re_hand_info.search(hand_text, re.DOTALL)
            if m1 and "_5Cards_" in m1.group("TABLE"):
                info["category"] = "5_omahahi"
        elif mg["SITE"] == "Run It Once Poker":
            self.sitename = "Run It Once Poker"
            self.site_id = 26
        elif mg["SITE"] == "BetOnline":
            self.sitename = "BetOnline"
            self.site_id = 19
        elif room := canonical_evenbet_room(mg["SITE"]):
            self.sitename = room
            self.site_id = EVENBET_ROOMS[room]
        elif room := canonical_stars_room(mg["SITE"]):
            self.sitename = room
            self.site_id = OFFLINE_STARS_SITES[room][0]
        elif mg["SITE"] == "Full Tilt":
            # Some legacy Full Tilt exports use the PokerStars text format.
            # Keep their explicit room identity when parsing that format.
            self.sitename = "Full Tilt Poker"
            self.site_id = self.config.get_site_id(self.sitename)
        elif mg["SITE"] == "Betfair":
            self.sitename = "PokerStars on Betfair"
            self.site_id = SITE_POKERSTARS_BETFAIR
        elif mg["SITE"] in ("PokerStars", "POKERSTARS"):
            # Detection of specific PokerStars skin (a "Betfair Hand #" header names its own)
            self.sitename, self.site_id = self.detectPokerStarsSkin(
                hand_text,
                self.in_path if hasattr(self, "in_path") else None,
            )
        else:
            raise FpdbParseError(f"Unsupported explicit PokerStars-format room: {mg['SITE']}")

    def determineGameType(self, hand_text: str) -> dict[str, Any]:
        """Determines the game type and related attributes from hand text.

        Parses the hand text to extract game type, site, format, currency, and blind information for the current hand.

        Args:
            hand_text (str): The hand history text to analyze.

        Returns:
            dict[str, str]: Dictionary containing parsed game type and related attributes.
        """
        # A converter is reused for every hand in a file. Site-specific
        # patterns and identity must never carry over from the previous hand.
        self.sitename, initial_site_id = self._initial_site_identity
        self.site_id = initial_site_id if initial_site_id is not None else SITE_POKERSTARS_COM
        self.compiledPlayers = set()
        self.hand_provenance = None

        # PokerStars occasionally inserts spaces around separators in Stud
        # stakes (``$2.50 / $5``) and in the Hi/Lo label.  The canonical
        # parser format is compact, so normalize these harmless variations
        # before applying the shared header expression.
        hand_text = self._normalize_game_header(hand_text)

        first_line = hand_text.lstrip()
        if re.match(self._unknown_hand_header, first_line) and not self.re_identify.match(first_line):
            key = SourceReason.UNSUPPORTED.value
            self.provenance_counts[key] = self.provenance_counts.get(key, 0) + 1
            raise FpdbParseError("Unsupported explicit PokerStars-format room")

        m = self.re_game_info.search(hand_text)
        if not m:
            tmp = hand_text[:200]
            log.error("determine Game Type failed: %r", tmp)
            raise FpdbParseError

        mg = m.groupdict()
        info: dict[str, Any] = self._parseBasicGameInfo(mg)
        info.update(self._parseGameFlags(mg))
        if self._evenbet_room:
            if mg.get("TOUR"):
                info["currency"] = "T$"
            elif mg.get("ISO"):
                info["currency"] = mg["ISO"]

        # Site detection
        if "SITE" in mg:
            try:
                self._detectSiteType(mg, hand_text, info)
            except FpdbParseError:
                key = SourceReason.UNSUPPORTED.value
                self.provenance_counts[key] = self.provenance_counts.get(key, 0) + 1
                raise
            self._resolve_hand_provenance(mg["SITE"], hand_text)

        # Tournament vs Ring game
        self._determineGameFormat(mg, info)

        # Currency and blind adjustments
        self._adjustCurrencyAndBlinds(mg, info, hand_text)

        return info

    def _count_provenance(self, reason):
        key = reason.value
        self.provenance_counts[key] = self.provenance_counts.get(key, 0) + 1

    def _resolve_evenbet_provenance(self):
        declaration = self.source_declaration
        if declaration:
            room = canonical_evenbet_room(declaration.room)
            if (
                room != self._evenbet_room
                or declaration.kind != SourceKind.NATIVE
                or declaration.network not in (None, "EvenBet")
                or declaration.id_namespace not in (None, room)
            ):
                self._count_provenance(SourceReason.CONFLICT)
                raise FpdbParseError("Conflicting EvenBet source evidence")
            declaration = replace(declaration, room=room, network="EvenBet", id_namespace=room)
        decision = resolve_provenance(
            text_format="EvenBet",
            header_room=None if self._evenbet_generic else self._evenbet_room,
            declaration=declaration,
        )
        decision = replace(decision, network="EvenBet", id_namespace=self._evenbet_room)
        self.hand_provenance = decision
        self._count_provenance(decision.reason)

    def _resolve_hand_provenance(self, header, hand_text):
        if self._evenbet_room:
            self._resolve_evenbet_provenance()
            return
        generic = header in ("PokerStars", "POKERSTARS")
        declaration = self.source_declaration
        if declaration and (club_room := canonical_stars_room(declaration.room)):
            declaration = replace(declaration, room=club_room)
        header_room = "PokerStars" if generic else self.sitename
        decision = resolve_provenance(
            text_format="PokerStars",
            header_room=header_room,
            compatible_room=self.sitename if generic else None,
            declaration=declaration,
        )
        if decision.reason == SourceReason.CONFLICT:
            self._count_provenance(SourceReason.CONFLICT)
            raise FpdbParseError("Conflicting hand source evidence")
        if declaration and declaration.kind == SourceKind.CONVERTED:
            self._count_provenance(SourceReason.REFUSED)
            raise FpdbParseError("Converted source requires lossless provenance storage")
        if declaration and declaration.kind == SourceKind.UNKNOWN:
            reason = SourceReason.UNVERIFIED if declaration.room.casefold() == self.sitename.casefold() else SourceReason.CONFLICT
            self._count_provenance(reason)
            raise FpdbParseError("Unverified or conflicting hand source declaration")
        if declaration and declaration.kind == SourceKind.NATIVE and generic:
            club_room = canonical_stars_room(declaration.room)
            if club_room:
                self.sitename = club_room
                self.site_id = OFFLINE_STARS_SITES[club_room][0]
            elif declaration.room not in POKERSTARS_SKIN_IDS:
                self._count_provenance(SourceReason.UNSUPPORTED)
                raise FpdbParseError("Unsupported declared PokerStars skin")
            elif not self._skinWasOpen(declaration.room, hand_text):
                self._count_provenance(SourceReason.CONFLICT)
                raise FpdbParseError("Declared PokerStars skin was not open")
            else:
                self.sitename = declaration.room
                self.site_id = POKERSTARS_SKIN_IDS[declaration.room]
        self.hand_provenance = decision
        self._count_provenance(decision.reason)
        # Keep provisional hands available for review without treating them as native.
        if not decision.resolved and decision.reason not in (SourceReason.COMPATIBILITY, SourceReason.EXPLICIT):
            raise FpdbParseError("Missing hand source evidence")

    def processHand(self, handText):
        bomb = _clubgg_bomb_header(handText)
        if bomb and not _clubgg_bomb_evidence_matches(handText, bomb["c"]):
            raise FpdbHandPartial("ClubGG bomb pot source currency or awards conflict")
        self.hand_provenance = None
        declared_room = self.source_declaration.room if self.source_declaration else None
        self._evenbet_generic = handText.startswith("Poker Hand #")
        handText, self._evenbet_room = normalize_evenbet(handText, declared_room)
        try:
            hand = super().processHand(handText)
            if bomb:
                # The antes fund the pot. There are no blinds or preflop bets.
                posts = hand.actions.get("BLINDSANTES", [])
                ante = Decimal(bomb["ante"])
                if (
                    ante <= 0 or len(posts) < 2 or len({post[0] for post in posts}) != len(posts)
                    or {post[0] for post in posts} != {player[1] for player in hand.players} - hand.sitout
                    or any(post[1] != "ante" or post[2] != ante for post in posts)
                    or hand.actions.get("PREFLOP") or not hand.board.get("FLOP")
                    or not getattr(hand, "rake_parsed", False) or hand.rake is None or hand.totalpot is None
                    or sum(hand.pot.committed.values(), Decimal(0))
                    + sum(hand.pot.common.values(), Decimal(0)) + hand.pot.stp != hand.totalpot
                    or sum(hand.collectees.values(), Decimal(0)) + hand.rake != hand.totalpot
                ):
                    raise FpdbHandPartial("ClubGG bomb pot contributions or payouts do not reconcile")
                cents = ante * len(posts) * 100
                if cents != cents.to_integral_value():
                    raise FpdbHandPartial("ClubGG bomb pot cannot be represented in cents")
                hand.bombPot = int(cents)
            hand.source_provenance = self.hand_provenance
            return hand
        finally:
            self._evenbet_room = None
            self._evenbet_generic = False

    def _determineGameFormat(self, mg: dict, info: dict) -> None:
        """Determines the game format as ring or tournament.

        Sets the game type in the info dictionary based on match group values, and marks fast format for Zoom tournaments.

        Args:
            mg (dict): Dictionary of regex match groups containing game info.
            info (dict): Dictionary to update with game format information.

        Returns:
            None
        """
        if "TOURNO" in mg and mg["TOURNO"] is None:
            info["type"] = "ring"
        else:
            info["type"] = "tour"
            if "TOUR" in mg and "ZOOM" in mg["TOUR"]:
                info["fast"] = True

    def _adjustCurrencyAndBlinds(self, mg: dict, info: dict, hand_text: str) -> None:
        """Adjusts currency and blind values based on game information.

        Updates the currency and small/big blind values in the info dictionary according to game type, limit type, and match group data.

        Args:
            mg (dict): Dictionary of regex match groups containing game info.
            info (dict): Dictionary to update with currency and blind information.
            hand_text (str): The hand history text for error reporting.

        Returns:
            None
        """
        if info.get("currency") in ("T$", None) and info["type"] == "ring":
            info["currency"] = "play"

        if info["limitType"] == "fl" and info["bb"] is not None:
            if info["type"] == "ring":
                if info.get("base") == "stud":
                    # Stud and Razz headers contain betting limits. ``bb`` is
                    # also used as the database small-bet key, so retain the
                    # lower limit there; the upper limit remains available in
                    # the parsed header and is represented by bigBet = 2*bb.
                    info["sb"] = mg["SB"]
                    info["bb"] = mg["SB"]
                else:
                    try:
                        info["sb"] = self.lim_blinds[mg["BB"]][0]
                        info["bb"] = self.lim_blinds[mg["BB"]][1]
                    except KeyError:
                        # Unlisted limit levels can still provide both blinds
                        # explicitly. Require the big blind to match the
                        # announced small bet before using the posted values.
                        posts = re.findall(
                            r"(?m)^.+?: posts (small|big) blind [$€£]?([\d,]+(?:\.\d+)?)", hand_text
                        )
                        blinds = {kind: Decimal(value.replace(",", "")) for kind, value in posts}
                        if (
                            len(posts) != 2 or set(blinds) != {"small", "big"}
                            or not 0 < blinds["small"] <= blinds["big"]
                            or blinds["big"] != Decimal(mg["SB"])
                            or blinds["big"] * 2 != Decimal(mg["BB"])
                        ):
                            raise FpdbParseError from None
                        info["sb"] = str(blinds["small"])
                        info["bb"] = str(blinds["big"])
            else:
                bb_decimal = Decimal(info["bb"])
                info["sb"] = str((bb_decimal / Decimal("2")).quantize(Decimal("0.01")))
                info["bb"] = str(bb_decimal.quantize(Decimal("0.01")))

    def processPotMatch(self, hand, m, is_cashout=False):
        pname = m.group("PNAME")
        pot = m.group("POT")
        pot = pot.replace(",", "")

        # Determine pot type
        pot_type = "main"
        if is_cashout:
            pot_type = "cashout"
        elif "side pot" in m.group(0):
            pot_type = "side"

        # Add to hand.pots
        # Logic to append to correct pot list...
        # Legacy parser handles winning logic inside here often via hand.addWonPot
        # but we need to ensure cashout isn't treated as "won hand" flag later.

        hand.addWonPot(pname, Decimal(pot), pot_type, is_cashout=is_cashout)

    def _processDateTime(self, datetime_str: str, hand: Hand) -> None:
        """Processes and sets the hand start time from a date-time string.

        Parses the date-time string from the hand text and sets the hand's start time, converting to UTC if necessary.

        Args:
            datetime_str (str): The date-time string extracted from hand text.
            hand ("Hand"): The hand object to update with the parsed start time.

        Returns:
            None
        """
        # A second timestamp in brackets takes precedence over the first.
        datetimestr = "2000/01/01 00:00:00"  # default used if time not found

        if self.siteId == SITE_MERGE:
            m2 = self.re_date_time2.finditer(datetime_str)
            for a in m2:
                datetimestr = f"{a.group('Y')}/{a.group('M')}/{a.group('D')} {a.group('H')}:{a.group('MIN')}:00"
            hand.startTime = datetime.datetime.strptime(  # noqa: DTZ007
                datetimestr,
                "%Y/%m/%d %H:%M:%S",
            )  # timezone handled by changeTimezone below
        else:
            # Select the last timestamp before interpreting or warning about its suffix.
            stated_zone = None
            m1 = self.re_date_time1.finditer(datetime_str)
            for a in m1:
                datetimestr = (
                    f"{a.group('Y')}/{a.group('M')}/{a.group('D')} {a.group('H')}:{a.group('MIN')}:{a.group('S')}"
                )
                suffix = re.match(r"\s*\(?\s*([A-Za-z]{2,5})\b", datetime_str[a.end():])
                stated_zone = suffix.group(1).upper() if suffix else None
            known_zones = {
                "UTC", "GMT", "GT", "ET", "EST", "EDT", "PT", "PST", "PDT", "CET", "CEST",
                "MEZ", "MESZ", "HAEC", "BST", "WET", "HT", "HST", "HDT", "AKT", "MT", "MST", "MDT",
                "CT", "CST", "CDT", "AT", "NT", "ART", "BRT", "BRST", "VET", "COT", "EET", "EEST",
                "MSK", "MESZ", "MSKS", "MSD", "GST", "YEKT", "YEKST", "KRAT", "KRAST", "IST", "ICT",
                "CCT", "JST", "AWST", "AWT", "ACST", "ACT", "AEST", "AET", "NZST", "NZT", "NZDT",
            }
            zone = stated_zone if stated_zone in known_zones else "ET"
            if stated_zone and stated_zone not in known_zones:
                log.warning("Unknown PokerStars timestamp zone %s, using historical ET fallback", stated_zone)
            hand.startTime = datetime.datetime.strptime(  # noqa: DTZ007
                datetimestr,
                "%Y/%m/%d %H:%M:%S",
            )  # timezone handled by changeTimezone below
            # Explicit abbreviations describe the offset printed in the hand.
            # Honor that offset even if it disagrees with the regional calendar.
            # Generic ET/PT and the historical fallback still use regional rules.
            offsets = {
                "EST": -5, "EDT": -4, "PST": -8, "PDT": -7, "MST": -7, "MDT": -6,
                "CST": -6, "CDT": -5, "HST": -10, "HDT": -9, "CET": 1, "CEST": 2,
                "EET": 2, "EEST": 3, "WET": 0, "BST": 1,
            }
            if zone in offsets:
                fixed = datetime.timezone(datetime.timedelta(hours=offsets[zone]))
                hand.startTime = hand.startTime.replace(tzinfo=fixed).astimezone(datetime.UTC)
            else:
                hand.startTime = HandHistoryConverter.changeTimezone(hand.startTime, zone, "UTC")

    def _setFreeBuyin(self, hand: Hand, currency: str) -> None:
        """Sets buyin and fee to zero for freeroll tournaments.

        Updates the hand object to reflect a free buyin and fee, and sets the buyin currency.

        Args:
            hand ("Hand"): The hand object to update.
            currency (str): The currency to set for the buyin.

        Returns:
            None
        """
        hand.buyin = 0
        hand.fee = 0
        hand.buyinCurrency = currency

    def _processBuyinInfo(self, info: dict, hand: Hand) -> None:
        """Processes buyin information and updates the hand object.

        Determines buyin type, currency, bounty, and fee details from the info dictionary and sets relevant attributes on the hand object.

        Args:
            info (dict): Dictionary containing buyin and tournament information.
            hand ("Hand"): The hand object to update with buyin details.

        Returns:
            None
        """
        key = "BUYIN"
        if info[key].strip() == "Freeroll":
            self._setFreeBuyin(hand, "FREE")
        elif info[key].strip() == "":
            self._setFreeBuyin(hand, "NA")
        else:
            # Detect currency
            self._detectBuyinCurrency(info[key], hand)

            # Remove currency symbols from amount
            info["BIAMT"] = re.sub(r"^[$€£FPPSC₹]+|[$€£FPPSC₹]+$", "", info["BIAMT"])

            # Process bounty and fees
            self._processBountyAndFees(info, hand)

        # Process game flags
        hand.isFast = "Zoom" in info["TITLE"] or "Rush" in info["TITLE"]
        hand.isHomeGame = "Home" in info["TITLE"]

    def _detectBuyinCurrency(self, buyin_str: str, hand: Hand) -> None:
        """Detects the buyin currency from the buyin string and updates the hand object.

        Analyzes the buyin string for currency symbols or keywords and sets the buyinCurrency attribute on the hand object.

        Args:
            buyin_str (str): The buyin string to analyze for currency.
            hand ("Hand"): The hand object to update with detected currency.

        Returns:
            None

        Raises:
            FpdbParseError: If the currency cannot be detected from the buyin string.
        """
        if "$" in buyin_str:
            hand.buyinCurrency = "USD"
        elif "£" in buyin_str:
            hand.buyinCurrency = "GBP"
        elif "€" in buyin_str:
            hand.buyinCurrency = "EUR"
        elif "₹" in buyin_str or "Rs. " in buyin_str:
            hand.buyinCurrency = "INR"
        elif "¥" in buyin_str:
            hand.buyinCurrency = "CNY"
        elif "FPP" in buyin_str or "SC" in buyin_str:
            hand.buyinCurrency = "PSFP"
        elif re.match("[0-9+]*$", buyin_str.strip()):
            hand.buyinCurrency = "play"
        else:
            log.error("Failed to detect currency. Hand ID: %s: %r", hand.handid, buyin_str)
            raise FpdbParseError

    def _swapBountyAndRake(self, info: dict) -> None:
        """Swaps the values of bounty and rake in the info dictionary.

        Exchanges the values of the 'BOUNTY' and 'BIRAKE' keys in the provided info dictionary.

        Args:
            info (dict): Dictionary containing bounty and rake information.

        Returns:
            None
        """
        info["BOUNTY"], info["BIRAKE"] = info["BIRAKE"], info["BOUNTY"]

    def _processBountyAndFees(self, info: dict, hand: Hand) -> None:
        """Processes bounty and fee information for a hand.

        Calculates and sets the bounty, buyin, and fee values on the hand object based on the provided info dictionary.

        Args:
            info (dict): Dictionary containing bounty, rake, and buyin information.
            hand ("Hand"): The hand object to update with bounty and fee details.

        Returns:
            None
        """
        if hand.buyinCurrency != "PSFP":
            if info["BOUNTY"] is not None:
                self._swapBountyAndRake(info)
                info["BOUNTY"] = info["BOUNTY"].strip("$€£₹")
                hand.koBounty = int(100 * Decimal(info["BOUNTY"]))
                hand.isKO = True
            else:
                hand.isKO = False

            # Some skins print a single buy-in without a separate fee.
            info["BIRAKE"] = (info["BIRAKE"] or "0").strip("$€£₹")
            hand.buyin = int(100 * Decimal(info["BIAMT"])) + hand.koBounty
            hand.fee = int(100 * Decimal(info["BIRAKE"]))
        else:
            hand.buyin = int(100 * Decimal(info["BIAMT"]))
            hand.fee = 0

    def _processHandInfo(self, info: dict, hand: Hand) -> None:
        """Processes extracted hand information and updates the hand object.

        Iterates through the info dictionary and delegates processing of each key to the appropriate handler.

        Args:
            info (dict): Dictionary containing extracted hand information.
            hand ("Hand"): The hand object to update with processed information.

        Returns:
            None
        """
        for key in info:
            self._processHandInfoKey(key, info, hand)

    def _processHandInfoKey(self, key: str, info: dict, hand: Hand) -> None:
        """Processes a single key from the hand info dictionary and updates the hand object.

        Delegates processing of the key to the appropriate handler based on its type (basic, tournament, or table field).

        Args:
            key (str): The key from the hand info dictionary to process.
            info (dict): Dictionary containing extracted hand information.
            hand ("Hand"): The hand object to update with processed information.

        Returns:
            None
        """
        if key in {"DATETIME", "HID", "TOURNO"}:
            self._processBasicHandFields(key, info, hand)
        elif key in {"BUYIN", "LEVEL", "SHOOTOUT"}:
            self._processTournamentFields(key, info, hand)
        elif key in {"TABLE", "BUTTON", "MAX"}:
            self._processTableFields(key, info, hand)

    def _processBasicHandFields(self, key: str, info: dict, hand: Hand) -> None:
        """Processes basic hand fields and updates the hand object.

        Handles the DATETIME, HID, and TOURNO keys by setting the corresponding attributes on the hand object.

        Args:
            key (str): The key from the hand info dictionary to process.
            info (dict): Dictionary containing extracted hand information.
            hand ("Hand"): The hand object to update with processed information.

        Returns:
            None
        """
        if key == "DATETIME":
            self._processDateTime(info[key], hand)
        elif key == "HID":
            hand.handid = info[key]
        elif key == "TOURNO" and info[key] is not None:
            token = info[key]
            # The legacy tournament root is a signed BIGINT. Truncating a
            # source token can merge unrelated tournaments with the same suffix.
            if (not isinstance(token, str) or not token.isascii() or not token.isdecimal()
                    or (len(token) > 1 and token.startswith("0"))
                    or len(token) > 19 or int(token) > 2**63 - 1):
                raise FpdbParseError("Tournament identifier cannot be stored losslessly")
            hand.tourNo = token

    def _processTournamentFields(self, key: str, info: dict, hand: Hand) -> None:
        """Processes tournament-specific fields and updates the hand object.

        Handles the BUYIN, LEVEL, and SHOOTOUT keys by setting the corresponding tournament attributes on the hand object.

        Args:
            key (str): The key from the hand info dictionary to process.
            info (dict): Dictionary containing extracted hand information.
            hand ("Hand"): The hand object to update with processed tournament information.

        Returns:
            None
        """
        if key == "BUYIN" and hand.tourNo is not None:
            self._processBuyinInfo(info, hand)
        elif key == "LEVEL":
            hand.level = info[key]
        elif key == "SHOOTOUT" and info[key] is not None:
            hand.isShootout = True

    def _processTableFields(self, key: str, info: dict, hand: Hand) -> None:
        """Processes table-related fields and updates the hand object.

        Handles the TABLE, BUTTON, and MAX keys by setting the corresponding table attributes on the hand object.

        Args:
            key (str): The key from the hand info dictionary to process.
            info (dict): Dictionary containing extracted hand information.
            hand ("Hand"): The hand object to update with processed table information.

        Returns:
            None
        """
        if key == "TABLE":
            self._processTableInfo(info, hand)
        elif key == "BUTTON":
            hand.buttonpos = info[key]
        elif key == "MAX" and info[key] is not None:
            hand.maxseats = int(info[key])

    def _processTableInfo(self, info: dict, hand: Hand) -> None:
        """Processes table information and updates the hand object.

        Sets the table name on the hand object based on tournament and table info fields.

        Args:
            info (dict): Dictionary containing extracted hand information.
            hand ("Hand"): The hand object to update with table information.

        Returns:
            None
        """
        tablesplit = re.split(" ", info["TABLE"])
        if info["TOURNO"] is not None and info["HIVETABLE"] is not None:
            hand.tablename = info["HIVETABLE"]
        elif info["TOURNO"] is not None and info["TABLE"].startswith(f"{info['TOURNO']} "):
            hand.tablename = info["TABLE"].split(" ", 1)[1]
        elif hand.tourNo is not None and len(tablesplit) > 1:
            hand.tablename = tablesplit[1]
        else:
            hand.tablename = info["TABLE"]

    def readHandInfo(self, hand: Hand) -> None:
        """Reads and processes hand information from the hand text.

        Extracts summary, game, and table information from the hand text, checks for partial or malformed hands, and updates the hand object with parsed details.

        Args:
            hand ("Hand"): The hand object to update with extracted information.

        Returns:
            None

        Raises:
            FpdbHandPartial: If the hand is incomplete, contains multiple summaries, or is cancelled.
            FpdbParseError: If hand information cannot be parsed from the hand text.
        """
        # First check if partial or malformed
        summary_count = hand.handText.count("*** SUMMARY ***")

        if summary_count == 0:
            msg = f"Hand '{hand.handid}' has no SUMMARY section - likely incomplete"
            raise FpdbHandPartial(msg)
        elif summary_count > 1:
            # Multiple summaries suggest multiple hands in one string
            # Try to extract just the first complete hand
            if summaries := list(re.finditer(r"\*\*\* SUMMARY \*\*\*", hand.handText)):
                # Find the end of the first hand (after its summary section)
                first_summary_end = summaries[0].end()
                # Look for the next hand start or end of string
                remaining_text = hand.handText[first_summary_end:]
                if next_hand_match := re.search(r"\n\n+PokerStars (Game|Hand) #", remaining_text):
                    # Truncate to just the first hand
                    truncate_pos = first_summary_end + next_hand_match.start()
                    original_text = hand.handText
                    hand.handText = original_text[:truncate_pos].rstrip()
                    log.info(f"Hand '{hand.handid}' contained multiple hands, extracted first hand only")
                else:
                    # No clear next hand boundary, treat as partial
                    msg = f"Hand '{hand.handid}' contains {summary_count} SUMMARY sections - appears to contain multiple incomplete hands"
                    raise FpdbHandPartial(msg)
            else:
                msg = f"Hand '{hand.handid}' is not cleanly split into pre and post Summary"
                raise FpdbHandPartial(msg)

        info: dict[str, Any] = {}
        normalized_header = self._normalize_game_header(hand.handText)
        m = self.re_hand_info.search(hand.handText, re.DOTALL)
        m2 = self.re_game_info.search(normalized_header)
        if m is None or m2 is None:
            tmp = hand.handText[:200]
            log.error("read Hand Info failed: %r", tmp)
            raise FpdbParseError

        info |= m.groupdict() | m2.groupdict()

        # Process the extracted information
        self._processHandInfo(info, hand)

        if "Zoom" in self.in_path or "Rush" in self.in_path:
            (hand.gametype["fast"], hand.isFast) = (True, True)

        if self.re_cancelled.search(hand.handText):
            msg = f"Hand '{hand.handid}' was cancelled."
            raise FpdbHandPartial(msg)

        # Parse rake and total pot from hand text if available
        self._parseRakeAndPot(hand)

    def readButton(self, hand: Hand) -> None:
        """Reads the button position from the hand text and updates the hand object.

        Searches for the button position in the hand text and sets it on the hand object, logging if not found.

        Args:
            hand ("Hand"): The hand object to update with button position.

        Returns:
            None
        """
        if m := self.re_button.search(hand.handText):
            hand.buttonpos = int(m.group("BUTTON"))
        else:
            log.info("readButton: not found")

    def readPlayerStacks(self, hand: Hand) -> None:
        """Reads player stack information from the hand text and updates the hand object.

        Extracts seat, player name, cash, sitout status, and bounty for each player before the summary section.

        Args:
            hand ("Hand"): The hand object to update with player stack information.

        Returns:
            None
        """
        pre, post = hand.handText.split("*** SUMMARY ***")
        m = self.re_player_info.finditer(pre)
        for a in m:
            hand.addPlayer(
                int(a.group("SEAT")),
                a.group("PNAME"),
                self.clearMoneyString(a.group("CASH")),
                None,
                a.group("SITOUT"),
                self.clearMoneyString(a.group("BOUNTY")),
            )

    def _normalize_missing_river(self, hand: Hand) -> str:
        """Recover a malformed single-board river for street matching only.

        Based on ChazDazzle's PokerStars investigation in fpdb-chaz #140.
        """
        text = hand.handText
        lines = list(re.finditer(r"(?m)^\*\*\* RIVER \*\*\* ([^\r\n]*)", text))
        if not lines:
            return text
        card = r"[2-9TJQKA][cdhs]"
        prefix = rf"{card} {card} {card} {card}"
        if len(lines) != 1:
            # Leave ordinary multi-board markers to the existing street parser.
            # Never recover a malformed marker across multiple rivers.
            for line in lines:
                candidate = re.fullmatch(rf"\[({prefix})\] \[([^\]\r\n]*)\][ \t]*", line[1])
                if candidate and not re.fullmatch(card, candidate[2]):
                    raise FpdbHandPartial("Multiple river markers")
            return text
        line = lines[0]
        match = re.fullmatch(rf"\[({prefix})\] \[([^\]\r\n]*)\][ \t]*", line[1])
        if not match:
            # Older exports can omit the turn or use a shorter board prefix.
            # Only normalize the specific four-card prefix supported below.
            return text
        previous, value = match.groups()
        if re.fullmatch(card, value):
            return text
        dealt = re.findall(r"(?m)^Dealt to [^\r\n]+? \[([^\]\r\n]+)\]", text)
        if value and not any(value.split() == cards.split() for cards in dealt):
            raise FpdbHandPartial("Unrecognized river cards")
        boards = re.findall(rf"(?m)^Board \[({prefix} {card})\][ \t]*\r?$", text)
        board_lines = re.findall(r"(?m)^Board \[", text)
        flops = re.findall(rf"(?m)^\*\*\* FLOP \*\*\* \[({card} {card} {card})\]", text)
        turns = re.findall(rf"(?m)^\*\*\* TURN \*\*\* \[({card} {card} {card})\] \[({card})\]", text)
        if len(boards) != 1 or len(board_lines) != 1 or len(flops) != 1 or len(turns) != 1:
            raise FpdbHandPartial("Missing or ambiguous river summary")
        cards = boards[0].split()
        known_holes = [c for group in dealt for c in group.split()]
        shown = re.findall(rf"(?m)^[^\r\n]+? shows \[({card}(?: {card})+)\]", text)
        known_holes.extend(c for group in shown for c in group.split())
        if (cards[:4] != previous.split() or flops[0] != turns[0][0]
                or cards[:4] != (turns[0][0] + " " + turns[0][1]).split()
                or len(set(cards)) != 5 or cards[4] in known_holes):
            raise FpdbHandPartial("Conflicting river summary")
        return text[:line.start(1)] + f"[{previous}] [{cards[4]}]" + text[line.end(1):]

    def markStreets(self, hand: Hand) -> None:
        """Reads player stack information from the hand text and updates the hand object.

        Extracts seat, player name, cash, sitout status, and bounty for each player before the summary section.

        Args:
            hand ("Hand"): The hand object to update with player stack information.

        Returns:
            None
        """
        # There is no marker between deal and draw in Stars single draw games
        #  this upsets the accounting, incorrectly sets handsPlayers.cardxx and
        #  in consequence the mucked-display is incorrect.
        # Attempt to fix by inserting a DRAW marker into the hand text attribute

        if hand.gametype["category"] in ("27_1draw", "fivedraw") and "*** DRAW ***" not in hand.handText:
            # Stars single-draw hands have no marker between the deal and the draw,
            # which upsets the accounting and incorrectly sets HandsPlayers.cardxx
            # (and the replayer never updates the hand after the draw). Insert a
            # "*** DRAW ***" marker before the FIRST discard/stand-pat line so the
            # draw round becomes its own street. The previous greedy split matched
            # from the start of the text and prepended the marker uselessly.
            hand.handText = re.sub(
                r"(?m)^([^\n]*?(?: stands pat|: discards))",
                r"*** DRAW ***\n\1",
                hand.handText,
                count=1,
            )

        # PREFLOP = ** Dealing down cards **
        # This re fails if,  say, river is missing; then we don't get the ** that starts the river.
        if hand.gametype["split"]:
            rit_pattern = (
                RIT_PREFLOP_PATTERN
                + RIT_FIRST_FLOP_PATTERN
                + RIT_SECOND_FLOP_PATTERN
                + RIT_FIRST_TURN_PATTERN
                + RIT_SECOND_TURN_PATTERN
                + RIT_FIRST_RIVER_PATTERN
                + RIT_SECOND_RIVER_PATTERN
            )
            m = re.search(rit_pattern, hand.handText, re.DOTALL)
        elif hand.gametype["base"] in ("hold"):
            if self.siteId == SITE_BOVADA:
                m = re.search(
                    r"\*\*\* HOLE CARDS \*\*\*(?P<PREFLOP>(.+(?P<FLOPET>\[\S\S\]))?.+(?=\*\*\* FLOP \*\*\*)|.+)"
                    r"(\*\*\* FLOP \*\*\*(?P<FLOP> (\[\S\S\] )?\[(\S\S ?)?\S\S \S\S\].+(?=\*\*\* TURN \*\*\*)|.+))?"
                    r"(\*\*\* TURN \*\*\* \[\S\S \S\S \S\S\] (?P<TURN>\[\S\S\].+(?=\*\*\* RIVER \*\*\*)|.+))?"
                    r"(\*\*\* RIVER \*\*\* \[\S\S \S\S \S\S\]? \[?\S\S\] (?P<RIVER>\[\S\S\].+))?",
                    hand.handText,
                    re.DOTALL,
                )
            else:
                pattern = (
                    PREFLOP_PATTERN
                    + FLOP_PATTERN
                    + TURN_PATTERN
                    + RIVER_PATTERN
                    + FIRST_FLOP_PATTERN
                    + FIRST_TURN_PATTERN
                    + FIRST_RIVER_PATTERN
                    + SECOND_FLOP_PATTERN
                    + SECOND_TURN_PATTERN
                    + SECOND_RIVER_PATTERN
                )
                street_text = self._normalize_missing_river(hand) if hand.gametype["category"] == "6_omahahi" else hand.handText
                m = re.search(pattern, street_text, re.DOTALL)
        elif hand.gametype["base"] in ("stud"):
            m = re.search(
                r"(?P<ANTES>.+(?=\*\*\* 3rd STREET \*\*\*)|.+)"
                r"(\*\*\* 3rd STREET \*\*\*(?P<THIRD>.+(?=\*\*\* 4th STREET \*\*\*)|.+))?"
                r"(\*\*\* 4th STREET \*\*\*(?P<FOURTH>.+(?=\*\*\* 5th STREET \*\*\*)|.+))?"
                r"(\*\*\* 5th STREET \*\*\*(?P<FIFTH>.+(?=\*\*\* 6th STREET \*\*\*)|.+))?"
                r"(\*\*\* 6th STREET \*\*\*(?P<SIXTH>.+(?=\*\*\* RIVER \*\*\*)|.+))?"
                r"(\*\*\* RIVER \*\*\*(?P<SEVENTH>.+))?",
                hand.handText,
                re.DOTALL,
            )
        elif hand.gametype["base"] in ("draw"):
            if hand.gametype["category"] in ("27_1draw", "fivedraw"):
                m = re.search(
                    r"(?P<PREDEAL>.+(?=\*\*\* DEALING HANDS \*\*\*)|.+)"
                    r"(\*\*\* DEALING HANDS \*\*\*(?P<DEAL>.+(?=\*\*\* DRAW \*\*\*)|.+))?"
                    r"(\*\*\* DRAW \*\*\*(?P<DRAWONE>.+))?",
                    hand.handText,
                    re.DOTALL,
                )
            else:
                m = re.search(
                    r"(?P<PREDEAL>.+(?=\*\*\* DEALING HANDS \*\*\*)|.+)"
                    r"(\*\*\* DEALING HANDS \*\*\*(?P<DEAL>.+(?=\*\*\* FIRST DRAW \*\*\*)|.+))?"
                    r"(\*\*\* FIRST DRAW \*\*\*(?P<DRAWONE>.+(?=\*\*\* SECOND DRAW \*\*\*)|.+))?"
                    r"(\*\*\* SECOND DRAW \*\*\*(?P<DRAWTWO>.+(?=\*\*\* THIRD DRAW \*\*\*)|.+))?"
                    r"(\*\*\* THIRD DRAW \*\*\*(?P<DRAWTHREE>.+))?",
                    hand.handText,
                    re.DOTALL,
                )
        log.debug("type: %s, value: %s", type(m), m)
        if m is None:
            raise FpdbHandPartial("Could not identify hand streets")
        mg = m.groupdict()
        log.debug("type mg: %s, value: %s", type(mg), mg)
        hand.addStreets(m)
        if hand.gametype["base"] == "hold" and not hand.gametype["split"]:
            self._read_sequential_boards(hand)

    def _read_sequential_boards(self, hand: Hand) -> None:
        """Recover numbered streets when each run is printed in full in order."""
        pattern = re.compile(
            r"(?ms)^\*\*\* (FIRST|SECOND) (FLOP|TURN|RIVER) \*\*\*([^\n]*)(\n.*?)(?=^\*\*\*|\Z)"
        )
        sections = list(pattern.finditer(hand.handText))
        runs = [m[1] for m in sections]
        if set(runs) != {"FIRST", "SECOND"} or runs != sorted(runs):
            return
        # A second board followed by betting can describe a shared double
        # board. Leave that layout to the existing split-hand parser.
        if any(self.re_action.search(m[4]) or self.re_uncalled.search(m[4]) for m in sections if m[1] == "SECOND"):
            return
        for section in sections:
            # Street captures used by readCommunityCards begin with the newly
            # dealt cards, followed by that street's actions.
            cards = re.findall(r"\[([^\]]+)\]", section[3])
            if not cards:
                continue
            street = section[2]
            run = "1" if section[1] == "FIRST" else "2"
            hand.streets[street] = ""
            hand.streets[street + run] = f" [{cards[-1]}]{section[4]}"

    def readCommunityCards(
        self,
        hand: Hand,
        street: str,
    ) -> None:
        """Reads and sets community cards for a given street in the hand.

        Extracts community cards from the hand text for the specified street and updates the hand object, handling run-it-twice scenarios.

        Args:
            hand ("Hand"): The hand object to update with community cards.
            street (str): The street name to extract community cards for.

        Returns:
            None

        Raises:
            FpdbHandPartial: If a blank community card is detected.
        """
        # street has been matched by markStreets, so exists in this hand
        if self.re_empty_card.search(hand.streets[street]):
            # PokerStars sometimes omits a community card on the street line but
            # still lists the full board in the SUMMARY — recover it from there.
            recovered = self._recover_board_from_summary(hand, street)
            if recovered:
                hand.setCommunityCards(street, recovered)
                log.info("Recovered blank %s card from SUMMARY board: %s", street, recovered)
                if street in {"FLOP1", "TURN1", "RIVER1", "FLOP2", "TURN2", "RIVER2"}:
                    hand.runItTimes = 2
                return
            msg = "Blank community card"
            raise FpdbHandPartial(msg)
        if (
            street != "FLOPET" or hand.streets.get("FLOP") is None
        ):  # a list of streets which get dealt community cards (i.e. all but PREFLOP)
            if m2 := self.re_board2.search(hand.streets[street]):
                hand.setCommunityCards(
                    street,
                    [m2.group("C1"), m2.group("C2"), m2.group("C3")],
                )
            else:
                m = self.re_board.search(hand.streets[street])
                if m is None:
                    raise FpdbHandPartial("Could not identify community cards")
                hand.setCommunityCards(street, m.group("CARDS").split(" "))
        if street in {"FLOP1", "TURN1", "RIVER1", "FLOP2", "TURN2", "RIVER2"}:
            hand.runItTimes = 2

    def _recover_board_from_summary(self, hand: Hand, street: str):
        """Return the community card(s) for a street from the SUMMARY Board line,
        used when the street line itself has a blank card. Returns None if the
        board cannot supply the needed cards (genuinely incomplete)."""
        m = self.re_board_summary.search(hand.handText)
        if not m:
            return None
        cards = m.group("CARDS").split()
        slices = {"FLOP": (0, 3), "TURN": (3, 4), "RIVER": (4, 5)}
        start, end = slices.get(street, (None, None))
        if start is None or end is None or len(cards) < end:
            return None
        recovered = cards[start:end]
        return recovered if all(recovered) else None

    def readSTP(self, hand: Hand) -> None:
        """Reads STP (Side Pot) information from the hand text and updates the hand object.

        Searches for the STP amount in the hand text and adds it to the hand object if found.

        Args:
            hand ("Hand"): The hand object to update with STP information.

        Returns:
            None
        """
        if m := self.re_stp.search(hand.handText):
            hand.addSTP(m.group("AMOUNT"))

    def readAntes(self, hand: Hand) -> None:
        """Reads ante information from the hand text and updates the hand object.

        Extracts ante amounts for each player and adds them to the hand object.

        Args:
            hand ("Hand"): The hand object to update with ante information.

        Returns:
            None
        """
        log.debug("reading antes")
        m = self.re_antes.finditer(hand.handText)
        for player in m:
            hand.addAnte(
                player.group("PNAME"),
                self.clearMoneyString(player.group("ANTE")),
            )

    def readBringIn(self, hand: Hand) -> None:
        """Reads bring-in bet information from the hand text and updates the hand object.

        Searches for the bring-in bet in the hand text and adds it to the hand object if found.

        Args:
            hand ("Hand"): The hand object to update with bring-in information.

        Returns:
            None
        """
        if m := self.re_bring_in.search(hand.handText, re.DOTALL):
            hand.addBringIn(m.group("PNAME"), self.clearMoneyString(m.group("BRINGIN")))  # type: ignore[attr-defined]

    def readBlinds(self, hand: Hand) -> None:
        """Reads blind and straddle information from the hand text and updates the hand object.

        Extracts small blind, big blind, dead blinds, straddle, and button blind postings from the hand text and adds them to the hand object.

        Args:
            hand ("Hand"): The hand object to update with blind information.

        Returns:
            None
        """
        live_blind = True
        for a in self.re_post_sb.finditer(hand.handText):
            if live_blind:
                hand.addBlind(
                    a.group("PNAME"),
                    "small blind",
                    self.clearMoneyString(a.group("SB")),
                )
                live_blind = False
            else:
                names = [p[1] for p in hand.players]
                if "Big Blind" in names or "Small Blind" in names or "Dealer" in names:
                    hand.addBlind(
                        a.group("PNAME"),
                        "small blind",
                        self.clearMoneyString(a.group("SB")),
                    )
                else:
                    # Post dead blinds as ante
                    hand.addBlind(
                        a.group("PNAME"),
                        "secondsb",
                        self.clearMoneyString(a.group("SB")),
                    )
        for a in self.re_post_bb.finditer(hand.handText):
            hand.addBlind(
                a.group("PNAME"),
                "big blind",
                self.clearMoneyString(a.group("BB")),
            )
        for a in self.re_post_both.finditer(hand.handText):
            hand.addBlind(
                a.group("PNAME"),
                "both",
                self.clearMoneyString(a.group("SBBB")),
            )
        for a in self.re_post_straddle.finditer(hand.handText):
            hand.addBlind(
                a.group("PNAME"),
                "straddle",
                self.clearMoneyString(a.group("STRADDLE")),
            )
        for a in self.re_post_bub.finditer(hand.handText):
            hand.addBlind(
                a.group("PNAME"),
                "button blind",
                self.clearMoneyString(a.group("BUB")),
            )

    def readHoleCards(self, hand: Hand) -> None:
        """Reads and sets hole cards for each player from the hand text.

        Extracts hero and player hole cards for each street, handling special cases for stud games and updating the hand object accordingly.

        Args:
            hand ("Hand"): The hand object to update with hole card information.

        Returns:
            None
        """
        #    streets PREFLOP, PREDRAW, and THIRD are special cases beacause
        #    we need to grab hero's cards
        for street in ("PREFLOP", "DEAL"):
            if street in hand.streets:
                m = self.re_hero_cards.finditer(hand.streets[street])
                # Some PokerStars 5-card-draw hands have no "*** DRAW ***" separator,
                # so the post-draw "Dealt to X [kept] [drawn]" line lands in the DEAL
                # section next to the initial deal. Capture the first (initial) deal on
                # this street and route any later draw lines (those with OLDCARDS) to the
                # following draw streets, so they don't clobber the original starting hand.
                draw_streets = [
                    s for s in getattr(hand, "holeStreets", []) if s not in ("PREFLOP", "DEAL")
                ]
                # Embedded draw lines are interleaved by player. A single
                # counter assigns the second player's first draw to round two.
                next_draw: dict[str, int] = {}
                seen_initial = False
                for found in m:
                    player = found.group("PNAME")
                    if "cards" in found.group("NEWCARDS"):
                        continue
                    newcards = found.group("NEWCARDS").split(" ")
                    oldcards = found.group("OLDCARDS")
                    if oldcards is None:
                        # Each initial private deal is evidence. Multiple players
                        # must remain visible to the identity conflict check.
                        if not seen_initial:
                            hand.hero = player
                        hand.addHoleCards(
                            street,
                            player,
                            closed=newcards,
                            shown=False,
                            mucked=False,
                            dealt=True,
                        )
                        seen_initial = True
                    elif draw_streets:
                        # An embedded draw line: store the kept/drawn cards on the
                        # appropriate draw street instead of overwriting the deal.
                        target = self._next_embedded_draw_street(draw_streets, next_draw, player)
                        kept, newcards = self._draw_cards(
                            hand, target, player, oldcards.split(" ") if oldcards else [], newcards
                        )
                        hand.addHoleCards(
                            target,
                            player,
                            open=newcards,
                            closed=kept,
                            shown=False,
                            mucked=False,
                            dealt=False,
                        )
                    else:
                        # No draw street is available for this replacement.
                        # It cannot establish or change the initial Hero.
                        hand.addHoleCards(
                            street,
                            player,
                            closed=newcards,
                            shown=False,
                            mucked=False,
                            dealt=False,
                        )

        for street, text in list(hand.streets.items()):
            log.debug("text: %s", text)
            log.debug("hand.streets items: %s", list(hand.streets.items()))
            if not text or street in ("PREFLOP", "DEAL"):
                continue  # already done these

            # PokerStars Stud/Razz prints the cumulative cards already dealt
            # in brackets, then (on FOURTH–SIXTH) the newly exposed card after
            # the bracket, e.g. ``[2h 3d 7s] 4c``. Those bracketed cards are
            # not all public. Preserve only this street's explicit upcard and
            # the original downcards. SEVENTH is private unless the parser has
            # an explicit shared-card representation; never promote its token
            # to an upcard here.
            stud_street_cards = self._studCumulativeStreetCards(hand, street, text)

            m = self.re_hero_cards.finditer(hand.streets[street])
            for found in m:
                player = found.group("PNAME")
                newcards = [] if found.group("NEWCARDS") is None else found.group("NEWCARDS").split(" ")
                oldcards = [] if found.group("OLDCARDS") is None else found.group("OLDCARDS").split(" ")

                if self._addStudStreetCards(hand, street, player, newcards, stud_street_cards):
                    continue
                oldcards, newcards = self._draw_cards(hand, street, player, oldcards, newcards)
                hand.addHoleCards(
                    street,
                    player,
                    open=newcards,
                    closed=oldcards,
                    shown=False,
                    mucked=False,
                    dealt=False,
                )

    @staticmethod
    def _next_embedded_draw_street(streets: list[str], counters: dict[str, int], player: str) -> str:
        index = counters.get(player, 0)
        if index >= len(streets):
            raise FpdbHandPartial("Too many embedded draws for a player")
        counters[player] = index + 1
        return streets[index]

    @staticmethod
    def _draw_cards(hand, street, player, kept, newcards):
        """Use shared exchange validation for explicit draw card lines."""
        size = len(kept) + len(newcards)
        if not kept or not newcards or getattr(hand, "gametype", {}).get("base") != "draw" or size not in (4, 5):
            return kept, newcards
        try:
            exchange = reconstruct_exchange(
                DrawExchangeKey(str(hand.handid), hand.gametype["category"], player, street),
                count=len(newcards), hand_size=size, kept=tuple(kept), replacements=tuple(newcards),
            )
        except ValueError as exc:
            raise FpdbHandPartial("Conflicting PokerStars draw cards") from exc
        from fpdb_3_legacy.draw_replacement_storage import STREETS

        if street in STREETS:
            key = (street, player)
            previous = hand.drawReplacementEvidence.get(key)
            if previous is not None and previous != exchange.replacements:
                raise FpdbHandPartial("Conflicting PokerStars draw replacements")
            hand.drawReplacementEvidence[key] = exchange.replacements
        return list(exchange.kept), list(exchange.replacements)

    def _addStudStreetCards(self, hand, street, player, newcards, cumulative_cards) -> bool:
        """Store Stud cards with the street-local visibility from the source line."""
        if player in cumulative_cards:
            opened, closed = cumulative_cards[player]
            hand.addHoleCards(street, player, open=opened, closed=closed, shown=False, mucked=False, dealt=False)
            return True
        if street == "THIRD" and len(newcards) == STUD_HOLE_CARDS_COUNT:
            hand.hero = player
            hand.dealt.add(player)
            hand.addHoleCards(
                street,
                player,
                closed=newcards[:2],
                open=[newcards[2]],
                shown=False,
                mucked=False,
                dealt=False,
            )
            return True
        return False

    def _studCumulativeStreetCards(self, hand: Hand, street: str, text: str) -> dict[str, tuple[list[str], list[str]]]:
        """Normalize cumulative PokerStars Stud deal lines into street-local cards."""
        gametype = getattr(hand, "gametype", None)
        if not isinstance(gametype, dict) or gametype.get("base") != "stud":
            return {}
        is_final_stud_street = street in {"SEVENTH", "RIVER"}
        cumulative_re = re.compile(
            r"^Dealt to (?P<PNAME>.+?) \[(?P<CUMULATIVE>[^\]]*)\]"
            r"(?: \[(?P<BRACKET_NEW>[^\]]*)\]| (?P<NEW>[2-9TJQKA][cdhs]))?\s*$",
            re.MULTILINE,
        )
        result: dict[str, tuple[list[str], list[str]]] = {}
        for match in cumulative_re.finditer(text):
            player = match.group("PNAME")
            new_card = match.group("BRACKET_NEW") or match.group("NEW")
            # Single-bracket THIRD lines already have established semantics.
            if new_card is None and not is_final_stud_street:
                continue
            if street == "THIRD":
                closed = match.group("CUMULATIVE").split()
            elif is_final_stud_street:
                # The optional trailing card on RIVER is a known downcard.
                # Keep only that new card in this street's private slot; the
                # cumulative bracket repeats earlier cards and must not be
                # copied into SEVENTH or they are lost/duplicated downstream.
                closed = [new_card] if new_card and new_card in {"0x", "Xx", "X", "Null", "null"} else []
                if new_card and re.fullmatch(r"[2-9TJQKA][cdhs]", new_card):
                    closed = [new_card]
            else:
                prior = hand.holecards.get("THIRD", {}).get(player)
                closed = list(prior[1]) if isinstance(prior, (tuple, list)) and len(prior) > 1 else []
            opened = [new_card] if new_card and not is_final_stud_street else []
            result[player] = (opened, closed)
        return result

    def _processAction(self, action: re.Match, hand: Hand, street: str) -> None:
        """Processes a single betting action and updates the hand object.

        Interprets the action type and delegates to the appropriate hand method to record the action for the specified street.

        Args:
            action (re.Match): The regex match object containing action details.
            hand ("Hand"): The hand object to update with the action.
            street (str): The street name where the action occurred.

        Returns:
            None
        """
        atype = action["ATYPE"]
        pname = action["PNAME"]

        if atype == " folds":
            hand.addFold(street, pname)
        elif atype == " checks":
            hand.addCheck(street, pname)
        elif atype == " calls":
            hand.addCall(street, pname, self.clearMoneyString(action["BET"]))
        elif atype == " raises":
            self._processRaise(action, hand, street, pname)
        elif atype == " bets":
            hand.addBet(street, pname, self.clearMoneyString(action["BET"]))
        elif atype == " discards":
            hand.addDiscard(street, pname, action["BET"], action["CARDS"])
        elif atype == " stands pat":
            hand.addStandsPat(street, pname, action["CARDS"])
        else:
            log.debug("Unimplemented readAction: %r %r", pname, atype)

    def _processRaise(self, action: re.Match, hand: Hand, street: str, pname: str) -> None:
        """Processes a raise action and updates the hand object.

        Determines the type of raise (to amount or call and raise) and records it for the specified street and player.

        Args:
            action (re.Match): The regex match object containing raise details.
            hand ("Hand"): The hand object to update with the raise action.
            street (str): The street name where the raise occurred.
            pname (str): The player name performing the raise.

        Returns:
            None
        """
        if action["BETTO"] is not None:
            hand.addRaiseTo(street, pname, self.clearMoneyString(action["BETTO"]))
        elif action["BET"] is not None:
            hand.addCallandRaise(street, pname, self.clearMoneyString(action["BET"]))

    def readAction(self, hand: Hand, street: str) -> None:
        """Reads and processes betting actions for a given street in the hand.

        Extracts and records all player actions for the specified street, including folds, checks, calls, raises, bets, discards, and stands pat. Also detects and handles uncalled bets and walk scenarios.

        Args:
            hand ("Hand"): The hand object to update with action information.
            street (str): The street name to process actions for.

        Returns:
            None
        """
        # A split hand deals two boards and bets them together. PokerStars
        # writes the street's betting lines after the second board's line, so
        # the plain street reads them below and a numbered board street would
        # read the very same lines again: its own block carries the cards alone,
        # and readCommunityCards has already taken those.
        if hand.gametype["split"] and street[-1:].isdigit() and street[:-1] in hand.communityStreets:
            return

        s = f"{street}2" if hand.gametype["split"] and street in hand.communityStreets else street
        if not hand.streets[s]:
            return

        # Process all actions
        m = self.re_action.finditer(hand.streets[s])
        for action in m:
            self._processAction(action, hand, street)

        # Process uncalled bets
        if uncalled_match := self.re_uncalled.search(hand.streets[s]):
            uncalled_player = uncalled_match.group("PNAME").strip()  # Remove leading/trailing spaces
            uncalled_amount = uncalled_match.group("BET")
            log.info("Processing uncalled bet: %s -> %s", uncalled_player, uncalled_amount)
            hand.addUncalled(street, uncalled_player, uncalled_amount)

    def readShowdownActions(self, hand: Hand) -> None:
        """Reads showdown actions from the hand text and updates the hand object.

        Extracts shown cards for each player at showdown and adds them to the hand object.

        Args:
            hand ("Hand"): The hand object to update with showdown card information.

        Returns:
            None
        """
        for shows in self.re_showdown_action.finditer(hand.handText):
            cards = shows.group("CARDS").split(" ")
            hand.addShownCards(cards, shows.group("PNAME"))  # type: ignore[attr-defined]

    def _processProgressiveBounties(self, hand: Hand) -> None:
        """Processes progressive knockout bounties and updates the hand object.

        Calculates progressive bounty amounts for each player, sets end bounty values, and updates the hand's progressive status and koCounts.

        Args:
            hand ("Hand"): The hand object to update with progressive bounty information.

        Returns:
            None
        """
        ko_amounts = {}

        for a in self.re_progressive.finditer(hand.handText):
            if a.group("PNAME") not in ko_amounts:
                ko_amounts[a.group("PNAME")] = Decimal("0")
            ko_amounts[a.group("PNAME")] += 100 * Decimal(a.group("AMT"))
            hand.endBounty[a.group("PNAME")] = 100 * Decimal(a.group("ENDAMT"))
            hand.isProgressive = True

        if hand.koBounty > 0:
            m = self.re_winning_rank_one.search(hand.handText)
            winner = m.group("PNAME") if m else None

            for pname, amount in list(ko_amounts.items()):
                if pname == winner:
                    hand.koCounts[pname] = (amount + hand.endBounty[pname]) / Decimal(hand.koBounty)  # type: ignore[assignment]
                else:
                    hand.koCounts[pname] = amount / Decimal(hand.koBounty)  # type: ignore[assignment]

    def _processRegularBounties(self, hand: Hand) -> None:
        """Processes regular knockout bounties and updates the hand object.

        Iterates through bounty matches in the hand text, handling split and single bounties, and updates the koCounts for each player.

        Args:
            hand ("Hand"): The hand object to update with regular bounty information.

        Returns:
            None
        """
        for a in self.re_bounty.finditer(hand.handText):
            if a["SPLIT"] == "split":
                self._processSplitBounty(hand, a)
            else:
                self._processSingleBounty(hand, a)

    def _processSplitBounty(self, hand: Hand, match: re.Match) -> None:
        """Processes split knockout bounties and updates the hand object.

        Splits the bounty among multiple players listed in the match and updates their koCounts accordingly.

        Args:
            hand ("Hand"): The hand object to update with split bounty information.
            match (re.Match): The regex match object containing player names.

        Returns:
            None
        """
        pnames = match["PNAME"].split(", ")
        for pname in pnames:
            if pname not in hand.koCounts:
                hand.koCounts[pname] = 0
            hand.koCounts[pname] += Decimal("1") / Decimal(len(pnames))  # type: ignore[assignment]

    def _processSingleBounty(self, hand: Hand, match: re.Match) -> None:
        """Processes a single knockout bounty and updates the hand object.

        Increments the koCounts for the player listed in the match to reflect a single bounty win.

        Args:
            hand ("Hand"): The hand object to update with single bounty information.
            match (re.Match): The regex match object containing the player name.

        Returns:
            None
        """
        pname = match["PNAME"]
        if pname not in hand.koCounts:
            hand.koCounts[pname] = 0
        hand.koCounts[pname] += 1

    def _recordTourneyResult(
        self,
        hand: Hand,
        player_name: str,
        rank: int,
        winnings: Decimal | None = None,
        winnings_currency: str | None = None,
    ) -> None:
        """Store a tournament result found in a hand history.

        PokerStars often writes only elimination lines in the hand history, and
        keeps the monetary result in a separate tournament summary. Keep the rank
        even when winnings are unknown so tournament wins/losses are not silently
        lost during hand imports.
        """
        hand.tourneyRanks[player_name] = rank
        if winnings is not None:
            hand.tourneyWinnings[player_name] = int(winnings * 100)
            hand.tourneyWinningsCurrency[player_name] = winnings_currency or hand.gametype.get("currency")

    def _readTourneyRanks(self, hand: Hand) -> None:
        """Read PokerStars tournament finish ranks from a hand history."""
        if not isinstance(getattr(hand, "tourneyRanks", None), dict):
            hand.tourneyRanks = {}
        if not isinstance(getattr(hand, "tourneyWinnings", None), dict):
            hand.tourneyWinnings = {}
        if not isinstance(getattr(hand, "tourneyWinningsCurrency", None), dict):
            hand.tourneyWinningsCurrency = {}

        for match in self.re_winning_rank_one.finditer(hand.handText):
            self._recordTourneyResult(
                hand,
                match.group("PNAME"),
                1,
                Decimal(self.clearMoneyString(match.group("AMT"))),
                hand.gametype.get("currency"),
            )

        for match in self.re_winning_rank_other.finditer(hand.handText):
            self._recordTourneyResult(
                hand,
                match.group("PNAME"),
                int(match.group("RANK")),
                Decimal(self.clearMoneyString(match.group("AMT"))),
                hand.gametype.get("currency"),
            )

        for match in self.re_rank_other.finditer(hand.handText):
            self._recordTourneyResult(hand, match.group("PNAME"), int(match.group("RANK")))

        # Heads-up finish lines usually name only the runner-up. If the current
        # hand has exactly one remaining unranked player, that player won.
        if 2 in hand.tourneyRanks.values() and 1 not in hand.tourneyRanks.values():
            current_players = [player[1] for player in hand.players]
            unranked_players = [player for player in current_players if player not in hand.tourneyRanks]
            if len(unranked_players) == 1:
                self._recordTourneyResult(hand, unranked_players[0], 1)

    def readTourneyResults(self, hand: Hand) -> None:
        """Reads tournament results and updates bounty information for the hand.

        Determines whether the hand contains progressive or regular bounties and processes them accordingly to update player KO counts.

        Args:
            hand ("Hand"): The hand object to update with tournament results.

        Returns:
            None
        """
        if self.re_bounty.search(hand.handText) is None:
            self._processProgressiveBounties(hand)
        else:
            self._processRegularBounties(hand)
        self._readTourneyRanks(hand)

    def _calculateBovadaAdjustments(self, hand: Hand) -> tuple[bool, bool, Decimal, Decimal]:
        """Calculates Bovada-specific adjustments for pot collection scenarios.

        Determines if a hand contains Bovada walk scenarios and calculates necessary adjustments for blinds and pot amounts.

        Args:
            hand ("Hand"): The hand object to analyze for Bovada adjustments.

        Returns:
        tuple[bool, bool, Decimal, Decimal]: Flags and adjustment values for Bovada walk scenarios.
        """
        acts = hand.actions.get("PREFLOP")
        bovada_uncalled_v1, bovada_uncalled_v2 = False, False
        blindsantes, adjustment = Decimal("0"), Decimal("0")

        names = [p[1] for p in hand.players]
        if (
            ("Big Blind" in names or "Small Blind" in names or "Dealer" in names or self.siteId == SITE_MERGE)
            and acts is not None
            and all(a[1] == "folds" for a in acts)
        ):
            blinds_antes = hand.actions.get("BLINDSANTES") or []
            if any(sum(a[1] == kind for a in blinds_antes) > 1 for kind in ("small blind", "big blind")):
                return False, False, blindsantes, adjustment
            m0 = self.re_uncalled.search(hand.handText)
            if m0 and Decimal(m0.group("BET")) == Decimal(hand.bb):
                bovada_uncalled_v2 = True
            elif m0 is None:
                bovada_uncalled_v1 = True
                has_sb = any(a[1] == "small blind" for a in blinds_antes)
                adjustment = (Decimal(hand.bb) - Decimal(hand.sb)) if has_sb else Decimal(hand.bb)
                blindsantes = sum((Decimal(a[2]) for a in blinds_antes), Decimal("0"))

        return bovada_uncalled_v1, bovada_uncalled_v2, blindsantes, adjustment

    def _addCollectPotWithAdjustment(
        self,
        hand: Hand,
        match: re.Match,
        adjustments: tuple[bool, bool, Decimal, Decimal],
    ) -> None:
        """Adds pot collection information to the hand object, applying Bovada-specific adjustments.

        Adjusts the collected pot amount for Bovada walk scenarios and updates the hand object with the correct value.

        Args:
            hand ("Hand"): The hand object to update with pot collection information.
            match (re.Match): The regex match object containing pot and player details.
            adjustments (tuple[bool, bool, Decimal, Decimal]): Flags and adjustment values for Bovada walk scenarios.

        Returns:
            None
        """
        bovada_uncalled_v1, bovada_uncalled_v2, blindsantes, adjustment = adjustments
        pot = self.clearMoneyString(match["POT"])
        player = match["PNAME"]

        if bovada_uncalled_v1 and Decimal(pot) == (Decimal(blindsantes) + Decimal(hand.pot.stp)):
            hand.addCollectPot(player=player, pot=str(Decimal(pot) - adjustment))
        elif bovada_uncalled_v2:
            hand.addCollectPot(player=player, pot=str(Decimal(pot) * 2))
        else:
            hand.addCollectPot(player=player, pot=pot)

    def _addCashOutPotWithAdjustment(
        self,
        hand: Hand,
        match: re.Match,
        adjustments: tuple[bool, bool, Decimal, Decimal],
    ) -> None:
        """Adds cash out pot collection information to the hand object, applying adjustments.

        Uses addCashOutPot instead of addCollectPot to avoid affecting totalcollected
        and breaking rake calculations.

        Args:
            hand ("Hand"): The hand object to update with cash out collection information.
            match (re.Match): The regex match object containing pot and player details.
            adjustments (tuple[bool, bool, float, float]): Flags and adjustment values for walk scenarios.
        Returns:
            None
        """
        bovada_uncalled_v1, bovada_uncalled_v2, blindsantes, adjustment = adjustments
        pot = self.clearMoneyString(match["POT"])
        player = match["PNAME"]
        if bovada_uncalled_v1 and Decimal(pot) == (Decimal(blindsantes) + Decimal(hand.pot.stp)):
            hand.addCashOutPot(player=player, pot=str(Decimal(pot) - adjustment))
        elif bovada_uncalled_v2:
            hand.addCashOutPot(player=player, pot=str(Decimal(pot) * 2))
        else:
            hand.addCashOutPot(player=player, pot=pot)

    def readCollectPot(self, hand: Hand) -> None:
        """Reads pot collection information from the hand text and updates the hand object.

        Processes all pot collections for the hand, applying Bovada-specific adjustments and handling walk scenarios and cash out fees.

        Args:
            hand ("Hand"): The hand object to update with pot collection information.

        Returns:
            None
        """
        # Bovada walks are calculated incorrectly in converted PokerStars hands
        adjustments = self._calculateBovadaAdjustments(hand)

        i = 0
        pre, post = hand.handText.split("*** SUMMARY ***")
        hand.cashedOut = self.re_cashed_out.search(pre) is not None

        # Walk scenarios are already detected in readAction

        # Players who cashed out: PokerStars does not award them the showdown
        # pot ("pot not awarded as player cashed out"), so the cash-out amount
        # is their only collection. Counting the SUMMARY "won (...)" line on top
        # of the cash-out double-counts their winnings (GitHub issue #98).
        cashed_out_players = {m.group("PNAME") for m in self.re_collect_pot3.finditer(hand.handText)}

        processed_cashout_matches = False

        if hand.runItTimes == 0:
            # Process normal pot collections even for cash out hands
            # The cash out itself doesn't affect the main pot calculation
            if self.re_collect_pot3.search(hand.handText):
                for m in self.re_collect_pot3.finditer(hand.handText):
                    self._addCashOutPotWithAdjustment(hand, m, adjustments)
                    i += 1
                    processed_cashout_matches = True
            for m in self.re_collect_pot.finditer(post):
                if m.group("PNAME") in cashed_out_players:
                    log.info(
                        "Skipping SUMMARY collection for cashed-out player %s (pot not awarded)",
                        m.group("PNAME"),
                    )
                    continue
                self._addCollectPotWithAdjustment(hand, m, adjustments)
                i += 1

        if i == 0:
            log.info("Processing collections from pre-summary section")
            for m in self.re_collect_pot2.finditer(pre):
                player = m.group("PNAME")
                pot_amount = Decimal(m.group("POT").replace(",", ""))
                log.info("Found collection: %s -> %s", player, pot_amount)
                self._addCollectPotWithAdjustment(hand, m, adjustments)
                i += 1

        # Handle cash out with fee pattern (always check, regardless of i)
        for m in self.re_collect_pot3.finditer(pre):
            player = m.group("PNAME")
            pot_amount = Decimal(m.group("POT").replace(",", ""))
            fee_amount = Decimal(m.group("FEE").replace(",", "")) if m.group("FEE") is not None else None
            log.info("Found cash out collection: %s -> %s (fee: %s)", player, pot_amount, fee_amount)

            # Store cash out fee information for statistics/logging
            # Fee is not added to collected pot as it's taken by the site
            if not hasattr(hand, "cashOutFees"):
                hand.cashOutFees = {}
            if fee_amount is not None:
                hand.cashOutFees[player] = fee_amount

            if not processed_cashout_matches:
                self._addCashOutPotWithAdjustment(hand, m, adjustments)
                i += 1

    def readShownCards(self, hand: Hand) -> None:
        """Reads shown and mucked cards from the hand text and updates the hand object.

        Extracts revealed cards for each player, including shown and mucked cards, and adds them to the hand object with appropriate flags.

        Args:
            hand ("Hand"): The hand object to update with shown and mucked card information.

        Returns:
            None
        """
        if self.siteId == SITE_MERGE:
            re_revealed_cards = re.compile(
                r"Dealt to {PLYR}(?: \[(?P<OLDCARDS>.+?)\])?( \[(?P<NEWCARDS>.+?)\])".format(**self.substitutions),
                re.MULTILINE,
            )
            m = re_revealed_cards.finditer(hand.handText)
            for found in m:
                cards = found.group("NEWCARDS").split(" ")
                hand.addShownCards(  # type: ignore[attr-defined]
                    cards=cards,
                    player=found.group("PNAME"),
                    shown=True,
                    mucked=False,
                )

        for shown_match in self.re_shown_cards.finditer(hand.handText):
            if shown_match.group("CARDS") is not None:
                cards = shown_match.group("CARDS")
                cards = cards.split(
                    " ",
                )  # needs to be a list, not a set--stud needs the order
                string = shown_match.group("STRING")
                if shown_match.group("STRING2"):
                    string += "|" + shown_match.group("STRING2")

                (shown, mucked) = (False, False)
                if shown_match.group("SHOWED") == "showed":
                    shown = True
                elif shown_match.group("SHOWED") == "mucked":
                    mucked = True

                # print "DEBUG: hand.addShownCards(%s, %s, %s, %s)" %(cards, m.group('PNAME'), shown, mucked)
                hand.addShownCards(  # type: ignore[attr-defined]
                    cards=cards,
                    player=shown_match.group("PNAME"),
                    shown=shown,
                    mucked=mucked,
                    string=string,
                )

        # PokerStars Stud and Razz summary rows omit ``showed`` and only
        # provide the textual high/low result. Preserve that result so the
        # replayer can display both halves of a split hand.
        summary_re = getattr(self, "re_summary_showdown", None)
        if summary_re is not None:
            for summary_match in summary_re.finditer(hand.handText):
                hand.showdownStrings[summary_match.group("PNAME")] = summary_match.group("STRING")

    def _parseRakeAndPot(self, hand: Hand) -> None:
        """Parses rake and total pot information from the hand text and updates the hand object.

        Searches for explicit rake and pot values in the summary section, parses them, and sets them on the hand object. Marks rake as parsed to avoid recalculation.

        Args:
            hand ("Hand"): The hand object to update with rake and pot information.

        Returns:
            None
        """
        # Look for rake information in the summary section
        if rake_match := self.re_rake.search(hand.handText):
            # Extract pot and rake values
            total_pot_str = rake_match.group("POT").replace(",", "")
            rake_str = rake_match.group("RAKE").replace(",", "")

            try:
                total_pot, rake = self._parse_decimal_values(total_pot_str, rake_str)

                # Set the values on the hand object
                hand.totalpot = total_pot
                hand.rake = rake

                log.info("Parsed from hand text: Total pot=%s, Rake=%s", total_pot, rake)

                # Mark that rake was explicitly parsed (to avoid recalculation)
                hand.rake_parsed = True  # type: ignore[attr-defined]

            except (ValueError, TypeError) as e:
                log.warning("Failed to parse rake/pot values: %s", e)
        else:
            log.debug("No explicit rake information found in hand text")

    def _parse_decimal_values(self, total_pot_str: str, rake_str: str) -> tuple[Decimal, Decimal]:
        """Parses string representations of total pot and rake into Decimal values.

        Converts the provided pot and rake strings to Decimal objects for accurate financial calculations.

        Args:
            total_pot_str (str): String representation of the total pot amount.
            rake_str (str): String representation of the rake amount.

        Returns:
            tuple[Decimal, Decimal]: The total pot and rake as Decimal values.
        """
        total_pot = Decimal(total_pot_str)
        rake = Decimal(rake_str)
        return total_pot, rake

    def readSummaryInfo(self, summary_info_list: list[str]) -> bool:  # noqa: ARG002
        """Implement the abstract method from HandHistoryConverter."""
        # Add the actual implementation here, or use a placeholder if not needed
        log.info("Reading summary info for PokerStars.")
        return True

    @staticmethod
    def getTableTitleRe(
        game_type: str,
        table_name: str | None = None,
        tournament: str | None = None,
        table_number: str | None = None,
    ) -> str:
        """Generates a regular expression for matching PokerStars table titles.

        Returns a regex string for cash game or tournament table titles based on the provided game type and identifiers.

        Args:
            game_type (str): The type of game ("ring" or "tour").
            table_name (str | None): The name of the table for cash games.
            tournament (str | None): The tournament name for tournament games.
            table_number (str | None): The table number for tournament games.

        Returns:
            str: The regular expression string for matching table titles.
        """
        regex = re.escape(str(table_name))
        log.debug("Regex for cash game: %s", regex)

        if game_type == "tour":
            regex = f"{re.escape(str(tournament))} (Table|Tisch|Tavolo) {re.escape(str(table_number))}"
            log.debug("Regex for tournament: %s", regex)
            log.info(
                "Stars table_name=%r, tournament=%r, table_number=%r",
                table_name,
                tournament,
                table_number,
            )
            log.info("Stars returns: %r", regex)

        return regex
