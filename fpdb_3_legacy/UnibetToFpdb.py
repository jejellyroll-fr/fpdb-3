#!/usr/bin/env python
from __future__ import annotations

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
# import L10n
# _ = L10n.get_translation()
import datetime
import re
from dataclasses import replace
from decimal import Decimal
from typing import Any

from fpdb_3_legacy.hand_provenance import SourceKind, SourceReason, resolve_provenance
from fpdb_3_legacy.HandHistoryConverter import FpdbHandPartial, FpdbParseError, HandHistoryConverter
from fpdb_3_legacy.loggingFpdb import get_logger
from fpdb_3_legacy.parse_logging import scoped_private_hand_parse
from fpdb_3_legacy.UnibetSummary import power_spin_multiplier

# Unibet HH Format
log = get_logger("unibet_parser")


class _StreetMatch:
    """Small adapter so Hand.addStreets can consume explicit street slices."""

    def __init__(self, streets):
        self._streets = streets

    def groupdict(self):
        return self._streets


class Unibet(HandHistoryConverter):
    compiledPlayers: set[str] = set()
    # Class Variables

    sitename = "Unibet"
    filetype = "text"
    codepage = ("utf8", "cp1252", "ISO-8859-1")
    siteId = 30  # Needs to match id entry in Sites database
    sym = {
        "USD": r"\$",
        "CAD": r"C\$",
        "AUD": r"A\$",
        "T$": "",
        "EUR": "\xe2\x82\xac",
        "GBP": r"\£",
        "play": "",
        "INR": r"\₹",
        "CNY": r"\¥",
        "SEK": "kr",
        "NOK": "kr",
        "DKK": "kr",
        "PLN": "z\u0142",
        "HUF": "Ft",
    }  # ADD Euro, Sterling, etc HERE
    substitutions = {
        "LEGAL_ISO": "USD|EUR|GBP|CAD|AUD|SEK|NOK|DKK|PLN|HUF|FPP|SC|INR|CNY",  # legal ISO currency codes
        "LS": "\\$|\xe2\x82\xac|\u20ac|\\£|\u20b9|\\¥|kr|z\u0142|Ft|",  # legal currency symbols - Euro(cp1252, utf-8)
        "PLYR": r"\s?(?P<PNAME>.+?)",
        "CUR": "(\\$|\xe2\x82\xac|\u20ac||\\£|\u20b9|\\¥|)",
        "LSC": r"\$\xe2\x82\xac\u20ac\£\u20b9\¥krz\u0142Ft",
        "BRKTS": r"(\(button\) |\(small blind\) |\(big blind\) |\(button blind\) |\(button\) \(small blind\) |\(small blind/button\) |\(button\) \(big blind\) )?",
    }

    # translations from captured groups to fpdb info strings
    Lim_Blinds = {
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

    limits = {"No Limit": "nl", "Pot Limit": "pl", "Fixed Limit": "fl", "Limit": "fl"}
    games = {  # base, category
        "Hold'em": ("hold", "holdem"),
        "Omaha": ("hold", "omahahi"),
        "Omaha Hi/Lo": ("hold", "omahahilo"),
    }
    currencies = {
        "€": "EUR",
        "$": "USD",
        "": "T$",
        "£": "GBP",
        "¥": "CNY",
        "₹": "INR",
        "kr": "SEK",
        "zł": "PLN",
        "Ft": "HUF",
    }

    # Static regexes
    re_GameInfo = re.compile(
        """
          Game\\s\\#(?P<HID>[0-9]+):\\s+Table\\s(?P<CURRENCY>€|$|£)[0-9]+\\s(?P<LIMIT>PL|NL|FL)\\s-\\s(?P<SB>[.0-9]+)/(?P<BB>[.0-9]+)\\s-\\s(?P<GAME>Pot\\sLimit\\sOmaha|No\\sLimit\\sHold\'Em\\sBanzai)\\s-\\s(?P<DATETIME>.*$)
        """.format(),
        re.MULTILINE | re.VERBOSE,
    )

    # The currency symbol is optional: tournament stacks are chip counts with no
    # symbol, e.g. "Seat 1: evymm (415)".
    re_PlayerInfo = re.compile(
        r"""
          Seat\s(?P<SEAT>[0-9]+):\s(?P<PNAME>.+?)\s\((€|\$|£)?(?P<CASH>[,.0-9]+)\)""".format(),
        re.MULTILINE | re.VERBOSE,
    )

    re_PlayerInfo2 = re.compile(
        r"""
          (?P<SITOUT>\w+)\s\((€|\$|£)?[,.0-9]+\)\s\(sitting\sout\)""".format(),
        re.MULTILINE | re.VERBOSE,
    )

    re_HandInfo = re.compile(
        r"""
          (?P<TABLE>\sTable\s(€|$|£)[0-9]+\s(PL|NL|FL))""",
        re.MULTILINE | re.VERBOSE,
    )

    # 2026 "Unibet Hand #" format (Relax Gaming client), e.g.:
    #   Unibet Hand #1558006027 - 0.03/0.05 - Pot Limit Omaha - UTC 21:59:40 2026/06/05
    #   Table "86113818" 6-max
    re_GameInfoUnibet = re.compile(
        r"""
          Unibet\sHand\s\#(?P<HID>[0-9]+)\s-\s(?P<SB>[.0-9]+)/(?P<BB>[.0-9]+)\s-\s
          (?P<GAME>.+?)\s-\sUTC\s(?P<DATETIME>[0-9]+:[0-9]+:[0-9]+\s[0-9]{4}/[0-9]{2}/[0-9]{2})""",
        re.MULTILINE | re.VERBOSE,
    )
    re_HandInfoUnibet = re.compile(
        r'Table\s"(?P<TABLE>[^"]+)"\s(?P<MAX>[0-9]+)-max',
        re.MULTILINE,
    )
    # 2026 tournament header, e.g. a Power Spin:
    #   Unibet Hand #1558006464, Tournament #85614762, €0.93 + €0.07 - 25.00/50.00
    #   - No Limit Hold'Em - Total prize €4 - UTC 21:59:56 2026/06/05
    # Regular MTTs (e.g. SPRINT, a KO format) carry no prize line:
    #   Unibet Hand #1758650782, Tournament #99042656, €0.90 + €0.10 - 10.00/20.00
    #   - No Limit Hold'Em - UTC 14:09:16 2026/11/09
    re_GameInfoUnibetTour = re.compile(
        r"""
          Unibet\sHand\s\#(?P<HID>[0-9]+),\sTournament\s\#(?P<TOURNO>[0-9]+),\s
          (?P<TCURRENCY>[€$£])(?P<TBUYIN>[.0-9]+)\s\+\s[€$£](?P<TFEE>[.0-9]+)\s-\s
          (?P<SB>[.0-9]+)/(?P<BB>[.0-9]+)\s-\s(?P<GAME>.+?)\s-\s
          (?:Total\sprize\s[€$£]?(?P<PRIZE>[.0-9]+)\s-\s)?
          UTC\s
          (?P<DATETIME>[0-9]+:[0-9]+:[0-9]+\s[0-9]{4}/[0-9]{2}/[0-9]{2})""",
        re.MULTILINE | re.VERBOSE,
    )

    re_identify = re.compile(
        r"Game\s\#\d+:\sTable\s(€|$|£)[0-9]+\s(PL|NL|FL)"
        r"|Unibet\sHand\s\#\d+(\s-\s|,\sTournament\s\#)",
    )
    # The 2026 client appends a per-session token to the hero's name, e.g.
    # "kokosat[Unibet_0123456789abcdef]". Strip it so the hero name is stable
    # and matches the configured screen name. re_HeroName captures the hero's
    # name from that token (the token also identifies who the hero is).
    re_HeroToken = re.compile(r"\[Unibet_[^\]]+\]")
    re_HeroName = re.compile(r"(?P<PNAME>[^\s\[]+)\[Unibet_[^\]]+\]")
    # Hero name derived from the 2026 token (set per hand in processHand).
    unibetHero = None
    re_SplitHands = re.compile("(?:\\s?\n){2,}")
    re_TailSplitHands = re.compile("(\n\n\n+)")
    re_Button = re.compile(r"(?P<BUTTON>\w+)\shas\sthe\sbutton", re.MULTILINE)
    re_Board = re.compile(r"\[(?P<CARDS>.+)\]")
    re_Board2 = re.compile(r"\[(?P<C1>\S\S)\] \[(\S\S)?(?P<C2>\S\S) (?P<C3>\S\S)\]")
    re_DateTime1 = re.compile(
        r"""(?P<H>[0-9]+):(?P<MIN>[0-9]+):(?P<S>[0-9]+)\s(?P<Y>[0-9]{4})\/(?P<M>[0-9]{2})\/(?P<D>[0-9]{2})""",
        re.MULTILINE,
    )
    re_DateTime2 = re.compile(
        r"""(?P<Y>[0-9]{4})\/(?P<M>[0-9]{2})\/(?P<D>[0-9]{2})[\- ]+(?P<H>[0-9]+):(?P<MIN>[0-9]+)""",
        re.MULTILINE,
    )
    # revised re including timezone (not currently used):
    # re_DateTime     = re.compile("""(?P<Y>[0-9]{4})\/(?P<M>[0-9]{2})\/(?P<D>[0-9]{2})[\- ]+(?P<H>[0-9]+):(?P<MIN>[0-9]+):(?P<S>[0-9]+) \(?(?P<TZ>[A-Z0-9]+)""", re.MULTILINE)

    # These used to be compiled per player, but regression tests say
    # we don't have to, and it makes life faster.
    re_PostSB = re.compile(
        r"{PLYR}:?\sposts\ssmall\sblind\s{CUR}(?P<SB>[,.0-9]+)".format(**substitutions),
        re.MULTILINE,
    )
    re_PostBB = re.compile(
        r"{PLYR}:?\sposts\sbig\sblind\s{CUR}(?P<BB>[,.0-9]+)".format(**substitutions),
        re.MULTILINE,
    )
    re_PostBUB = re.compile(
        r"{PLYR}:?\sposts\sbutton\sblind\s{CUR}(?P<BUB>[,.0-9]+)".format(**substitutions),
        re.MULTILINE,
    )
    re_Antes = re.compile(
        r"{PLYR}:?\sposts\sthe\sant\s{CUR}(?P<ANTE>[,.0-9]+)".format(**substitutions),
        re.MULTILINE,
    )
    re_BringIn = re.compile(
        r"{PLYR}:?\sbrings[- ]in(\slow|)\sfo/{CUR}(?P<BRINGIN>[,.0-9]+)".format(**substitutions),
        re.MULTILINE,
    )
    re_PostBoth = re.compile(
        r"{PLYR}:?\sposts\ssmall\s\&\sbig\sblinds\s{CUR}(?P<SBBB>[,.0-9]+)".format(**substitutions),
        re.MULTILINE,
    )
    re_PostStraddle = re.compile(
        r"{PLYR}:?\sposts\sstraddle\s{CUR}(?P<STRADDLE>[,.0-9]+)".format(**substitutions),
        re.MULTILINE,
    )
    # A player who joins, or comes back after missing blinds, posts a big blind
    # out of position. It is live: they check preflop when nobody raises (#866).
    re_PostNewPlayer = re.compile(
        r"{PLYR}:?\sposts\snew\splayer['’]s\sblind\s{CUR}(?P<BB>[,.0-9]+)".format(**substitutions),
        re.MULTILINE,
    )
    # The small blind they missed is posted alongside it, dead (#866).
    re_PostMissedSB = re.compile(
        r"{PLYR}:?\sposts\smissed\ssmall\sblind\s{CUR}(?P<SB>[,.0-9]+)".format(**substitutions),
        re.MULTILINE,
    )
    re_Action = re.compile(
        r"""
                        {PLYR}:?(?P<ATYPE>\sbets|\schecks|\sraises|\scalls|\sfolds|\sdiscards|\sstands\spat)
                        (\s{CUR}(?P<BET>[,.\d]+))?(\sto\s{CUR}(?P<BETTO>[,.\d]+))?
                        \s*(and\sis\sall.in)?
                        (and\shas\sreached\sthe\s[{LSC}\d\.,]+\scap)?
                        (\son|\scards?)?
                        # Unibet appends why the site acted for the player:
                        # "kokosat[...] folds  (timed out)", and "(disconnect)".
                        # Only the latter was allowed for, so a timed-out fold went
                        # unread: the player stayed in the hand, was counted at a
                        # showdown he never reached, and could be handed the pot.
                        # Any parenthesised note is skipped rather than listing them.
                        (\s+\([^)]*\))?
                        (\s\[(?P<CARDS>.+?)\])?\s*$""".format(**substitutions),
        re.MULTILINE | re.VERBOSE,
    )
    re_ShowdownAction = re.compile(
        r"{}:? shows \[(?P<CARDS>.*)\]".format(substitutions["PLYR"]),
        re.MULTILINE,
    )
    re_sitsOut = re.compile("^{} sits out".format(substitutions["PLYR"]), re.MULTILINE)
    re_HeroCards = re.compile(
        r"Dealt\sto\s{PLYR}\s(?:\[(?P<OLDCARDS>.+?)\])?( \[(?P<NEWCARDS>.+?)\])".format(**substitutions),
        re.MULTILINE,
    )
    # Match "Dealt in Player0" for players dealt into hand without visible cards
    re_DealtIn = re.compile(
        r"Dealt\s+in\s+(?P<PNAME>.+?)$",
        re.MULTILINE,
    )
    # re_ShownCards       = re.compile("^Seat (?P<SEAT>[0-9]+): %(PLYR)s %(BRKTS)s(?P<SHOWED>showed|mucked) \[(?P<CARDS>.*)\]( and (lost|(won|collected) \(%(CUR)s(?P<POT>[.\d]+)\)) with (?P<STRING>.+?)(,\sand\s(won\s\(%(CUR)s[.\d]+\)|lost)\swith\s(?P<STRING2>.*))?)?$" % substitutions, re.MULTILINE)
    # re_CollectPot       = re.compile(r"Seat (?P<SEAT>[0-9]+): %(PLYR)s %(BRKTS)s(collected|showed \[.*\] and (won|collected)) \(?%(CUR)s(?P<POT>[,.\d]+)\)?(, mucked| with.*|)" %  substitutions, re.MULTILINE)
    # What a player takes out of the pot is the "wins" line, not the summary.
    # The summary states two figures, neither of them the pot:
    #   "Seat 3: venomjr: bet €0.20 and won €0.43, net result: €0.23"
    # while the hand itself says "venomjr wins €0.33" over a "Total pot €0.35
    # Rake €0.02". The net result is profit; and "won" counts the player's own
    # uncalled bet back in (0.33 + 0.10 returned = 0.43), so it can exceed the pot
    # and drive the computed rake negative. The "wins" lines add up to the pot.
    # Three shapes occur, and currency is absent from tournament chip counts:
    #   "ASC2 wins €0.23"                          / "DrikC79 wins 380"
    #   "cla17 wins €0.07 from main pot"           (split pots)
    #   "kokosat[...] wins side pot #1, 660"       (tournaments)
    # Anchored at both ends so "X wins the tournament and receives €4" and
    # "X wins $19.90 for eliminating Y" -- which are not pots -- stay out.
    re_CollectPot = re.compile(
        r"^{PLYR}\swins\s"
        r"(?:(?:main|side)\spot(?:\s#\d+)?,\s)?"
        r"(€|\$|£)?(?P<POT>[\d.,]+)"
        r"(?:\sfrom\s(?:main|side)\spot(?:\s#\d+)?)?"
        r"\s*$".format(**substitutions),
        re.MULTILINE,
    )
    # Vinsand88 cashed out the hand for $2.19 | Cash Out Fee $0.02
    re_CollectPot2 = re.compile(
        r"{PLYR} (collected|cashed out the hand for) {CUR}(?P<POT>[,.\d]+)".format(**substitutions),
        re.MULTILINE,
    )
    re_CashedOut = re.compile(r"cashed\sout\sthe\shand")
    re_WinningRankOne = re.compile(
        r"{PLYR} wins the tournament and receives {CUR}(?P<AMT>[,\.0-9]+) - congratulations!$".format(**substitutions),
        re.MULTILINE,
    )
    re_WinningRankOther = re.compile(
        r"{PLYR} finished the tournament in (?P<RANK>[0-9]+)(st|nd|rd|th) place and received {CUR}(?P<AMT>[,.0-9]+)\.$".format(
            **substitutions
        ),
        re.MULTILINE,
    )
    re_RankOther = re.compile(
        "{PLYR} finished the tournament in (?P<RANK>[0-9]+)(st|nd|rd|th) place$".format(**substitutions),
        re.MULTILINE,
    )
    re_Cancelled = re.compile(r"Hand\scancelled", re.MULTILINE)
    # "Uncalled bet returned to venomjr: €0.10", and no currency on chip counts.
    # The pattern used to expect PokerStars' shape, "Uncalled bet (€0.10) returned
    # to venomjr", which matches none of Unibet's hands -- and nothing called it
    # either, so the returned money stayed in the pot: a hand whose "Total pot" is
    # €0.35 was assembled as €0.45, and the winner's rake came out negative.
    re_Uncalled = re.compile(
        r"^Uncalled\sbet\sreturned\sto\s(?P<PNAME>.+?):\s(€|\$|£)?(?P<BET>[\d.,]+)\s*$",
        re.MULTILINE,
    )
    # APTEM-89 wins the $0.27 bounty for eliminating Hero
    # ChazDazzle wins the 22000 bounty for eliminating berkovich609
    # JKuzja, vecenta split the $50 bounty for eliminating ODYSSES
    re_Bounty = re.compile(
        r"{PLYR} (?P<SPLIT>split|wins) the {CUR}(?P<AMT>[,\.0-9]+) bounty for eliminating (?P<ELIMINATED>.+?)$".format(
            **substitutions
        ),
        re.MULTILINE,
    )
    # Amsterdam71 wins $19.90 for eliminating MuKoJla and their own bounty increases by $19.89 to $155.32
    # Amsterdam71 wins $4.60 for splitting the elimination of Frimble11 and their own bounty increases by $4.59 to $41.32
    # Amsterdam71 wins the tournament and receives $230.36 - congratulations!
    re_Progressive = re.compile(
        r"""
                        {PLYR}\swins\s{CUR}(?P<AMT>[,\.0-9]+)\s
                        for\s(splitting\sthe\selimination\sof|eliminating)\s(?P<ELIMINATED>.+?)\s
                        and\stheir\sown\sbounty\sincreases\sby\s{CUR}(?P<INCREASE>[\.0-9]+)\sto\s{CUR}(?P<ENDAMT>[\.0-9]+)$""".format(
            **substitutions
        ),
        re.MULTILINE | re.VERBOSE,
    )
    # 2026 KO tournaments (e.g. SPRINT) state the bounty taken in the hand body:
    #   "jejesat wins bounty, €0.23"
    # Unlike the legacy "wins the €0.27 bounty for eliminating X" shape, no
    # eliminated player is named, and the amount is real money, not chips.
    re_Bounty2026 = re.compile(
        rf"^{substitutions['PLYR']}\swins\s(?:the\s)?bounty,\s(€|\$|£)?(?P<AMT>[,\.0-9]+)\s*$",
        re.MULTILINE,
    )
    re_Rake = re.compile(
        r"""
                        Total\spot\s{CUR}(?P<POT>[,\.0-9]+)(.+?)?\s\|\sRake\s{CUR}(?P<RAKE>[,\.0-9]+)""".format(
            **substitutions
        ),
        re.MULTILINE | re.VERBOSE,
    )

    re_STP = re.compile(
        r"""
                        STP\sadded:\s{CUR}(?P<AMOUNT>[,\.0-9]+)""".format(**substitutions),
        re.MULTILINE | re.VERBOSE,
    )

    def compilePlayerRegexs(self, hand) -> None:
        players = {player[1] for player in hand.players}
        if not players <= self.compiledPlayers:  # x <= y means 'x is subset of y'
            self.compiledPlayers = players
            ordered = sorted(players, key=lambda name: (-len(name), name))
            player_re = "(?P<PNAME>" + "|".join(map(re.escape, ordered)) + ")"
            subst = {
                "PLYR": player_re,
                "BRKTS": r"(\(button\) |\(small\sblind\) |\(big\blind\) |\(button\) \(small\sblind\) |\(button\) \(big\sblind\) )?",
                "CUR": "(\\$|\xe2\x82\xac|\u20ac||\\£|)",
            }

            self.re_HeroCards = re.compile(
                r"Dealt\sto\s{PLYR}(?: \[(?P<OLDCARDS>.+?)\])?( \[(?P<NEWCARDS>.+?)\])".format(**subst),
                re.MULTILINE,
            )
            self.re_ShownCards = re.compile(
                r"Seat\s(?P<SEAT>[0-9]+):\s{PLYR}\s{BRKTS}(?P<SHOWED>showed|mucked)\s\[(?P<CARDS>.*)\](\sand\s(lost|(won|collected)\s \({CUR}(?P<POT>[,\.\d]+)\))\swith\s(?P<STRING>.+?)(,\sand\s(won\s\({CUR}[\.\d]+\)|lost)\swith\s(?P<STRING2>.*))?)?$".format(
                    **subst
                ),
                re.MULTILINE,
            )

    def readSupportedGames(self):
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

    @scoped_private_hand_parse
    def processHand(self, handText):
        """Strip the per-session hero token before the hand is parsed.

        Removing "[Unibet_<id>]" from the whole hand text up front keeps the
        hero name consistent across seats, blinds, hole cards, the summary and
        the button line without having to special-case each regex.
        """
        declaration = self.source_declaration
        if declaration and (
            declaration.kind != SourceKind.NATIVE or declaration.room != "Unibet"
            or declaration.network not in (None, "Unibet") or declaration.id_namespace not in (None, "Unibet")
        ):
            self.provenance_counts[SourceReason.CONFLICT.value] = (
                self.provenance_counts.get(SourceReason.CONFLICT.value, 0) + 1
            )
            raise FpdbParseError("Conflicting Unibet source declaration")
        header = (self.re_GameInfo.search(handText) or self.re_GameInfoUnibetTour.search(handText)
                  or self.re_GameInfoUnibet.search(handText))
        if header is None:
            raise FpdbParseError("Missing Unibet source header")
        named = header.group(0).startswith("Unibet Hand") or bool(re.match(r"Unibet\sHand", header.group(0)))
        hero_match = self.re_HeroName.search(handText)
        self.unibetHero = hero_match.group("PNAME") if hero_match else None
        handText = self.re_HeroToken.sub("", handText)
        hand = super().processHand(handText)
        if str(hand.handid) != header["HID"]:
            raise FpdbParseError("Conflicting Unibet hand identifier")
        decision = resolve_provenance(text_format="Unibet", compatible_room="Unibet", declaration=declaration)
        if named and declaration is None:
            decision = replace(decision, room="Unibet", reason=SourceReason.EXPLICIT, evidence=("header",))
        hand.source_provenance = replace(decision, source_hand_id=header["HID"])
        return hand

    def allHandsAsList(self):
        """Return only real Unibet hand chunks from an exported HH file."""
        handlist = super().allHandsAsList()
        filtered = []
        ignored_len = 0
        for handText in handlist:
            if self.re_identify.search(handText):
                filtered.append(handText)
            else:
                ignored_len += len(handText)

        if ignored_len:
            log.info("Ignoring %s bytes of non-hand Unibet export text", ignored_len)

        return filtered

    @staticmethod
    def _unibetLimitCategory(game_label):
        """Derive (limitType, category) from a 2026 game label, e.g. 'Pot Limit Omaha'."""
        low = game_label.strip().lower()
        if low.startswith("no limit"):
            limit = "nl"
        elif low.startswith("pot limit"):
            limit = "pl"
        elif low.startswith(("fixed limit", "limit")):
            limit = "fl"
        else:
            limit = "nl"
        if "omaha hi/lo" in low or "omaha h/l" in low:
            category = "omahahilo"
        elif "omaha" in low:
            category = "omahahi"
        else:
            category = "holdem"
        return limit, category

    _CURRENCY_SYMBOLS = {"€": "EUR", "$": "USD", "£": "GBP"}

    @staticmethod
    def _is_banzai(game: str) -> bool:
        """Banzai is a short-stack cash game: a buy-in capped at ten big blinds.

        Filed as a "shallow" buy-in, as WPN's Short tables are, so its all-in or
        fold play stays out of the statistics of ordinary deep-stacked cash.
        """
        return game.strip().endswith("Banzai")

    def _determineGameTypeUnibet(self, m, handText):
        """Build the gametype dict for the 2026 'Unibet Hand #' cash format.

        Unlike the legacy header, this format carries no explicit currency or
        PL/NL token: the limit and category are derived from the game label
        (e.g. "Pot Limit Omaha") and the currency from the symbol in the body.
        """
        mg = m.groupdict()
        info = {"type": "ring", "split": False, "base": "hold"}
        info["limitType"], info["category"] = self._unibetLimitCategory(mg["GAME"])
        info["sb"] = mg["SB"]
        info["bb"] = mg["BB"]
        if self._is_banzai(mg["GAME"]):
            info["buyinType"] = "shallow"

        for sym, iso in self._CURRENCY_SYMBOLS.items():
            if sym in handText:
                info["currency"] = iso
                break
        else:
            info["currency"] = "EUR"

        log.info(f"determineGameType (Unibet 2026 cash): {info}")
        return info

    def _determineGameTypeUnibetTour(self, m, handText):
        """Build the gametype dict for the 2026 'Unibet Hand #, Tournament #' format.

        Blinds are chip counts; the buy-in currency comes from the header symbol.
        """
        mg = m.groupdict()
        info = {"type": "tour", "split": False, "base": "hold"}
        info["limitType"], info["category"] = self._unibetLimitCategory(mg["GAME"])
        info["sb"] = mg["SB"]
        info["bb"] = mg["BB"]
        info["currency"] = self._CURRENCY_SYMBOLS.get(mg.get("TCURRENCY"), "EUR")
        log.info(f"determineGameType (Unibet 2026 tour): {info}")
        return info

    def determineGameType(self, handText):
        info: dict[str, Any] = {}
        m = self.re_GameInfo.search(handText)
        if not m:
            # Try the 2026 "Unibet Hand #" formats before giving up.
            m_tour = self.re_GameInfoUnibetTour.search(handText)
            if m_tour:
                return self._determineGameTypeUnibetTour(m_tour, handText)
            m_new = self.re_GameInfoUnibet.search(handText)
            if m_new:
                return self._determineGameTypeUnibet(m_new, handText)
            tmp = handText[0:200]
            log.error(f"determine Game Type failed: '{tmp}'")
            raise FpdbParseError

        mg = m.groupdict()
        if "LIMIT" in mg:
            # print(mg['LIMIT'])
            if mg["LIMIT"] == "NL":
                info["limitType"] = self.limits["No Limit"]
            elif mg["LIMIT"] == "PL":
                info["limitType"] = self.limits["Pot Limit"]

            # info['limitType'] = self.limits[mg['LIMIT']]
        if "GAME" in mg:
            log.debug(f"Game type detected: {mg['GAME']}")
            if mg["GAME"] == "No Limit Hold'Em Banzai":
                info["base"] = "hold"
                info["category"] = "holdem"
                info["type"] = "ring"
                info["split"] = False
                info["buyinType"] = "shallow"
            elif mg["GAME"] == "Pot Limit Omaha":
                info["base"] = "hold"
                info["category"] = "omahahi"
                info["type"] = "ring"
                info["split"] = False
            # (info['base'], info['category']) = self.games[mg['GAME']]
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

        # if 'Zoom' in mg['TITLE'] or 'Rush' in mg['TITLE']:
        #     info['fast'] = True
        # else:
        #     info['fast'] = False
        # if 'Home' in mg['TITLE']:
        #     info['homeGame'] = True
        # else:
        #     info['homeGame'] = False
        # if 'CAP' in mg and mg['CAP'] is not None:
        #     info['buyinType'] = 'cap'
        # else:
        #     info['buyinType'] = 'regular'
        # if 'SPLIT' in mg and mg['SPLIT'] == 'Split':
        #     info['split'] = True
        # else:
        #     info['split'] = False
        # if 'SITE' in mg:
        #     if mg['SITE'] == 'PokerMaster':
        #         self.sitename = "PokerMaster"
        #         self.siteId   = 25
        #         m1  = self.re_HandInfo.search(handText,re.DOTALL)
        #         if m1 and '_5Cards_' in m1.group('TABLE'):
        #             info['category'] = '5_omahahi'
        #     elif mg['SITE'] == 'Run It Once Poker':
        #         self.sitename = "Run It Once Poker"
        #         self.siteId   = 26
        #     elif mg['SITE'] == 'BetOnline':
        #         self.sitename = 'BetOnline'
        #         self.siteId = 19
        #     elif mg['SITE'] == 'PokerBros':
        #         self.sitename = 'PokerBros'
        #         self.siteId = 29

        # if 'TOURNO' in mg and mg['TOURNO'] is None:
        #     info['type'] = 'ring'
        # else:
        #     info['type'] = 'tour'
        #     if 'ZOOM' in mg['TOUR']:
        #         info['fast'] = True

        if info.get("currency") in ("T$", None) and info["type"] == "ring":
            info["currency"] = "play"

        if info["limitType"] == "fl" and info["bb"] is not None:
            if info["type"] == "ring":
                try:
                    info["sb"] = self.Lim_Blinds[mg["BB"]][0]
                    info["bb"] = self.Lim_Blinds[mg["BB"]][1]
                except KeyError:
                    tmp = handText[0:200]
                    log.exception(f"Lim_Blinds has no lookup for '{mg['BB']}' - '{tmp}'")
                    raise FpdbParseError
            else:
                info["sb"] = str((Decimal(mg["SB"]) / 2).quantize(Decimal("0.01")))
                info["bb"] = str(Decimal(mg["SB"]).quantize(Decimal("0.01")))
        log.info(f"determine Game Type failed: '{info}'")
        return info

    def readHandInfo(self, hand) -> None:
        # First check if partial
        if hand.handText.count("*** Summary ***") != 1:
            msg = "Hand is not cleanly split into pre and post Summary"
            raise FpdbHandPartial(
                (msg),
            )

        info = {}
        m = self.re_HandInfo.search(hand.handText)
        m2 = self.re_GameInfo.search(hand.handText)
        if m is None or m2 is None:
            # Fall back to the 2026 "Unibet Hand #" headers (cash or tournament).
            m = self.re_HandInfoUnibet.search(hand.handText)
            m2 = self.re_GameInfoUnibetTour.search(hand.handText) or self.re_GameInfoUnibet.search(hand.handText)
            if m is None or m2 is None:
                tmp = hand.handText[0:200]
                log.error(f"read Hand Info failed: '{tmp}'")
                raise FpdbParseError

        info.update(m.groupdict())
        info.update(m2.groupdict())

        # 2026 tournament buy-in/fee (chips elsewhere, but the buy-in is real money).
        # This is the only place a Unibet buy-in is read: no pattern above states
        # one anywhere else, so the header's own fields are the whole contract.
        if info.get("TBUYIN") is not None:
            hand.buyinCurrency = self._CURRENCY_SYMBOLS.get(str(info.get("TCURRENCY") or ""), "EUR")
            hand.buyin = int(round(100 * Decimal(info["TBUYIN"])))
            hand.fee = int(round(100 * Decimal(info["TFEE"]))) if info.get("TFEE") else 0
            hand.isKO = False

        log.debug(f"readHandInfo: {info}")
        for key in info:
            if key == "DATETIME":
                # 2008/11/12 10:00:48 CET [2008/11/12 4:00:48 ET] # (both dates are parsed so ET date overrides the other)
                # 2008/08/17 - 01:14:43 (ET)
                # 2008/09/07 06:23:14 ET
                datetimestr = "00:00:00 2000/01/01"  # default used if time not found
                if self.siteId == 26:
                    date_matches = self.re_DateTime2.finditer(info[key])
                else:
                    date_matches = self.re_DateTime1.finditer(info[key])
                for date_match in date_matches:
                    datetimestr1 = f"{date_match.group('H')}:{date_match.group('MIN')}:{date_match.group('S')}"
                    datetimestr2 = f"{date_match.group('Y')}/{date_match.group('M')}/{date_match.group('D')}"
                    datetimestr = f"{datetimestr2} {datetimestr1}"
                hand.startTime = datetime.datetime.strptime(
                    datetimestr,
                    "%Y/%m/%d %H:%M:%S",
                )  # also timezone at end, e.g. " ET"

            if key == "HID":
                hand.handid = info[key]
            if key == "TOURNO":
                hand.tourNo = info[key]
            if key == "TABLE":
                hand.tablename = info[key]
                # if info['TOURNO'] is not None and info['HIVETABLE'] is not None:
                #     hand.tablename = info['HIVETABLE']
                # elif hand.tourNo != None and len(tablesplit)>1:
                #     hand.tablename = tablesplit[1]
                # else:
                #     hand.tablename = info[key]
            if key == "BUTTON":
                hand.buttonpos = info[key]
            if key == "MAX" and info[key] is not None:
                hand.maxseats = int(info[key])
                hand.gametype["maxSeats"] = hand.maxseats
        if info.get("TBUYIN") is not None and info.get("PRIZE") is not None:
            # A hand states its table size and the prize pool, not the entries;
            # a Power Spin always seats three, all of them registered.
            multiplier = power_spin_multiplier(
                hand.maxseats, hand.buyin, hand.fee, int(round(100 * Decimal(info["PRIZE"])))
            )
            if multiplier is not None:
                hand.isSng = True
                hand.isLottery = True
                hand.tourneyMultiplier = multiplier
        log.info(f"read Hand Info: {hand}")
        if self.re_Cancelled.search(hand.handText):
            msg = f"Hand '{hand.handid}' was cancelled."
            raise FpdbHandPartial(msg)

    def readButton(self, hand) -> None:
        pre, post = hand.handText.split("*** Summary ***")
        m = self.re_Button.search(hand.handText)
        m2 = self.re_PlayerInfo.finditer(pre)
        if m:
            for b in m2:
                if b.group("PNAME") == m.group("BUTTON"):
                    hand.buttonpos = int(b.group("SEAT"))
                    log.info(f"read button: {int(b.group('SEAT'))}")
        else:
            log.info("readButton: not found")

    def readPlayerStacks(self, hand) -> None:
        pre, post = hand.handText.split("*** Summary ***")

        # First, collect all sitting out players
        sitting_out = set()
        for b in self.re_PlayerInfo2.finditer(pre):
            sitting_out.add(b.group("SITOUT"))

        # Now add all players
        for a in self.re_PlayerInfo.finditer(pre):
            is_sitting_out = a.group("PNAME") in sitting_out
            if is_sitting_out:
                hand.addPlayer(
                    int(a.group("SEAT")),
                    a.group("PNAME"),
                    self.clearMoneyString(a.group("CASH")),
                    None,
                    int(a.group("SEAT")),
                )
            else:
                hand.addPlayer(
                    int(a.group("SEAT")),
                    a.group("PNAME"),
                    self.clearMoneyString(a.group("CASH")),
                    None,
                )
            log.info(
                f"read Player Stacks: '{int(a.group('SEAT'))}' '{a.group('PNAME')}' '{self.clearMoneyString(a.group('CASH'))}' sitting_out={is_sitting_out}",
            )

    def markStreets(self, hand) -> None:
        headers = {
            "*** Hole cards ***": "PREFLOP",
            "*** Flop ***": "FLOP",
            "*** Turn ***": "TURN",
            "*** River ***": "RIVER",
        }
        stop_headers = set(headers)
        stop_headers.update({"*** Showdown ***", "*** Summary ***"})

        found = []
        for marker, street in headers.items():
            idx = hand.handText.find(marker)
            if idx >= 0:
                found.append((idx, marker, street))
        if not found:
            hand.addStreets(None)
            return

        found.sort()
        streets = {street: "" for street in hand.allStreets}
        streets["FLOPET"] = ""
        for pos, marker, street in found:
            start = pos + len(marker)
            candidates = [
                hand.handText.find(next_marker, start)
                for next_marker in stop_headers
                if hand.handText.find(next_marker, start) >= 0
            ]
            end = min(candidates) if candidates else len(hand.handText)
            street_text = hand.handText[start:end]
            if street in ("TURN", "RIVER"):
                first_line, sep, rest = street_text.partition("\n")
                boards = re.findall(r"\[[^\]]+\]", first_line)
                if boards:
                    street_text = f" {boards[-1]}{sep}{rest}"
            streets[street] = street_text

        hand.addStreets(_StreetMatch(streets))
        log.info(f"read hand add streets: {hand}")

    def readCommunityCards(
        self,
        hand,
        street,
    ) -> None:  # street has been matched by markStreets, so exists in this hand
        m = self.re_Board.search(hand.streets[street])
        if m:
            hand.setCommunityCards(street, m.group("CARDS").split(" "))
            log.info(f"read set Community Cards: '{street}'")
        else:
            log.error("read set Community Cards: none")

    def readAntes(self, hand) -> None:
        log.debug("reading antes")
        m = self.re_Antes.finditer(hand.handText)
        for player in m:
            log.info(f"hand add Ante({player.group('PNAME')},{player.group('ANTE')})")
            hand.addAnte(
                player.group("PNAME"),
                self.clearMoneyString(player.group("ANTE")),
            )

    def readBringIn(self, hand) -> None:
        m = self.re_BringIn.search(hand.handText, re.DOTALL)
        if m:
            log.info(f"readBringIn: {m.group('PNAME')} for {m.group('BRINGIN')}")
            hand.addBringIn(m.group("PNAME"), self.clearMoneyString(m.group("BRINGIN")))

    def readBlinds(self, hand) -> None:
        liveBlind = True
        for a in self.re_PostSB.finditer(hand.handText):
            if liveBlind:
                hand.addBlind(
                    a.group("PNAME"),
                    "small blind",
                    self.clearMoneyString(a.group("SB")),
                )
                log.info(
                    f"read Blinds: '{a.group('PNAME')}' for '{self.clearMoneyString(a.group('SB'))}'",
                )
                liveBlind = False
            else:
                names = [p[1] for p in hand.players]
                if "Big Blind" in names or "Small Blind" in names or "Dealer" in names:
                    hand.addBlind(
                        a.group("PNAME"),
                        "small blind",
                        self.clearMoneyString(a.group("SB")),
                    )
                    log.info(
                        f"read Blinds: '{a.group('PNAME')}' for '{self.clearMoneyString(a.group('SB'))}'",
                    )
                else:
                    # Post dead blinds as ante
                    hand.addBlind(
                        a.group("PNAME"),
                        "secondsb",
                        self.clearMoneyString(a.group("SB")),
                    )
                    log.info(
                        f"read Blinds: '{a.group('PNAME')}' for '{self.clearMoneyString(a.group('SB'))}'",
                    )
        for a in self.re_PostBB.finditer(hand.handText):
            hand.addBlind(
                a.group("PNAME"),
                "big blind",
                self.clearMoneyString(a.group("BB")),
            )
            log.info(
                f"readBlinds: '{a.group('PNAME')}' for '{self.clearMoneyString(a.group('BB'))}'",
            )
        for a in self.re_PostBoth.finditer(hand.handText):
            hand.addBlind(
                a.group("PNAME"),
                "both",
                self.clearMoneyString(a.group("SBBB")),
            )
            log.info(
                f"readBlinds: '{a.group('PNAME')}' for '{self.clearMoneyString(a.group('SBBB'))}'",
            )
        for a in self.re_PostMissedSB.finditer(hand.handText):
            hand.addBlind(
                a.group("PNAME"),
                "secondsb",
                self.clearMoneyString(a.group("SB")),
            )
            log.info(
                f"readBlinds: '{a.group('PNAME')}' missed small blind '{self.clearMoneyString(a.group('SB'))}'",
            )
        for a in self.re_PostNewPlayer.finditer(hand.handText):
            hand.addBlind(
                a.group("PNAME"),
                "big blind",
                self.clearMoneyString(a.group("BB")),
            )
            log.info(
                f"readBlinds: '{a.group('PNAME')}' new player's blind '{self.clearMoneyString(a.group('BB'))}'",
            )

        for a in self.re_PostStraddle.finditer(hand.handText):
            hand.addBlind(
                a.group("PNAME"),
                "straddle",
                self.clearMoneyString(a.group("STRADDLE")),
            )
            log.info(
                f"read Blinds: '{a.group('PNAME')}' for '{self.clearMoneyString(a.group('STRADDLE'))}'",
            )
        for a in self.re_PostBUB.finditer(hand.handText):
            hand.addBlind(
                a.group("PNAME"),
                "button blind",
                self.clearMoneyString(a.group("BUB")),
            )
            log.info(
                f"read Blinds: '{a.group('PNAME')}' for '{self.clearMoneyString(a.group('BUB'))}'",
            )

    def readHoleCards(self, hand) -> None:
        #    streets PREFLOP, PREDRAW, and THIRD are special cases beacause
        #    we need to grab hero's cards
        for street in ("PREFLOP", "DEAL"):
            if street in hand.streets and hand.streets[street]:
                log.debug(f"Processing street: {street}")

                # First, mark all "Dealt in" players as dealt (without hole cards)
                for found in self.re_DealtIn.finditer(hand.streets[street]):
                    player_name = found.group("PNAME").strip()
                    log.info(f"read DealtIn: '{player_name}'")
                    # Just mark as dealt without adding to holecards
                    hand.dealt.add(player_name)

                # Then, process hero's cards with "Dealt to"
                m = self.re_HeroCards.finditer(hand.streets[street])
                log.debug(f"Match object for street {street}: {m}")

                for found in m:
                    player = found.group("PNAME")
                    # In the 2026 format, showdown hands list every player's
                    # cards under "Dealt to", so the last match is not the hero.
                    # Trust the token-derived hero when we have one; otherwise
                    # fall back to the legacy behaviour (only the hero is dealt).
                    if not self.unibetHero or player == self.unibetHero:
                        hand.hero = player
                    log.info(f"read HoleCards: '{player}'")
                    if "cards" not in found.group("NEWCARDS"):
                        newcards = found.group("NEWCARDS").split(" ")
                        hand.addHoleCards(
                            street,
                            player,
                            closed=newcards,
                            shown=False,
                            mucked=False,
                            dealt=True,
                        )

    def readAction(self, hand, street) -> None:
        # A split hand deals two boards and bets them together. The street's
        # betting lines sit after the second board's line, so the plain street
        # reads them below and a numbered board street would read the very same
        # lines again under its own name: its block carries the cards alone.
        if hand.gametype["split"] and street[-1:].isdigit() and street[:-1] in hand.communityStreets:
            return

        s = street + "2" if hand.gametype["split"] and street in hand.communityStreets else street
        if not hand.streets[s]:
            return
        for uncalled in self.re_Uncalled.finditer(hand.streets[s]):
            # Give the bet nobody called back to its owner and take it out of the
            # pot, as PokerStars, Winning and BetOnline already do. Without this the
            # pot keeps money that was never contested.
            hand.addUncalled(street, uncalled.group("PNAME"), self.clearMoneyString(uncalled.group("BET")))
        m = self.re_Action.finditer(hand.streets[s])
        for action in m:
            acts = action.groupdict()
            log.debug(f"read actions: {street} acts: {acts}")
            if action.group("ATYPE") == " folds":
                hand.addFold(street, action.group("PNAME"))
            elif action.group("ATYPE") == " checks":
                hand.addCheck(street, action.group("PNAME"))
            elif action.group("ATYPE") == " calls":
                hand.addCall(
                    street,
                    action.group("PNAME"),
                    self.clearMoneyString(action.group("BET")),
                )
            elif action.group("ATYPE") == " raises":
                if action.group("BETTO") is not None:
                    hand.addRaiseTo(
                        street,
                        action.group("PNAME"),
                        self.clearMoneyString(action.group("BETTO")),
                    )
                elif action.group("BET") is not None:
                    hand.addCallandRaise(
                        street,
                        action.group("PNAME"),
                        self.clearMoneyString(action.group("BET")),
                    )
            elif action.group("ATYPE") == " bets":
                hand.addBet(
                    street,
                    action.group("PNAME"),
                    self.clearMoneyString(action.group("BET")),
                )
            elif action.group("ATYPE") == " discards":
                hand.addDiscard(
                    street,
                    action.group("PNAME"),
                    action.group("BET"),
                    action.group("CARDS"),
                )
            elif action.group("ATYPE") == " stands pat":
                hand.addStandsPat(street, action.group("PNAME"), action.group("CARDS"))
            else:
                log.info(
                    f"Unimplemented readAction: '{action.group('PNAME')}' '{action.group('ATYPE')}'",
                )

    def readShowdownActions(self, hand) -> None:
        for shows in self.re_ShowdownAction.finditer(hand.handText):
            cards = shows.group("CARDS").split(" ")
            log.debug(f"read Showdown Actions('{cards}','{shows.group('PNAME')}')")
            hand.addShownCards(cards, shows.group("PNAME"))
            log.info(f"read Showdown Actions('{cards}','{shows.group('PNAME')}')")

    def readTourneyResults(self, hand) -> None:
        """Reads knockout bounties: a KO count in koCounts, the money in koWinnings.

        koCounts feeds TourneysPlayers.koCount (a count), while the amount won
        goes to koWinnings, which the profit queries read first
        (COALESCE(koWinnings, koCount * koBounty)) -- storing the cents in
        koCounts would turn €0.23 into 23 knockouts and lose the money.
        """
        found = False
        for m in self.re_Bounty2026.finditer(hand.handText):
            player = m.group("PNAME")
            hand.koCounts[player] = hand.koCounts.get(player, 0) + 1
            hand.koWinnings[player] = hand.koWinnings.get(player, 0) + int(round(100 * Decimal(m.group("AMT"))))
            found = True
        if found:
            # Called after readHandInfo, so this overrides its isKO = False:
            # a hand that pays a bounty is a KO tournament hand.
            hand.isKO = True

    def readCollectPot(self, hand) -> None:
        for m in self.re_CollectPot.finditer(hand.handText):
            # A "wins" line is only written for a pot actually taken, so unlike the
            # summary there is no zero-amount row to filter out here. A player who
            # wins both a main and a side pot gets one line each; addCollectPot()
            # sums them.
            pot = Decimal(self.clearMoneyString(m.group("POT")))
            hand.addCollectPot(
                player=m.group("PNAME"),
                pot=str(pot),
            )
            log.info(
                f"read Collect Pot: '{m.group('PNAME')}' for '{pot!s}'",
            )

    def readShownCards(self, hand) -> None:
        pass

    @staticmethod
    def getTableTitleRe(_game_type, table_name=None, tournament=None, table_number=None):
        """Search string for the 2026 client's table windows.

        A table window is titled e.g. "Omaha - PL5 (99465067)" for cash or
        "0,25€ Power Spin Flash - 10/20 - Prize pool 5€ (99007080)" for a
        tournament: the id in parentheses is the one that names the automatic
        export file ("H20261107 T99465067 ...txt"), i.e. the cash
        ``table_name``, or the tournament number. The lobby
        ("Unibet Poker v3.58.0") carries no id and never matches.
        """
        if _game_type == "tour":
            table_id = tournament if tournament is not None else table_number
        else:
            table_id = table_name
        if table_id is None:
            return None
        return rf"\({re.escape(str(table_id))}\)"

    @staticmethod
    def getTableNoRe(tournament) -> str:
        # A 2026 tournament window's title carries an id in parentheses
        # ("0,25€ Power Spin Flash - 10/20 - Prize pool 5€ (99007080)"), the
        # tournament number rather than the hand's Table "..." id. Capture any
        # id: seed_title_table_no() uses this to baseline the attach, and a
        # later id is a real table switch. Whether the title's tournament id
        # counts as a table *change* is decided in Table_Window's comparison,
        # not here. Cash windows never use this pattern.
        return r"\((\d+)\)"

    def readSTP(self, hand) -> None:
        """Read Splash the Pot - not implemented for Unibet."""
        pass

    def readOther(self, hand) -> None:
        """Read other info - not implemented for Unibet."""
        pass

    def readSummaryInfo(self, summaryInfoList) -> bool:
        """Read summary info - not implemented for Unibet."""
        return True
