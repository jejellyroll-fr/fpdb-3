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

from fpdb_3_legacy import Card
from fpdb_3_legacy.draw_exchange import DrawExchangeKey, reconstruct_exchange
from fpdb_3_legacy.hand_provenance import SourceKind, SourceReason, resolve_provenance
from fpdb_3_legacy.HandHistoryConverter import FpdbHandPartial, FpdbParseError, HandHistoryConverter
from fpdb_3_legacy.loggingFpdb import get_logger

# KingsClub HH Format
log = get_logger("kings_club_parser")


class AriSettlementPartial(FpdbHandPartial):
    """Keep the observed ledger available to callers when settlement is incomplete."""

    def __init__(self, evidence):
        self.evidence = evidence
        super().__init__(f"Unresolved KingsClub Ari settlement: {evidence}")


class KingsClub(HandHistoryConverter):
    # Class Variables

    sitename = "KingsClub"
    filetype = "text"
    codepage = ("utf8", "cp1252", "ISO-8859-1")
    siteId = 28  # Needs to match id entry in Sites database
    compiledPlayers: set[str] = set()
    sym = {
        "USD": r"\$",
        "CAD": r"\$",
        "T$": "",
        "EUR": "\xe2\x82\xac",
        "GBP": r"\£",
        "play": "",
        "INR": r"\₹",
        "CNY": r"\¥",
    }  # ADD Euro, Sterling, etc HERE
    substitutions = {
        "LEGAL_ISO": "USD|EUR|GBP|CAD|FPP|SC|INR|CNY",  # legal ISO currency codes
        "LS": "\\$|\xe2\x82\xac|\u20ac|\\£|\u20b9|\\¥|",  # legal currency symbols - Euro(cp1252, utf-8)
        "PLYR": r"\s?(?P<PNAME>.+?)",
        "CUR": "(\\$|\xe2\x82\xac|\u20ac||\\£|\u20b9|\\¥|)",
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

    limits = {"No Limit": "nl", "Pot Limit": "pl", "Limit": "fl"}
    games = {  # base, category
        "Holdem": ("hold", "holdem"),
        "Omaha": ("hold", "omahahi"),
        "Omaha Hi-Lo": ("hold", "omahahilo"),
        "Big O": ("hold", "5_omaha8"),
        "Omaha 5 Card": ("hold", "5_omahahi"),
        "Omaha 6 Card": ("hold", "6_omahahi"),
        "Omaha Hi-Lo 6 Card": ("hold", "6_omaha8"),
        "Short Deck Holdem": ("hold", "6_holdem"),
        "Razz": ("stud", "razz"),
        "Seven Card Stud": ("stud", "studhi"),
        "Seven Card Stud Hi-Lo": ("stud", "studhilo"),
        "Super Stud Hi-Lo": ("stud", "sstudhilo"),
        "Badugi": ("draw", "badugi"),
        "2-7 Triple Draw": ("draw", "27_3draw"),
        "2-7 Single Draw": ("draw", "27_1draw"),
        "5 Card Draw": ("draw", "fivedraw"),
        "A-5 Triple Draw": ("draw", "a5_3draw"),
        "Archie": ("draw", "archie"),
        "A-5 Single Draw": ("draw", "a5_1draw"),
        "2-7 Razz": ("stud", "27_razz"),
        "Badacey": ("draw", "badacey"),
        "Badeucey": ("draw", "badeucey"),
        "2-7 Drawmaha": ("draw", "drawmaha"),
        "Drawmaha": ("draw", "drawmaha_high"),
        "Captain": ("draw", "drawmaha_captain"),
        "Dramadugi": ("draw", "drawmadugi"),
        "Ari": ("draw", "ari"),
    }
    mixes = {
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
    currencies = {"€": "EUR", "$": "USD", "": "T$", "£": "GBP", "¥": "CNY", "₹": "INR"}

    # Static regexes
    re_GameInfo = re.compile(
        r"""
          \#(?P<HID>[0-9]+):\s+
          (?P<LIMIT>No\sLimit|Limit|Pot\sLimit)\s
          (?P<GAME>Holdem|Short\sDeck\sHoldem|Razz|Seven\sCard\sStud|Seven\sCard\sStud\sHi\-Lo|Omaha|Omaha\s(5|6)\sCard|Omaha\sHi\-Lo\s6\sCard|Omaha\sHi\-Lo|Badugi|2\-7\sTriple\sDraw|2\-7\sSingle\sDraw|5\sCard\sDraw|Big\sO|2\-7\sRazz|Badacey|Badeucey|Archie|A\-5\sTriple\sDraw|A\-5\sSingle\sDraw|2\-7\sDrawmaha|Drawmaha|Captain|Dramadugi|Ari|Super\sStud\sHi\-Lo)\s
          \-\s(?P<SB>[,.0-9]+)/(?P<BB>[,.0-9]+)
        """.format(),
        re.MULTILINE | re.VERBOSE,
    )

    re_PlayerInfo = re.compile(
        r"""
          ^\s?Seat\s(?P<SEAT>[0-9]+):\s
          (?P<PNAME>.*)\s
          \(({LS})?(?P<CASH>[,.0-9]+)
          \)""".format(**substitutions),
        re.MULTILINE | re.VERBOSE,
    )

    re_HandInfo = re.compile(
        """
          ^\\s?Table\\s(ID\\s)?\'(?P<TABLE>.+?)\'\\s
          ((?P<MAX>\\d+)-max\\s)?
          (?P<PLAY>\\(Play\\sMoney\\)\\s)?
          (Seat\\s\\#(?P<BUTTON>\\d+)\\sis\\sthe\\sbutton)?""",
        re.MULTILINE | re.VERBOSE,
    )

    re_TourNo = re.compile(r"Table\s'T(?P<TOURNO>\d+)\s\[(?P<TABLENO>\d+)\]'")

    re_identify = re.compile(r"^\#\d+:")
    re_SplitHands = re.compile("(?:\\s?\n){2,}")
    re_TailSplitHands = re.compile("(\n\n\n+)")
    re_Button = re.compile(r"Seat #?(?P<BUTTON>\d+) is the button", re.MULTILINE)
    re_Board = re.compile(r"\[(?P<CARDS>.+)\]")
    re_Board2 = re.compile(r"\[(?P<C1>\S\S)\] \[(\S\S)?(?P<C2>\S\S) (?P<C3>\S\S)\]")
    re_DateTime = re.compile(
        r"""(?P<Y>[0-9]{4})\-(?P<M>[0-9]{2})\-(?P<D>[0-9]{2})[ ]+(?P<H>[0-9]+):(?P<MIN>[0-9]+):(?P<S>[0-9]+)""",
        re.MULTILINE,
    )
    # revised re including timezone (not currently used):
    # re_DateTime     = re.compile("""(?P<Y>[0-9]{4})\/(?P<M>[0-9]{2})\/(?P<D>[0-9]{2})[\- ]+(?P<H>[0-9]+):(?P<MIN>[0-9]+):(?P<S>[0-9]+) \(?(?P<TZ>[A-Z0-9]+)""", re.MULTILINE)

    # These used to be compiled per player, but regression tests say
    # we don't have to, and it makes life faster.
    re_PostSB = re.compile(
        r"^{PLYR}: posts the small blind {CUR}(?P<SB>[,.0-9]+)".format(**substitutions),
        re.MULTILINE,
    )
    re_PostBB = re.compile(
        r"^{PLYR}: posts the big blind {CUR}(?P<BB>[,.0-9]+)".format(**substitutions),
        re.MULTILINE,
    )
    re_Antes = re.compile(
        r"^{PLYR}: posts ante {CUR}(?P<ANTE>[,.0-9]+)".format(**substitutions),
        re.MULTILINE,
    )
    re_BringIn = re.compile(
        r"^{PLYR} brings[- ]in( low|) for {CUR}(?P<BRINGIN>[,.0-9]+)".format(**substitutions),
        re.MULTILINE,
    )
    re_PostBoth = re.compile(
        r"^{PLYR}: posts blind {CUR}(?P<SBBB>[,.0-9]+)".format(**substitutions),
        re.MULTILINE,
    )
    re_PostStraddle = re.compile(
        r"^{PLYR}: (posts )?straddles? {CUR}(?P<STRADDLE>[,.0-9]+)".format(**substitutions),
        re.MULTILINE,
    )
    re_Action = re.compile(
        r"""^{PLYR}(?P<ATYPE>\sbets|\schecks|\sraises|\scompletes|\scalls|\sfolds|\sdiscards|\sstands\spat|\sdraws)(\s{CUR}(?P<BET>[,.\d]+))?(\sto\s{CUR}(?P<BETTO>[,.\d]+))?\s*(,\sand\sis\sall.in)?(and\shas\sreached\sthe\s\[{CUR}\d\.,]+\scap)?(\son|\scards?)?(\s\(disconnect\))?(\s\[(?P<CARDS>.+?)\]\sdraws\s\[(?P<DRAWS1>.+?)\](\s\[(?P<DRAWS2>.+?)\])?)?\s*$""".format(
            **substitutions
        ),
        re.MULTILINE | re.VERBOSE,
    )
    re_ShowdownAction = re.compile(
        r"^{} shows \[(?P<CARDS>.*)\]".format(substitutions["PLYR"]),
        re.MULTILINE,
    )
    re_sitsOut = re.compile("^{} sits out".format(substitutions["PLYR"]), re.MULTILINE)
    # re_ShownCards       = re.compile("^Seat (?P<SEAT>[0-9]+): %(PLYR)s %(BRKTS)s(?P<SHOWED>showed|mucked) \[(?P<CARDS>.*)\]( and (lost|(won|collected) \(%(CUR)s(?P<POT>[.\d]+)\)) with (?P<STRING>.+?)(,\sand\s(won\s\(%(CUR)s[.\d]+\)|lost)\swith\s(?P<STRING2>.*))?)?$" % substitutions, re.MULTILINE)
    # bd43 wins (279.50) from pot
    re_CollectPot = re.compile(
        r"^{PLYR} wins (pot )?(side pot \d )?\((?P<POT>[,.\d]+)\)( from pot)?".format(**substitutions),
        re.MULTILINE,
    )
    re_CashedOut = re.compile(r"cashed\sout\sthe\shand")
    re_WinningRankOne = re.compile(
        r"^{PLYR} wins the tournament and receives {CUR}(?P<AMT>[,\.0-9]+) - congratulations!$".format(**substitutions),
        re.MULTILINE,
    )
    re_WinningRankOther = re.compile(
        r"^{PLYR} finished the tournament in (?P<RANK>[0-9]+)(st|nd|rd|th) place and received {CUR}(?P<AMT>[,.0-9]+)\.$".format(
            **substitutions
        ),
        re.MULTILINE,
    )
    re_RankOther = re.compile(
        "^{PLYR} finished the tournament in (?P<RANK>[0-9]+)(st|nd|rd|th) place$".format(**substitutions),
        re.MULTILINE,
    )
    re_Cancelled = re.compile(r"Hand\scancelled", re.MULTILINE)
    re_Uncalled = re.compile(
        r"^Uncalled bet \({CUR}(?P<BET>[,.\d]+)\) returned to {PLYR}$".format(**substitutions),
        re.MULTILINE,
    )
    # APTEM-89 wins the $0.27 bounty for eliminating Hero
    # ChazDazzle wins the 22000 bounty for eliminating berkovich609
    # JKuzja, vecenta split the $50 bounty for eliminating ODYSSES
    re_Bounty = re.compile(
        r"^{PLYR} (?P<SPLIT>split|wins) the {CUR}(?P<AMT>[,\.0-9]+) bounty for eliminating (?P<ELIMINATED>.+?)$".format(
            **substitutions
        ),
        re.MULTILINE,
    )
    # Amsterdam71 wins $19.90 for eliminating MuKoJla and their own bounty increases by $19.89 to $155.32
    # Amsterdam71 wins $4.60 for splitting the elimination of Frimble11 and their own bounty increases by $4.59 to $41.32
    # Amsterdam71 wins the tournament and receives $230.36 - congratulations!
    re_Progressive = re.compile(
        r"""
                        ^{PLYR}\swins\s{CUR}(?P<AMT>[,\.0-9]+)\s
                        for\s(splitting\sthe\selimination\sof|eliminating)\s(?P<ELIMINATED>.+?)\s
                        and\stheir\sown\sbounty\sincreases\sby\s{CUR}(?P<INCREASE>[\.0-9]+)\sto\s{CUR}(?P<ENDAMT>[\.0-9]+)$""".format(
            **substitutions
        ),
        re.MULTILINE | re.VERBOSE,
    )

    re_STP = re.compile(
        r"""
                        STP\sadded:\s{CUR}(?P<AMOUNT>[,\.0-9]+)""".format(**substitutions),
        re.MULTILINE | re.VERBOSE,
    )

    re_Rake = re.compile(r"^Rake\s(?P<RAKE>[,.0-9]+)$", re.MULTILINE)
    re_Split = re.compile(r"\*\*\* BOARD 1 - FLOP \*\*\*")
    re_Table = re.compile(
        r"^\s?Table\s(ID\s)?\'(?P<TABLE>.+?)\'\s",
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
                "BRKTS": r"(\(button\) |\(small blind\) |\(big blind\) |\(button\) \(small blind\) |\(button\) \(big blind\) )?",
                "CUR": "(\\$|\xe2\x82\xac|\u20ac||\\£|)",
            }
            self.re_HeroCards = re.compile(
                r"^Dealt to {PLYR}:(?: \[(?P<OLDCARDS>.+?)\])?( \[(?P<NEWCARDS>.+?)\])".format(**subst),
                re.MULTILINE,
            )

    def readSupportedGames(self):
        return [
            ["ring", "hold", "nl"],
            ["ring", "hold", "pl"],
            ["ring", "hold", "fl"],
            ["ring", "hold", "pn"],
            ["ring", "stud", "fl"],
            ["ring", "stud", "pl"],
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

    def processHand(self, handText):
        """The numeric KingsClub-format header does not prove a native room."""
        declaration = self.source_declaration
        if declaration and (
            declaration.kind != SourceKind.NATIVE or declaration.room != "KingsClub"
            or declaration.network not in (None, "KingsClub") or declaration.id_namespace not in (None, "KingsClub")
        ):
            self.provenance_counts[SourceReason.CONFLICT.value] = (
                self.provenance_counts.get(SourceReason.CONFLICT.value, 0) + 1
            )
            raise FpdbParseError("Conflicting KingsClub source declaration")
        header = self.re_GameInfo.search(handText)
        if header is None:
            raise FpdbParseError("Missing KingsClub source header")
        hand = super().processHand(handText)
        if str(hand.handid) != header["HID"]:
            raise FpdbParseError("Conflicting KingsClub hand identifier")
        decision = resolve_provenance(text_format="KingsClub", compatible_room="KingsClub", declaration=declaration)
        hand.source_provenance = replace(decision, source_hand_id=header["HID"])
        return hand

    def determineGameType(self, handText):
        info: dict[str, Any] = {}
        m = self.re_GameInfo.search(handText)
        if not m:
            tmp = handText[0:200]
            log.error(f"determine GameType not found: '{tmp}'")
            raise FpdbParseError

        mg = m.groupdict()
        if "LIMIT" in mg:
            info["limitType"] = self.limits[mg["LIMIT"]]
        if "GAME" in mg:
            (info["base"], info["category"]) = self.games[mg["GAME"]]
        if "SB" in mg and mg["SB"] is not None:
            info["sb"] = self.clearMoneyString(mg["SB"])
        if "BB" in mg and mg["BB"] is not None:
            info["bb"] = self.clearMoneyString(mg["BB"])

        m1 = self.re_TourNo.search(handText)
        if m1:
            info["type"] = "tour"
            info["currency"] = "T$"
        else:
            info["type"] = "ring"
            info["currency"] = "USD"

        m2 = self.re_Split.search(handText)
        if m2:
            info["split"] = True
        else:
            info["split"] = False

        m3 = self.re_Table.search(handText)
        if m3 and "AOF" in m3.group("TABLE"):
            info["category"] = "aof_omaha"

        if info["limitType"] == "fl" and info["bb"] is not None:
            if info["type"] == "ring":
                try:
                    info["sb"] = self.Lim_Blinds[self.clearMoneyString(mg["BB"])][0]
                    info["bb"] = self.Lim_Blinds[self.clearMoneyString(mg["BB"])][1]
                except KeyError:
                    info["sb"] = str(
                        (Decimal(self.clearMoneyString(mg["SB"])) / 2).quantize(
                            Decimal("0.01"),
                        ),
                    )
                    info["bb"] = str(
                        Decimal(self.clearMoneyString(mg["SB"])).quantize(
                            Decimal("0.01"),
                        ),
                    )
                    # tmp = handText[0:200]
                    # log.error(_("KingsClubToFpdb.determineGameType: Lim_Blinds has no lookup for '%s' - '%s'") % (mg['BB'], tmp))
                    # raise FpdbParseError
            else:
                info["sb"] = str(
                    (Decimal(self.clearMoneyString(mg["SB"])) / 2).quantize(
                        Decimal("0.01"),
                    ),
                )
                info["bb"] = str(
                    Decimal(self.clearMoneyString(mg["SB"])).quantize(Decimal("0.01")),
                )

        return info

    def readHandInfo(self, hand) -> None:
        # First check if partial
        if hand.handText.count("*** SUMMARY *") != 1:
            self.raise_summary_partial(hand, "*** SUMMARY *")

        info = {}
        m = self.re_HandInfo.search(hand.handText, re.DOTALL)
        m1 = self.re_DateTime.finditer(hand.handText, re.DOTALL)
        m2 = self.re_GameInfo.search(hand.handText)
        m3 = self.re_TourNo.search(hand.handText)
        if m is None or m1 is None or m2 is None:
            tmp = hand.handText[0:200]
            log.error(f"readHandInfo failed: '{tmp}'")
            raise FpdbParseError

        info.update(m.groupdict())
        info.update(m2.groupdict())
        if m3 is not None:
            info.update(m3.groupdict())
        # 2008/11/12 10:00:48 CET [2008/11/12 4:00:48 ET] # (both dates are parsed so ET date overrides the other)
        # 2008/08/17 - 01:14:43 (ET)
        # 2008/09/07 06:23:14 ET
        # 2021-01-02 15:39:12
        datetimestr = "2000/01/01 00:00:00"  # default used if time not found
        for a in m1:
            datetimestr = "{}/{}/{} {}:{}:{}".format(
                a.group("Y"),
                a.group("M"),
                a.group("D"),
                a.group("H"),
                a.group("MIN"),
                a.group("S"),
            )
            # tz = a.group('TZ')  # just assume ET??
            # print "   tz = ", tz, " datetime =", datetimestr
        hand.startTime = datetime.datetime.strptime(
            datetimestr,
            "%Y/%m/%d %H:%M:%S",
        )  # also timezone at end, e.g. " ET"
        hand.startTime = HandHistoryConverter.changeTimezone(
            hand.startTime,
            "ET",
            "UTC",
        )

        # log.debug("readHandInfo: %s" % info)
        for key in info:
            if key == "HID":
                hand.handid = info[key]
            if key == "TOURNO":
                hand.tourNo = info[key]
            if key == "TABLE":
                if "TABLENO" in info:
                    hand.tablename = info["TABLENO"]
                else:
                    hand.tablename = info[key]
            if key == "BUTTON":
                hand.buttonpos = info[key]
        if self.re_Cancelled.search(hand.handText):
            msg = f"Hand '{hand.handid}' was cancelled."
            raise FpdbHandPartial(msg)

    def readButton(self, hand) -> None:
        m = self.re_Button.search(hand.handText)
        if m:
            hand.buttonpos = int(m.group("BUTTON"))
        else:
            log.info("readButton not found")

    def readPlayerStacks(self, hand) -> None:
        pre, post = hand.handText.split("*** SUMMARY *")
        m = self.re_PlayerInfo.finditer(pre)
        for a in m:
            hand.addPlayer(
                int(a.group("SEAT")),
                a.group("PNAME"),
                (
                    str(Decimal(self.clearMoneyString(a.group("CASH"))) * 100)
                    if hand.tourNo is not None
                    else self.clearMoneyString(a.group("CASH"))
                ),
            )

    def markStreets(self, hand) -> None:  # noqa: PLR0915
        if hand.gametype["category"] == "studhilo":
            opening = hand.handText.split("*** 3RD STREET ***", 1)[0]
            if any(len(deal.group("NEWCARDS").split()) == 3 for deal in self.re_HeroCards.finditer(opening)):
                self._mark_stud_completion_streets(hand)
                return
        if hand.gametype["category"] == "archie":
            self._mark_archie_streets(hand)
            return
        if hand.gametype["category"] == "sstudhilo":
            self._mark_super_stud_streets(hand)
            return
        if hand.gametype["category"] == "ari":
            self._mark_ari_streets(hand)
            return
        # There is no marker between deal and draw in KingsClubPkr A5 single draw
        #  this upsets the accounting, incorrectly sets handsPlayers.cardxx and
        #  in consequence the mucked-display is incorrect.
        # Attempt to fix by inserting a DRAW marker into the hand text attribute

        if hand.gametype["category"] == "a5_1draw":
            # isolate the first discard/stand pat line (thanks Carl for the regex)
            discard_split = re.split(
                r"(?:(.+(?: stands pat| discards| draws).+))",
                hand.handText,
                flags=re.DOTALL,
            )
            if len(hand.handText) == len(discard_split[0]):
                # handText was not split, no DRAW street occurred
                pass
            else:
                # DRAW street found, reassemble, with DRAW marker added
                discard_split[0] += "*** 1ST DRAW ***\r\n"
                hand.handText = ""
                for i in discard_split:
                    hand.handText += i

        # PREFLOP = ** Dealing down cards **
        # This re fails if,  say, river is missing; then we don't get the ** that starts the river.
        if hand.gametype["split"]:
            m = re.search(
                r"\*\*\* HOLE CARDS \*\*\*(?P<PREFLOP>.+(?=\*\*\* BOARD 1 - FLOP \*\*\*)|.+)"
                r"(\*\*\* BOARD 1 - FLOP \*\*\* (?P<FLOP1>\[(\S\S ?)?\S\S \S\S\].+(?=\*\*\* BOARD 2 - FLOP \*\*\*)|.+))?"
                r"(\*\*\* BOARD 2 - FLOP \*\*\* (?P<FLOP2>\[(\S\S ?)?\S\S \S\S\].+(?=\*\*\* BOARD 1 - TURN \*\*\*)|.+))?"
                r"(\*\*\* BOARD 1 - TURN \*\*\* \[\S\S \S\S \S\S] (?P<TURN1>\[\S\S\].+(?=\*\*\* BOARD 2 - TURN \*\*\*)|.+))?"
                r"(\*\*\* BOARD 2 - TURN \*\*\* \[\S\S \S\S \S\S] (?P<TURN2>\[\S\S\].+(?=\*\*\* BOARD 1 - RIVER \*\*\*)|.+))?"
                r"(\*\*\* BOARD 1 - RIVER \*\*\* \[\S\S \S\S \S\S \S\S] (?P<RIVER1>\[\S\S\].+?(?=\*\*\* BOARD 2 - RIVER \*\*\*)|.+))?"
                r"(\*\*\* BOARD 2 - RIVER \*\*\* \[\S\S \S\S \S\S \S\S] (?P<RIVER2>\[\S\S\].+))?",
                hand.handText,
                re.DOTALL,
            )
        elif hand.gametype["category"] in Card.BOARD_DRAW_CATEGORIES:
            # Drawmaha draws *and* deals a board: each of its three rounds
            # prints the flop, turn or river card it deals in the street header.
            # The board is captured into its own named group through a
            # lookahead, so the draw street keeps exactly the text it always
            # had and the discards stay where they were (#1157).
            m = re.search(
                r"(?P<DEAL>.+(?=\*\*\* FLOP \*\*\*)|.+)"
                r"(\*\*\* FLOP \*\*\*(?=(?P<FLOP>\s*\[[^\]]+\]))?"
                r"(?P<DRAWONE> (\[\S\S\] )?\[(\S\S ?)?\S\S \S\S\].+(?=\*\*\* TURN \*\*\*)|.+))?"
                r"(\*\*\* TURN \*\*\* \[\S\S \S\S \S\S] (?=(?P<TURN>\[[^\]]+\]))?"
                r"(?P<DRAWTWO>\[\S\S\].+(?=\*\*\* RIVER \*\*\*)|.+))?"
                r"(\*\*\* RIVER \*\*\* \[\S\S \S\S \S\S \S\S] (?=(?P<RIVER>\[[^\]]+\]))?"
                r"(?P<DRAWTHREE>\[\S\S\].+))?",
                hand.handText,
                re.DOTALL,
            )
        elif hand.gametype["base"] in ("hold"):
            arr = hand.handText.split("*** HOLE CARDS ***")
            if len(arr) > 1:
                pre, post = arr
            else:
                post = arr[0]
            m = re.search(
                r"(?P<PREFLOP>(.+(?P<FLOPET>\[\S\S\]))?.+(?=\*\*\* FLOP \*\*\*)|.+)"
                r"(\*\*\* FLOP \*\*\*(?P<FLOP> (\[\S\S\] )?\[(\S\S ?)?\S\S \S\S\].+(?=\*\*\* TURN \*\*\*)|.+))?"
                r"(\*\*\* TURN \*\*\* \[\S\S \S\S \S\S] (?P<TURN>\[\S\S\].+(?=\*\*\* RIVER \*\*\*)|.+))?"
                r"(\*\*\* RIVER \*\*\* \[\S\S \S\S \S\S \S\S] (?P<RIVER>\[\S\S\].+))?",
                post,
                re.DOTALL,
            )

        elif hand.gametype["base"] in ("stud"):
            arr = hand.handText.split("*** 3RD STREET ***")
            if self.re_BringIn.search(arr[0]):
                m = re.search(
                    r"(?P<THIRD>.+(?=\*\*\* 3RD STREET \*\*\*)|.+)"
                    r"(\*\*\* 3RD STREET \*\*\*(?P<FOURTH>.+(?=\*\*\* 4TH STREET \*\*\*)|.+))?"
                    r"(\*\*\* 4TH STREET \*\*\*(?P<FIFTH>.+(?=\*\*\* 5TH STREET \*\*\*)|.+))?"
                    r"(\*\*\* 5TH STREET \*\*\*(?P<SIXTH>.+(?=\*\*\* 6TH STREET \*\*\*)|.+))?"
                    r"(\*\*\* 6TH STREET \*\*\*(?P<SEVENTH>.+))?",
                    hand.handText,
                    re.DOTALL,
                )
            else:
                m = re.search(
                    r"(?P<ANTES>.+(?=\*\*\* 3RD STREET \*\*\*)|.+)"
                    r"(\*\*\* 3RD STREET \*\*\*(?P<THIRD>.+(?=\*\*\* 4TH STREET \*\*\*)|.+))?"
                    r"(\*\*\* 4TH STREET \*\*\*(?P<FOURTH>.+(?=\*\*\* 5TH STREET \*\*\*)|.+))?"
                    r"(\*\*\* 5TH STREET \*\*\*(?P<FIFTH>.+(?=\*\*\* 6TH STREET \*\*\*)|.+))?"
                    r"(\*\*\* 6TH STREET \*\*\*(?P<SIXTH>.+(?=\*\*\* 7TH STREET \*\*\*)|.+))?"
                    r"(\*\*\* 7TH STREET \*\*\*(?P<SEVENTH>.+))?",
                    hand.handText,
                    re.DOTALL,
                )
        elif hand.gametype["base"] in ("draw"):
            if hand.gametype["category"] in ("27_1draw", "fivedraw"):
                m = re.search(
                    r"(?P<PREDEAL>.+(?=\*\*\* 1ST BETTING ROUND \*\*\*)|.+)"
                    r"(\*\*\* 1ST BETTING ROUND \*\*\*(?P<DEAL>.+(?=\*\*\* 1ST DRAW \*\*\*)|.+))?"
                    r"(\*\*\* 1ST DRAW \*\*\*(?P<DRAWONE>.+))?",
                    hand.handText,
                    re.DOTALL,
                )
            elif hand.gametype["category"] == "a5_1draw":
                m = re.search(
                    r"(?P<DEAL>.+(?=\*\*\* 1ST DRAW \*\*\*)|.+)" r"(\*\*\* 1ST DRAW \*\*\*(?P<DRAWONE>.+))?",
                    hand.handText,
                    re.DOTALL,
                )
            else:
                m = re.search(
                    r"(?P<PREDEAL>.+(?=\*\*\* 1ST BETTING ROUND \*\*\*)|.+)"
                    r"(\*\*\* 1ST BETTING ROUND \*\*\*(?P<DEAL>.+(?=\*\*\* 1ST DRAW \*\*\*)|.+))?"
                    r"(\*\*\* 1ST DRAW \*\*\*(?P<DRAWONE>.+(?=\*\*\* 2ND DRAW \*\*\*)|.+))?"
                    r"(\*\*\* 2ND DRAW \*\*\*(?P<DRAWTWO>.+(?=\*\*\* 3RD DRAW \*\*\*)|.+))?"
                    r"(\*\*\* 3RD DRAW \*\*\*(?P<DRAWTHREE>.+))?",
                    hand.handText,
                    re.DOTALL,
                )
        hand.addStreets(m)
        if hand.gametype["base"] in ("hold") and not hand.gametype["split"]:
            m1 = re.search(
                r"(\*\*\* BOARD 1 - RIVER \*\*\* \[(?P<FLOP1>\S\S \S\S \S\S) (?P<TURN1>\S\S)] (?P<RIVER1>\[\S\S\].+(?=\*\*\* BOARD 2 - RIVER \*\*\*)|.+))"
                r"(\*\*\* BOARD 2 - RIVER \*\*\* \[(?P<FLOP2>(\S\S|\-) (\S\S|\-) (\S\S|\-)) (?P<TURN2>(\S\S|\-))] (?P<RIVER2>\[\S\S\].+))",
                post,
                re.DOTALL,
            )
            if m1:
                if hand.streets.get("FLOP") is None:
                    hand.streets.update(
                        {"FLOP1": m1.group("FLOP1"), "FLOP2": m1.group("FLOP2")},
                    )
                if hand.streets.get("TURN") is None:
                    hand.streets.update(
                        {"TURN1": m1.group("TURN1"), "TURN2": m1.group("TURN2")},
                    )
                hand.streets.update(
                    {"RIVER1": m1.group("RIVER1"), "RIVER2": m1.group("RIVER2")},
                )
            else:
                m2 = re.search(
                    r"(\*\*\* RIVER \*\*\* \[(?P<FLOP>\S\S \S\S \S\S) (?P<TURN>\S\S)] (?P<RIVER>\[\S\S\].+(?=\*\*\* SUMMARY \*\s?\*\*)|.+))",
                    post,
                    re.DOTALL,
                )
                if m2:
                    if hand.streets.get("FLOP") is None:
                        hand.streets.update({"FLOP": m2.group("FLOP")})
                    if hand.streets.get("TURN") is None:
                        hand.streets.update({"TURN": m2.group("TURN")})
                    hand.streets.update({"RIVER": m2.group("RIVER")})

    def _mark_stud_completion_streets(self, hand) -> None:  # noqa: PLR0915
        """Keep the initial deal and direct completion on third street."""
        labels = ("THIRD", "FOURTH", "FIFTH", "SIXTH", "SEVENTH")
        chunks: dict[str, list[str]] = {"THIRD": []}
        index = 0
        live: set[str] = set()
        dealt: set[str] = set()
        expected: set[str] = set()
        betting = False
        last_marker = None
        pending_marker = False
        bringin_seen = False
        for line in hand.handText.splitlines(keepends=True):
            text = line.rstrip("\r\n")
            marker = re.fullmatch(r"\*\*\* ([34567])(?:RD|TH) STREET \*\*\*", text)
            if marker:
                number = int(marker[1])
                if (last_marker is None and number not in (3, 4)) or (last_marker is not None and number != last_marker + 1):
                    raise FpdbHandPartial("Ambiguous Stud street order")
                if index and dealt != expected:
                    raise FpdbHandPartial("Incomplete Stud street")
                last_marker = number
                pending_marker = number > 3
                continue
            deal = self.re_HeroCards.fullmatch(text)
            action = self.re_Action.fullmatch(text)
            bringin = self.re_BringIn.fullmatch(text)
            if bringin:
                if index or bringin_seen or betting or bringin.group("PNAME") not in live:
                    raise FpdbHandPartial("Contradictory Stud bring-in")
                bringin_seen = True
            if deal:
                name = deal.group("PNAME")
                cards = deal.group("NEWCARDS").split()
                if index == 0 and len(cards) == 3:
                    if name in live:
                        raise FpdbHandPartial("Duplicate Stud initial deal")
                    live.add(name)
                elif len(cards) == 1:
                    if index == 0 or name in dealt or betting or pending_marker:
                        if index >= 4 or (index and dealt != expected):
                            raise FpdbHandPartial("Incomplete Stud street")
                        index += 1
                        chunks[labels[index]] = []
                        expected, dealt, betting = set(live), set(), False
                        pending_marker = False
                    if name not in expected or name in dealt:
                        raise FpdbHandPartial("Contradictory Stud street deal")
                    dealt.add(name)
                else:
                    raise FpdbHandPartial("Contradictory Stud deal")
            if action:
                if pending_marker:
                    raise FpdbHandPartial("Stud action before street deal")
                if action.group("PNAME") not in live:
                    raise FpdbHandPartial("Stud action without an initial deal")
                betting = True
                if action.group("ATYPE").strip() == "folds":
                    live.discard(action.group("PNAME"))
            chunks[labels[index]].append(line)
        if pending_marker or (index and dealt != expected):
            raise FpdbHandPartial("Incomplete Stud street")
        hand.streets.update({s: "".join(chunks[s]) if s in chunks else None for s in labels})
        hand.kingsClubCompletionDeals = True

    def _mark_super_stud_streets(self, hand) -> None:
        """Split explicit streets or the room's blocks of single-card deals."""
        lines = hand.handText.splitlines(keepends=True)
        chunks: dict[str, list[str]] = {"THIRD": []}
        street = "THIRD"
        count = 0
        actors: set[str] = set()
        live: set[str] = set()
        expected: set[str] = set()
        betting = False
        explicit = bool(re.search(r"\*\*\* [4567]TH STREET \*\*\*", hand.handText))
        labels = ("FOURTH", "FIFTH", "SIXTH", "SEVENTH")
        for line in lines:
            marker = re.fullmatch(r"\*\*\* ([4567])(?:TH) STREET \*\*\*\s*", line)
            if marker:
                index = int(marker.group(1)) - 4
                if index != count:
                    raise FpdbHandPartial("Ambiguous Super Stud street order")
                street = labels[index]
                chunks[street] = []
                count += 1
                actors = set()
                betting = False
                continue
            deal = self.re_HeroCards.fullmatch(line.rstrip("\r\n"))
            action = self.re_Action.fullmatch(line.rstrip("\r\n"))
            if deal and len(deal.group("NEWCARDS").split()) == 5:
                live.add(deal.group("PNAME"))
            if deal and len(deal.group("NEWCARDS").split()) == 1:
                name = deal.group("PNAME")
                if street == "THIRD" or name in actors or betting:
                    if explicit:
                        raise FpdbHandPartial("Mixed marked and unmarked Super Stud streets")
                    if not explicit and actors and actors != expected:
                        raise FpdbHandPartial("Incomplete Super Stud street")
                    if count >= 4:
                        raise FpdbHandPartial("Too many Super Stud streets")
                    street = labels[count]
                    chunks[street] = []
                    count += 1
                    actors = set()
                    expected = set(live)
                    betting = False
                actors.add(name)
            elif actors and action:
                betting = True
            if action and action.group("ATYPE").strip() == "folds":
                live.discard(action.group("PNAME"))
            chunks[street].append(line)
        if not explicit and actors and actors != expected:
            raise FpdbHandPartial("Incomplete Super Stud street")
        hand.streets.update({s: "".join(chunks[s]) if s in chunks else None for s in ("THIRD", *labels)})

    def _ari_board(self, hand):
        lines = hand.handText.splitlines(keepends=True)
        boards = [
            (i, re.fullmatch(r"\*\*\* 1ST FLOP CARD \*\*\* \[([2-9TJQKA][cdhs])\]\s*", line))
            for i, line in enumerate(lines)
            if "1ST FLOP CARD" in line
        ]
        if len(boards) != 1:
            raise FpdbHandPartial("Ari requires exactly one exposed community card")
        board_index, board = boards[0]
        if board is None:
            raise FpdbHandPartial("Ari requires exactly one exposed community card")
        for line in lines:
            if line.startswith("Dealt to ") or re.search(r"\b(?:draws|discards|shows|showed|mucked)\b", line):
                cards = re.findall(r"\b[2-9TJQKA][cdhs]\b", line)
                if board.group(1) in cards:
                    raise FpdbHandPartial("Ari exposed card also appears in private cards")
        return lines, board_index, board.group(1)

    def _mark_archie_streets(self, hand):
        """Recover three unmarked draws only from complete ordered exchanges."""
        lines = hand.handText.splitlines(keepends=True)
        live = {
            match.group("PNAME")
            for pattern in (self.re_PostSB, self.re_PostBB, self.re_HeroCards)
            for match in pattern.finditer(hand.handText)
        }
        folded = set()
        starts: list[int] = []
        seen: set[str] = set()
        expected: set[str] = set()
        betting = False
        for index, line in enumerate(lines):
            if line.startswith("*** SUMMARY"):
                break
            action = self.re_Action.fullmatch(line.rstrip("\r\n"))
            if not action:
                if re.search(r"\b(?:draws|stands pat|discards)\b", line) and not line.startswith("***"):
                    raise FpdbHandPartial("Unrecognized Archie exchange")
                continue
            name, kind = action["PNAME"], action["ATYPE"].strip()
            if kind not in ("draws", "stands pat", "discards"):
                if not starts:
                    live.add(name)
                elif seen != expected:
                    raise FpdbHandPartial("Incomplete Archie draw")
                else:
                    betting = True
                if kind == "folds":
                    folded.add(name)
                continue
            if kind == "draws" and not re.fullmatch(r"[1-5]", action["BET"] or ""):
                raise FpdbHandPartial("Invalid Archie draw count")
            if kind == "discards" and (
                not action["CARDS"] or not 1 <= len(action["CARDS"].split()) <= 5
            ):
                raise FpdbHandPartial("Invalid Archie discard")
            if kind == "discards" and action["DRAWS1"] is not None and (
                action["DRAWS2"] is not None or len(action["DRAWS1"].split()) != len(action["CARDS"].split())
            ):
                raise FpdbHandPartial("Inconsistent Archie replacement count")
            if not starts or betting or name in seen:
                if starts and seen != expected:
                    raise FpdbHandPartial("Ambiguous Archie draw boundary")
                starts.append(index)
                expected = live - folded
                seen = set()
                betting = False
            if name not in expected or name in seen or len(starts) > 3:
                raise FpdbHandPartial("Invalid Archie draw actor")
            seen.add(name)
        if len(starts) != 3 or seen != expected:
            raise FpdbHandPartial("Archie requires three complete draws")
        self._validate_ari_draw_order(lines, starts)
        chunks = ["".join(lines[:starts[0]])]
        chunks.extend("".join(lines[start:end]) for start, end in zip(starts, starts[1:] + [len(lines)]))
        match = re.fullmatch(
            r"(?P<DEAL>[^\0]*)\0(?P<DRAWONE>[^\0]*)\0(?P<DRAWTWO>[^\0]*)\0(?P<DRAWTHREE>[^\0]*)",
            "\0".join(chunks),
        )
        hand.addStreets(match)

    def _mark_ari_streets(self, hand) -> None:
        """Recover unmarked draws only when every live seat has explicit evidence."""
        lines, board_index, board_card = self._ari_board(hand)
        first_draw = None
        starts = []
        seen = []
        live = {
            match.group("PNAME")
            for pattern in (self.re_PostSB, self.re_PostBB, self.re_HeroCards)
            for match in pattern.finditer(hand.handText)
        }
        folded = set()
        round_expected = set()
        betting_after_draw = False
        for i, line in enumerate(lines):
            if line.startswith("*** SUMMARY"):
                break
            action = self.re_Action.fullmatch(line.rstrip("\r\n"))
            if not action:
                if re.search(r"\b(?:draws|stands pat|discards)\b", line) and not line.startswith("***"):
                    raise FpdbHandPartial("Unrecognized Ari exchange")
                continue
            name, kind = action.group("PNAME"), action.group("ATYPE").strip()
            if kind not in ("draws", "stands pat", "discards"):
                if first_draw is None:
                    if i < board_index:
                        raise FpdbHandPartial("Ari betting precedes exposed card")
                    live.add(name)
                elif seen:
                    betting_after_draw = True
                if kind == "folds":
                    folded.add(name)
                continue
            if i <= board_index:
                raise FpdbHandPartial("Ari draw precedes exposed card")
            if kind == "draws" and not re.fullmatch(r"[1-5]", action.group("BET") or ""):
                raise FpdbHandPartial("Ari requires explicit pat or a draw of one to five")
            if kind == "discards" and not action.group("CARDS"):
                raise FpdbHandPartial("Unresolved Ari discard")
            if first_draw is None:
                first_draw = i
                starts.append(i)
                round_expected = live - folded
            elif betting_after_draw or name in seen:
                if set(seen) != round_expected:
                    raise FpdbHandPartial("Incomplete or ambiguous Ari draw")
                starts.append(i)
                seen = []
                betting_after_draw = False
                round_expected = live - folded
            if name in folded or name in seen:
                raise FpdbHandPartial("Invalid Ari draw actor")
            seen.append(name)
        if first_draw is None or len(starts) != 3 or set(seen) != round_expected:
            raise FpdbHandPartial("Ari requires three complete explicit draws")
        self._assign_ari_streets(hand, lines, starts, board_card)

    def _assign_ari_streets(self, hand, lines, starts, board_card) -> None:
        self._validate_ari_draw_order(lines, starts)
        chunks = ["".join(lines[: starts[0]])]
        chunks.extend("".join(lines[start:end]) for start, end in zip(starts, starts[1:] + [len(lines)]))
        match = re.fullmatch(
            r"(?P<DEAL>[^\0]*)\0(?P<DRAWONE>[^\0]*)\0(?P<DRAWTWO>[^\0]*)\0(?P<DRAWTHREE>[^\0]*)", "\0".join(chunks)
        )
        hand.addStreets(match)
        hand.streets["FLOPET"] = f"[{board_card}]"

    def _validate_ari_draw_order(self, lines, starts) -> None:
        # A draw order must remain a subsequence of the first round's order.
        order: list[str] = []
        for start, end in zip(starts, starts[1:] + [len(lines)]):
            actors = []
            for line in lines[start:end]:
                action = self.re_Action.fullmatch(line.rstrip("\r\n"))
                if action and action.group("ATYPE").strip() in ("draws", "stands pat", "discards"):
                    actors.append(action.group("PNAME"))
            if not order:
                order = actors
            elif actors != [name for name in order if name in actors]:
                raise FpdbHandPartial("Ambiguous Ari actor order")

    def readCommunityCards(
        self,
        hand,
        street,
    ) -> None:  # street has been matched by markStreets, so exists in this hand
        if (
            street != "FLOPET" or hand.streets.get("FLOP") is None
        ):  # a list of streets which get dealt community cards (i.e. all but PREFLOP)
            if street in ("FLOP1", "TURN1", "FLOP2", "TURN2") and not hand.gametype["split"]:
                hand.setCommunityCards(street, hand.streets[street].split(" "))
            else:
                m = self.re_Board.search(hand.streets[street])
                if m:
                    hand.setCommunityCards(street, m.group("CARDS").split(" "))
                elif street in ("FLOP", "TURN"):
                    hand.setCommunityCards(street, hand.streets[street].split(" "))
        if street in ("FLOP1", "TURN1", "RIVER1", "FLOP2", "TURN2", "RIVER2"):
            hand.runItTimes = 2

    def readSTP(self, hand) -> None:
        log.debug("read Splash the Pot")
        m = self.re_STP.search(hand.handText)
        if m:
            hand.addSTP(m.group("AMOUNT"))

    def readAntes(self, hand) -> None:
        log.debug("reading antes")
        m = self.re_Antes.finditer(hand.handText)
        pnames = set()
        for player in m:
            # ~ logging.debug("hand.addAnte(%s,%s)" %(player.group('PNAME'), player.group('ANTE')))
            if player.group("PNAME") in pnames and hand.gametype["category"] == "6_holdem":
                hand.addBlind(
                    player.group("PNAME"),
                    "button blind",
                    (
                        str(Decimal(self.clearMoneyString(player.group("ANTE"))) * 100)
                        if hand.tourNo is not None
                        else self.clearMoneyString(player.group("ANTE"))
                    ),
                )
            else:
                hand.addAnte(
                    player.group("PNAME"),
                    (
                        str(Decimal(self.clearMoneyString(player.group("ANTE"))) * 100)
                        if hand.tourNo is not None
                        else self.clearMoneyString(player.group("ANTE"))
                    ),
                )
            pnames.add(player.group("PNAME"))

    def readBringIn(self, hand) -> None:
        m = self.re_BringIn.search(hand.handText, re.DOTALL)
        if m:
            # ~ logging.debug("readBringIn: %s for %s" %(m.group('PNAME'),  m.group('BRINGIN')))
            hand.addBringIn(
                m.group("PNAME"),
                (
                    str(Decimal(self.clearMoneyString(m.group("BRINGIN"))) * 100)
                    if hand.tourNo is not None
                    else self.clearMoneyString(m.group("BRINGIN"))
                ),
            )

    def readBlinds(self, hand) -> None:
        for a in self.re_PostSB.finditer(hand.handText):
            hand.addBlind(
                a.group("PNAME"),
                "small blind",
                (
                    str(Decimal(self.clearMoneyString(a.group("SB"))) * 100)
                    if hand.tourNo is not None
                    else self.clearMoneyString(a.group("SB"))
                ),
            )
        for a in self.re_PostBB.finditer(hand.handText):
            hand.addBlind(
                a.group("PNAME"),
                "big blind",
                (
                    str(Decimal(self.clearMoneyString(a.group("BB"))) * 100)
                    if hand.tourNo is not None
                    else self.clearMoneyString(a.group("BB"))
                ),
            )
        for a in self.re_PostBoth.finditer(hand.handText):
            hand.addBlind(
                a.group("PNAME"),
                "big blind",
                (
                    str(Decimal(self.clearMoneyString(a.group("SBBB"))) * 100)
                    if hand.tourNo is not None
                    else self.clearMoneyString(a.group("SBBB"))
                ),
            )
        for a in self.re_PostStraddle.finditer(hand.handText):
            hand.addBlind(
                a.group("PNAME"),
                "straddle",
                (
                    str(Decimal(self.clearMoneyString(a.group("STRADDLE"))) * 100)
                    if hand.tourNo is not None
                    else self.clearMoneyString(a.group("STRADDLE"))
                ),
            )

    def readHoleCards(self, hand) -> None:
        if getattr(hand, "kingsClubCompletionDeals", False):
            self._read_stud_completion_cards(hand)
            return
        if hand.gametype["category"] == "sstudhilo":
            self._read_super_stud_cards(hand)
            return
        #    streets PREFLOP, PREDRAW, and THIRD are special cases beacause
        #    we need to grab hero's cards
        for street in ("PREFLOP", "DEAL"):
            if street in hand.streets:
                m = self.re_HeroCards.finditer(hand.streets[street])
                for found in m:
                    #                    if m == None:
                    #                        hand.involved = False
                    #                    else:
                    newcards = [x for x in found.group("NEWCARDS").split(" ") if x != "X"]
                    if hand.gametype["category"] in ("drawmadugi", "archie"):
                        slots = ["0x" if card == "X" else card for card in found.group("NEWCARDS").split(" ")]
                        if len(slots) != 5:
                            raise FpdbParseError("This game requires five initial card slots")
                        if not newcards:
                            hand.addHoleCards(street, found.group("PNAME"), closed=slots, shown=False, mucked=False)
                            continue
                        newcards = slots
                    if len(newcards) > 0:
                        hand.hero = found.group("PNAME")
                        _street = "FLOP" if hand.gametype["category"] == "aof_omaha" else street
                        hand.addHoleCards(
                            _street,
                            hand.hero,
                            closed=newcards,
                            shown=False,
                            mucked=False,
                            dealt=True,
                        )

        for street, text in list(hand.streets.items()):
            if not text or street in ("PREFLOP", "DEAL"):
                continue  # already done these
            m = self.re_HeroCards.finditer(hand.streets[street])
            for found in m:
                player = found.group("PNAME")
                if found.group("NEWCARDS") is None:
                    newcards = []
                else:
                    newcards = [x for x in found.group("NEWCARDS").split(" ") if x != "X"]
                if found.group("OLDCARDS") is None:
                    oldcards = []
                else:
                    oldcards = [x for x in found.group("OLDCARDS").split(" ") if x != "X"]

                if street == "THIRD" and len(newcards) == 3:  # hero in stud game
                    hand.hero = player
                    hand.dealt.add(player)  # need this for stud??
                    hand.addHoleCards(
                        street,
                        player,
                        closed=newcards[0:2],
                        open=[newcards[2]],
                        shown=False,
                        mucked=False,
                        dealt=False,
                    )
                else:
                    hand.addHoleCards(
                        street,
                        player,
                        open=newcards,
                        closed=oldcards,
                        shown=False,
                        mucked=False,
                        dealt=False,
                    )

    def _read_stud_completion_cards(self, hand) -> None:
        seen: set[str] = set()
        holdings: dict[str, list[str]] = {}
        heroes: list[str] = []
        for street in ("THIRD", "FOURTH", "FIFTH", "SIXTH", "SEVENTH"):
            for deal in self.re_HeroCards.finditer(hand.streets.get(street) or ""):
                name = deal.group("PNAME")
                cards = deal.group("NEWCARDS").split()
                old = (deal.group("OLDCARDS") or "").split()
                if old and old != holdings.get(name):
                    raise FpdbHandPartial("Contradictory Stud previous cards")
                if len(cards) != (3 if street == "THIRD" else 1):
                    raise FpdbHandPartial("Invalid Stud street cards")
                for card in cards:
                    if card != "X" and (not re.fullmatch(r"[2-9TJQKA][cdhs]", card) or card in seen):
                        raise FpdbHandPartial("Contradictory Stud cards")
                    if card != "X":
                        seen.add(card)
                cards = ["0x" if card == "X" else card for card in cards]
                if street == "THIRD":
                    if name in holdings:
                        raise FpdbHandPartial("Duplicate Stud initial deal")
                    holdings[name] = deal.group("NEWCARDS").split()
                    if "0x" not in cards:
                        heroes.append(name)
                    hand.addHoleCards(street, name, closed=cards[:2], open=cards[2:])
                else:
                    holdings[name].extend(deal.group("NEWCARDS").split())
                    hand.addHoleCards(street, name, **({"closed": cards} if street == "SEVENTH" else {"open": cards}))
        if len(heroes) == 1:
            hand.hero = heroes[0]
            hand.dealt.add(heroes[0])

    def _read_super_stud_cards(self, hand) -> None:
        third = hand.streets["THIRD"] or ""
        deal_positions = {}
        for deal in self.re_HeroCards.finditer(third):
            name = deal.group("PNAME")
            cards = deal.group("NEWCARDS").split()
            known = [c for c in cards if c != "X"]
            if (
                len(cards) != 5
                or name in hand.superStudDeals
                or len(set(known)) != len(known)
                or any(not re.fullmatch(r"[2-9TJQKA][cdhs]", c) for c in known)
            ):
                raise FpdbHandPartial("Invalid Super Stud initial deal")
            hand.superStudDeals[name] = ["0x" if c == "X" else c for c in cards]
            deal_positions[name] = deal.start()
            if any(c != "X" for c in cards) and cards.count("X") == 0:
                hand.hero = name
                hand.dealt.add(name)
        first_actions = [m.start() for pattern in (self.re_Action, self.re_BringIn) if (m := pattern.search(third))]
        for selection in re.finditer(r"^(.+?) discards cards\. Updated hand \[([^\]]+)\]\s*$", third, re.MULTILINE):
            name, cards = selection.group(1), selection.group(2).split()
            if name not in hand.superStudDeals or name in hand.superStudSelections or len(cards) != 3:
                raise FpdbHandPartial("Invalid Super Stud selection")
            if selection.start() < deal_positions[name] or any(pos < selection.start() for pos in first_actions):
                raise FpdbHandPartial("Super Stud selection timing is unresolved")
            known = [c for c in cards if c != "X"]
            original = hand.superStudDeals[name]
            if (
                len(set(known)) != len(known)
                or any(not re.fullmatch(r"[2-9TJQKA][cdhs]", c) for c in known)
                or any(c not in original and "0x" not in original for c in known)
            ):
                raise FpdbHandPartial("Super Stud selection conflicts with initial deal")
            hand.superStudSelections[name] = ["0x" if c == "X" else c for c in cards]
        for name in hand.superStudDeals:
            cards = hand.superStudSelections.get(name, ["0x"] * 3)
            hand.addHoleCards("THIRD", name, closed=cards[:2], open=cards[2:])
        for street in ("FOURTH", "FIFTH", "SIXTH", "SEVENTH"):
            for deal in self.re_HeroCards.finditer(hand.streets.get(street) or ""):
                cards = deal.group("NEWCARDS").split()
                if len(cards) != 1:
                    raise FpdbHandPartial("Invalid Super Stud street card")
                card = ["0x" if cards[0] == "X" else cards[0]]
                hand.addHoleCards(
                    street, deal.group("PNAME"), **({"closed": card} if street == "SEVENTH" else {"open": card})
                )

    def _read_stand_pat(self, hand, street, action) -> None:
        player = action.group("PNAME")
        cards = action.group("CARDS")
        if hand.gametype["category"] == "archie" and not cards:
            laststreet = hand.allStreets[hand.allStreets.index(street) - 1]
            cards = hand.join_holecards(player, street=laststreet)
        hand.addStandsPat(street, player, cards)

    def readAction(self, hand, street) -> None:  # noqa: PLR0915
        # A split hand deals two boards and bets them together. KingsClub writes
        # the street's betting lines after the second board's line, so the plain
        # street reads them below and a numbered board street would read the
        # very same lines again: its own block carries the cards alone, and
        # readCommunityCards has already taken those.
        if hand.gametype["split"] and street[-1:].isdigit() and street[:-1] in hand.communityStreets:
            return

        s = street + "2" if hand.gametype["split"] and street in hand.communityStreets else street
        if not hand.streets[s]:
            return
        m = self.re_Action.finditer(hand.streets[s])
        for action in m:
            action.groupdict()
            if (
                action.group("ATYPE") in (" discards", " stands pat", " draws")
                and hand.gametype["category"] == "drawmaha"
            ):
                street = "DRAWTWO"
            # log.error("DEBUG: %s acts: %s" % (street, acts))
            if action.group("ATYPE") == " folds":
                hand.addFold(street, action.group("PNAME"))
            elif action.group("ATYPE") == " checks":
                hand.addCheck(street, action.group("PNAME"))
            elif action.group("ATYPE") == " calls":
                hand.addCallTo(
                    street,
                    action.group("PNAME"),
                    (
                        str(Decimal(self.clearMoneyString(action.group("BET"))) * 100)
                        if hand.tourNo is not None
                        else self.clearMoneyString(action.group("BET"))
                    ),
                )
            elif action.group("ATYPE") == " completes" and hand.gametype["base"] == "stud":
                amount = action.group("BETTO") or action.group("BET")
                if not amount:
                    raise FpdbHandPartial("Missing Stud completion amount")
                amount = Decimal(self.clearMoneyString(amount)) * (100 if hand.tourNo is not None else 1)
                hand.addComplete(street, action.group("PNAME"), str(amount))
            elif action.group("ATYPE") == " raises":
                if action.group("BETTO") is not None:
                    hand.addRaiseTo(
                        street,
                        action.group("PNAME"),
                        (
                            str(
                                Decimal(self.clearMoneyString(action.group("BETTO"))) * 100,
                            )
                            if hand.tourNo is not None
                            else self.clearMoneyString(action.group("BETTO"))
                        ),
                    )
                elif action.group("BET") is not None:
                    hand.addCallandRaise(
                        street,
                        action.group("PNAME"),
                        (
                            str(
                                Decimal(self.clearMoneyString(action.group("BET"))) * 100,
                            )
                            if hand.tourNo is not None
                            else self.clearMoneyString(action.group("BET"))
                        ),
                    )
            elif action.group("ATYPE") == " bets":
                if street in ("PREFLOP", "THIRD", "DEAL"):
                    hand.addRaiseTo(
                        street,
                        action.group("PNAME"),
                        (
                            str(
                                Decimal(self.clearMoneyString(action.group("BET"))) * 100,
                            )
                            if hand.tourNo is not None
                            else self.clearMoneyString(action.group("BET"))
                        ),
                    )
                else:
                    hand.addBet(
                        street,
                        action.group("PNAME"),
                        (
                            str(
                                Decimal(self.clearMoneyString(action.group("BET"))) * 100,
                            )
                            if hand.tourNo is not None
                            else self.clearMoneyString(action.group("BET"))
                        ),
                    )
            elif action.group("ATYPE") == " discards":
                player = action.group("PNAME")
                discards = action.group("CARDS").split(" ")
                if action.group("DRAWS1") is not None:
                    drawn = action.group("DRAWS1").split(" ")
                    second_draw = action.group("DRAWS2")
                    second_cards = second_draw.split(" ") if second_draw is not None else None
                    if len(drawn) != len(discards) or (
                        second_cards is not None and len(second_cards) != len(discards)
                    ):
                        raise FpdbHandPartial("Conflicting KingsClub draw count")
                    newcards = [x for x in drawn if x != "X"]
                    laststreet = hand.allStreets[hand.allStreets.index(street) - 1]
                    oldcards = hand.join_holecards(player, True, laststreet)
                    if len(oldcards) in (4, 5) and "0x" not in oldcards and "X" not in discards:
                        try:
                            exchange = reconstruct_exchange(
                                DrawExchangeKey(str(hand.handid), hand.gametype["category"], player, street),
                                count=len(discards), hand_size=len(oldcards), previous=tuple(oldcards),
                                discarded=tuple(discards), replacements=tuple(newcards),
                                source_actions=(len(hand.actions.get(street, ())) + 1,),
                            )
                            # Run-it-twice lists alternative replacements for the same discard.
                            if second_cards is not None:
                                reconstruct_exchange(
                                    exchange.key, count=len(discards), hand_size=len(oldcards),
                                    previous=tuple(oldcards), discarded=tuple(discards),
                                    replacements=tuple(card for card in second_cards if card != "X"),
                                    source_actions=exchange.source_actions,
                                )
                        except ValueError as exc:
                            raise FpdbHandPartial("Conflicting KingsClub draw cards") from exc
                        oldcards = list(exchange.kept)
                    else:
                        for discarded in discards:
                            slot = "0x" if discarded == "X" else discarded
                            if slot in oldcards:
                                oldcards.remove(slot)
                    hand.addHoleCards(
                        street,
                        player,
                        open=newcards,
                        closed=oldcards,
                        shown=False,
                        mucked=False,
                        dealt=False,
                    )
                hand.addDiscard(street, player, len(discards), action.group("CARDS"))
            elif action.group("ATYPE") == " draws":
                hand.addDiscard(
                    street,
                    action.group("PNAME"),
                    self.clearMoneyString(action.group("BET")),
                )
            elif action.group("ATYPE") == " stands pat":
                self._read_stand_pat(hand, street, action)
            else:
                log.debug(
                    f"DEBUG: Unimplemented {'readAction'}: '{action.group('PNAME')}' '{action.group('ATYPE')}'",
                )
        if returned := self.re_Uncalled.search(hand.streets[s]):
            amount = Decimal(self.clearMoneyString(returned["BET"]))
            if hand.tourNo is not None:
                amount *= 100
            hand.addUncalled(s, returned["PNAME"], str(amount))

    def readShowdownActions(self, hand) -> None:
        pass

    def readSummaryInfo(self, summaryInfoList) -> bool:
        log.info("enter method readSummaryInfo.")
        log.debug("Method readSummaryInfo non implemented.")
        return True

    def readCollectPot(self, hand) -> None:
        if (hand.gametype["category"] == "27_1draw" and hand.gametype["limitType"] == "nl") or hand.gametype[
            "base"
        ] == "stud":
            hand.adjustCollected = False
        else:
            hand.adjustCollected = True
        for m in self.re_CollectPot.finditer(hand.handText):
            pot = (
                str(Decimal(self.clearMoneyString(m.group("POT"))) * 100)
                if hand.tourNo is not None
                else self.clearMoneyString(m.group("POT"))
            )
            hand.addCollectPot(player=m.group("PNAME"), pot=pot)
        for m in self.re_Rake.finditer(hand.handText):
            if hand.rakes.get("rake"):
                hand.rakes["rake"] += Decimal(self.clearMoneyString(m.group("RAKE")))
            else:
                hand.rakes["rake"] = Decimal(self.clearMoneyString(m.group("RAKE")))

    def readShownCards(self, hand) -> None:
        if hand.gametype["category"] == "sstudhilo":
            for show in self.re_ShowdownAction.finditer(hand.handText):
                cards = show.group("CARDS").split()
                if len(cards) != 5:
                    raise FpdbHandPartial("Super Stud requires an explicit five-card show")
                name = show.group("PNAME")
                hand.superStudShows[name] = ["0x" if c == "X" else c for c in cards]
                hand.shown.add(name)
            return
        runIt = False
        for shows in self.re_ShowdownAction.finditer(hand.handText):
            player = shows.group("PNAME").replace("Run 1: ", "")
            if "Run 2: " in shows.group("PNAME"):
                runIt = True
            else:
                cards = [x for x in shows.group("CARDS").split(" ") if x != "X"]
                hand.addShownCards(cards, player, shown=True, mucked=False)
        if runIt:
            hand.streetList += ["DRAWTWO"]
            hand.allStreets += ["DRAWTWO"]
            hand.holeStreets += ["DRAWTWO"]
            hand.actionStreets += ["DRAWTWO"]
            hand.streets["DRAWTWO"] = ""
            hand.actions["DRAWTWO"] = []
            hand.holecards["DRAWTWO"] = {}
            for shows in self.re_ShowdownAction.finditer(hand.handText):
                if "Run 2: " in shows.group("PNAME"):
                    cards = [x for x in shows.group("CARDS").split(" ") if x != "X"]
                    hand.addShownCards(
                        cards,
                        shows.group("PNAME").replace("Run 2: ", ""),
                        shown=True,
                        mucked=False,
                    )

    def readTourneyResults(self, hand) -> None:
        """Read tourney results."""
        pass

    def readOther(self, hand) -> None:
        if hand.gametype["category"] == "sstudhilo":
            all_in = set()
            for street in ("THIRD", "FOURTH", "FIFTH", "SIXTH", "SEVENTH"):
                for action in hand.actions.get(street, []):
                    name, kind = action[:2]
                    if name in all_in:
                        raise FpdbHandPartial("Super Stud all-in player has a later betting action")
                    if kind in ("bringin", "calls", "bets", "raises", "completes") and action[-1] is True:
                        all_in.add(name)
            if "rake" not in hand.rakes or not hand.collectees:
                raise FpdbHandPartial("Super Stud requires explicit rake and award evidence")
            # Normalize uncalled bets before checking the observed settlement.
            hand.totalPot()
            gross = sum(hand.pot.committed.values()) + sum(hand.pot.common.values()) + hand.pot.stp
            if gross != sum(hand.collectees.values()) + hand.rakes["rake"]:
                raise FpdbHandPartial("Super Stud settlement does not reconcile with the seat ledger")
            return
        if hand.gametype["category"] != "ari":
            return
        all_in = {
            action[0]
            for action in hand.actions.get("BLINDSANTES", [])
            if len(action) > 3 and action[-1] is True
        }
        for street in hand.actionStreets:
            if street == "BLINDSANTES":
                continue
            for action in hand.actions.get(street, []):
                name, kind = action[:2]
                if kind in ("discards", "stands pat"):
                    continue
                if name in all_in:
                    raise FpdbHandPartial("Ari all-in player has a later betting action")
                if kind in ("raises", "bets", "calls") and action[-1] is True:
                    all_in.add(name)
        if "rake" not in hand.rakes or not hand.collectees:
            raise FpdbHandPartial("Ari requires explicit rake and award evidence")
        # Finalize unmatched bets before comparing the native settlement.
        # The normal Hand lifecycle calls totalPot after readOther.
        hand.totalPot()
        contributions = {
            seat: hand.pot.committed.get(name, Decimal(0)) + hand.pot.common.get(name, Decimal(0))
            for seat, name, *_ in hand.players
        }
        awards = {seat: hand.collectees.get(name, Decimal(0)) for seat, name, *_ in hand.players}
        rake = hand.rakes["rake"]
        gross = sum(contributions.values(), Decimal(0)) + hand.pot.stp
        residual = gross - sum(awards.values(), Decimal(0)) - rake
        net = {seat: awards[seat] - amount for seat, amount in contributions.items()}
        summary = hand.handText.partition("*** SUMMARY ***")[2]
        reported = {}
        for match in re.finditer(r"^Seat (\d+): .+? \([,.0-9]+\) ([+-][,.0-9]+)\s*$", summary, re.MULTILINE):
            seat = int(match.group(1))
            if seat in reported:
                raise FpdbHandPartial("Duplicate Ari seat summary")
            reported[seat] = Decimal(self.clearMoneyString(match.group(2)))
        if residual or any(net.get(seat) != delta for seat, delta in reported.items()):
            raise AriSettlementPartial(
                {
                    "contributions_by_seat": contributions,
                    "awards_by_seat": awards,
                    "net_by_seat": net,
                    "reported_net_by_seat": reported,
                    "rake": rake,
                    "residual": residual,
                }
            )
