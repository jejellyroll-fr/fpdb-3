#!/usr/bin/env python
from __future__ import annotations

#
#    Copyright 2008-2012, Chaz Littlejohn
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
import datetime
import re
from dataclasses import replace
from decimal import Decimal
from typing import Any, ClassVar

from fpdb_3_legacy import MergeStructures, ipoker_rooms
from fpdb_3_legacy.hand_provenance import (
    SourceKind,
    SourceReason,
    converted_storage_hand_number,
    resolve_provenance,
)
from fpdb_3_legacy.HandHistoryConverter import FpdbHandPartial, FpdbParseError, HandHistoryConverter
from fpdb_3_legacy.loggingFpdb import get_logger
from fpdb_3_legacy.parse_logging import scoped_private_hand_parse

# import L10n
# _ = L10n.get_translation()



# PokerTracker HH Format
log = get_logger("pokertracker_parser")


class PokerTracker(HandHistoryConverter):
    # Class Variables
    Structures = None

    @scoped_private_hand_parse
    def processHand(self, handText):
        """Parse one hand, then derive sb/bb from its blind posts when missing (#1299).

        PokerTracker hands parse small/big blind posts into actions but leave
        hand.sb/hand.bb None, so the game line shows no stakes parenthetical
        even though the amounts are on file. Derivation runs after the hand is
        fully parsed (parsing behavior unchanged) and only fills None
        attributes from posts that are both present.
        """
        # A PokerTracker export names a format and sometimes a network. It
        # cannot establish the native room or skin from the header alone.
        site = self.re_Site.search(handText)
        if site is None:
            raise FpdbParseError("Missing PokerTracker source header")
        network, network_id = self.sites[site.group("SITE")]
        # A file-level skin selection cannot identify every hand in an export.
        self.sitename, self.site_id = network, network_id
        hand = super().processHand(handText)
        if network == "iPoker" and hand.tourNo is not None:
            # The first number is the table ID when the export includes both.
            tournament = re.search(
                r"^Table [^\r\n]+?,\s*\d+,\s*(\d+)\s+\(Tournament:", handText, re.MULTILINE,
            )
            if tournament:
                hand.tourNo = tournament.group(1)
        grammar = (self.re_GameInfo2 if network == "Everest" else
                   self.re_GameInfo3 if network == "Microgaming" else self.re_GameInfo1)
        header = grammar.search(handText)
        if header is None:
            raise FpdbParseError("Missing PokerTracker hand identifier")
        decision = resolve_provenance(text_format="PokerTracker", compatible_room=network)
        hand.source_provenance = replace(
            decision, network=network, producer="PokerTracker", kind=SourceKind.CONVERTED,
            reason=SourceReason.EXPLICIT, source_hand_id=header.group("HID"),
        )
        hand.storage_hand_number = converted_storage_hand_number(hand.source_provenance)
        key = hand.source_provenance.reason.value
        self.provenance_counts[key] = self.provenance_counts.get(key, 0) + 1
        if self.is_ipoker_skin():
            refunds = re.findall(r"^Uncalled bet \([€$£]?([\d.,]+)\) returned to (.+?)\s*$", handText, re.MULTILINE)
            for amount, player in refunds:
                if hand.pot.returned.get(player) != Decimal(amount.replace(",", "")):
                    raise FpdbHandPartial("Contradictory iPoker export refund")
            # totalPot removes unmatched chips from committed money directly.
            for player, amount in hand.pot.returned.items():
                hand.stacks[player] += amount
        self._derive_stakes_from_blind_posts(hand)
        return hand

    # Placeholders only: determineGameType reads each hand's room from its header
    # (the ``sites`` table below) and raises FpdbParseError when it knows none,
    # so no hand is ever filed under these (#617, tests/test_pokertracker_rooms.py).
    # The header names the iPoker network, not a skin: see ipoker_rooms (#702).
    sitename = "iPoker"
    filetype = "text"
    codepage = ("utf8", "cp1252")
    site_id = 14
    obs: str
    whole_file: str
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
    }
    sym = {
        "USD": r"\$",
        "CAD": r"\$",
        "T$": "",
        "EUR": "€",
        "GBP": r"\£",
        "play": "",
    }  # ADD Euro, Sterling, etc HERE
    substitutions = {
        "LEGAL_ISO": "USD|EUR|GBP|CAD|FPP",  # legal ISO currency codes
        "LS": r"\$|€|\£|",  # legal currency symbols - Euro(cp1252, utf-8)
        "PLYR": r"(?P<PNAME>.+?)",
        "NUM": r".,\d",
        "CUR": r"(\$|€||\£|)",
        "BRKTS": r"(\(button\) |\(small blind\) |\(big blind\) |\(button\) \(small blind\) |\(button\) \(big blind\) )?",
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
        "20.00": ("5.00", "10.00"),
        "20": ("5.00", "10.00"),
        "30.00": ("10.00", "15.00"),
        "30": ("10.00", "15.00"),
        "40.00": ("10.00", "20.00"),
        "40": ("10.00", "20.00"),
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
        "800.00": ("200.00", "400.00"),
        "800": ("200.00", "400.00"),
        "1000.00": ("250.00", "500.00"),
        "1000": ("250.00", "500.00"),
        "2000.00": ("500.00", "1000.00"),
        "2000": ("500.00", "1000.00"),
    }

    limits = {
        "NL": "nl",
        "No Limit": "nl",
        "Pot Limit": "pl",
        "PL": "pl",
        "FL": "fl",
        "Limit": "fl",
        "LIMIT": "fl",
        "L": "fl",  # iPoker as PT4 stores it: "Texas Hold'em L $0.10/$0.20"
    }
    games = {  # base, category
        "Hold'em": ("hold", "holdem"),
        "Texas Hold'em": ("hold", "holdem"),
        "Holdem": ("hold", "holdem"),
        "Omaha": ("hold", "omahahi"),
        "Omaha Hi": ("hold", "omahahi"),
        "Omaha Hi/Lo": ("hold", "omahahilo"),
    }
    sites = {
        "EverestPoker Game #": ("Everest", 16),
        "GAME #": ("iPoker", 14),
        "MERGE_GAME #": ("Merge", 12),
        "Merge Game #": ("Merge", 12),
        "** Game ID ": ("Microgaming", 20),
        "** Hand # ": ("Microgaming", 20),
    }
    currencies = {"€": "EUR", "$": "USD", "": "T$", "£": "GBP"}

    re_Site = re.compile(
        r"(?P<SITE>EverestPoker\sGame\s\#|GAME\s\#|MERGE_GAME\s\#|Merge\sGame\s\#|\*{2}\s(Game\sID|Hand\s\#)\s)\d+",
    )
    # Static regexes
    re_GameInfo1 = re.compile(
        """
          (?P<SITE>GAME\\s\\#|MERGE_GAME\\s\\#|Merge\\sGame\\s\\#)(?P<HID>[0-9\\-]+)(\\sVersion:[\\d\\.]+\\s(?P<UNCALLED>Uncalled:[YN]))?(:?\\s+|\\s\\|\\s)
          (?P<GAME>Holdem|Texas\\sHold\'em|Omaha|Omaha\\sHi|Omaha\\sHi/Lo)\\s\\s?
          ((?P<LIMIT>PL|NL|FL|No\\sLimit|Limit|LIMIT|Pot\\sLimit|L)\\s\\s?)?
          (?P<TOUR>Tournament)?
          (\\(?                            # open paren of the stakes
          (?P<CURRENCY>{LS}|)?
          (?P<SB>[{NUM}]+)/({LS})?
          (?P<BB>[{NUM}]+)
          (?P<BLAH>\\s-\\s[{LS}\\d\\.]+\\sCap\\s-\\s)?        # Optional Cap part
          \\s?(?P<ISO>{LEGAL_ISO})?
          \\)?
          )?(\\s|\\s\\|\\s)                        # close paren of the stakes
          (?P<DATETIME>.*$)
        """.format(**substitutions),
        re.MULTILINE | re.VERBOSE,
    )

    re_GameInfo2 = re.compile(
        """
          EverestPoker\\sGame\\s\\#(?P<HID>[0-9]+):\\s+
          (?P<TOUR>Tourney\\sID:\\s(?P<TOURNO>\\d+),\\s)?
          Table\\s(?P<TABLE>.+)?
          \\s-\\s
          ((?P<CURRENCY>{LS}|)?
          (?P<SB>[{NUM}]+)/({LS})?
          (?P<BB>[{NUM}]+))?
          \\s-\\s
          (?P<LIMIT>No\\sLimit|Limit|Pot\\sLimit)\\s
          (?P<GAME>Hold\'em|Omaha|Omaha\\sHi|Omaha\\sHi/Lo)\\s
          (-\\s)?
          (?P<DATETIME>.*$)
        """.format(**substitutions),
        re.MULTILINE | re.VERBOSE,
    )

    re_GameInfo3 = re.compile(
        """
          (?P<HID>[0-9]+)(\\sVersion:\\d)?\\sstarting\\s\\-\\s(?P<DATETIME>.*$)\\s
          \\*\\*(?P<TOUR>.+(?P<SPEED>(Turbo|Hyper))?\\((?P<TOURNO>\\d+)\\):Table)?\\s(?P<TABLE>.+)\\s
          \\[((Multi|Single)\\sTable\\s)?(?P<GAME>Hold\'em|Omaha|Omaha\\sHi|Omaha\\sHi/Lo)\\]\\s
          \\((?P<SB>[{NUM}]+)\\|(?P<BB>[{NUM}]+)\\s(?P<LIMIT>NL|FL|PL)\\s\\-\\s(MTT|SNG|STT|(?P<CURRENCY>{LS}|)\\s?Cash\\sGame)(\\sseats:(?P<MAX>\\d+))?.*\\)\\s
          (?P<PLAY>Real|Play)\\sMoney
        """.format(**substitutions),
        re.MULTILINE | re.VERBOSE,
    )

    re_PlayerInfo1 = re.compile(
        r"""
          ^Seat\s(?P<SEAT>[0-9]+):\s
          (?P<PNAME>.*)\s
          \((?P<CURRENCY>{LS})?(?P<CASH>[{NUM}]+)(\sin\schips)?\)
          (?P<BUTTON>\sDEALER)?""".format(**substitutions),
        re.MULTILINE | re.VERBOSE,
    )

    re_PlayerInfo2 = re.compile(
        r"""
          ^(\-\s)?(?P<PNAME>.*)\s
          sitting\sin\sseat\s(?P<SEAT>[0-9]+)\swith\s
          ({LS})?(?P<CASH>[{NUM}]+)
          (?P<BUTTON>\s?\[Dealer\])?""".format(**substitutions),
        re.MULTILINE | re.VERBOSE,
    )

    re_HandInfo_Tour = re.compile(
        r"""
          ^Table\s(?P<TABLE>[^\r\n]+?),\s(?:\d{{6,}},\s(?=\d{{6,}}\s\(Tournament:))?(?P<TOURNO>\d+)(,\s\d+(?:-[A-Za-z]+\d*)?)?\s
          (?P<TOUR>\(Tournament:\s([^\r\n]+)?\sBuy\-In:\s
          (?:(?P<BUYIN>(?P<BIAMT>[{LS}\d.,]+)\s?\+?\s?((?P<BIBOUNTY>[{LS}\d.,]+)\s?\+\s?)?(?P<BIRAKE>[{LS}\d.,]+))
          |(?P<TICKET_BUYIN>Satellite[^)\r\n]*))\))
          """.format(**substitutions),
        re.MULTILINE | re.VERBOSE,
    )

    re_HandInfo_Cash = re.compile(
        r"""
          ^Table\s(?!Info:|Size\s)(?P<TABLE>[^,]+?)(,\sSeats\s(?P<MAX>\d+)|,\s\d+)?$""".format(),
        re.MULTILINE | re.VERBOSE,
    )

    re_identify = re.compile(
        r"(EverestPoker\sGame\s\#|GAME\s\#|MERGE_GAME\s\#|Merge\sGame\s\#|\*{2}\s(Game\sID|Hand\s\#)\s)\d+",
    )
    # PokerTracker can export consecutive GAME blocks with only one newline.
    # Keep the header in the next block and retain the legacy blank-line split.
    re_SplitHands = re.compile(
        r"\n\n\n+|\n(?=(?:GAME #|MERGE_GAME #|Merge Game #|EverestPoker Game #)\d+)"
    )
    re_TailSplitHands = re.compile("(\n\n\n+)")
    # A Merge table name announces a freeroll with the whole word: matching on
    # "Free" alone also catches names like "Freezeout" or "$5 Free PLO".
    re_FreerollName = re.compile(r"\bFreeroll\b", re.IGNORECASE)
    re_Button = re.compile(r"The button is in seat #(?P<BUTTON>\d+)", re.MULTILINE)
    re_Board1 = re.compile(r"\[(?P<CARDS>.+)\]")
    re_Board2 = re.compile(r":\s(?P<CARDS>.+)\n")
    re_DateTime1 = re.compile(
        r"""(?P<Y>[0-9]{4})\-(?P<M>[0-9]{2})\-(?P<D>[0-9]{2})[\- ]+(?P<H>[0-9]+):(?P<MIN>[0-9]+):(?P<S>[0-9]+)""",
        re.MULTILINE,
    )
    re_DateTime2 = re.compile(
        r"""(?P<M>[0-9]{2})\/(?P<D>[0-9]{2})\/(?P<Y>[0-9]{4})[\- ]+(?P<H>[0-9]+):(?P<MIN>[0-9]+):(?P<S>[0-9]+)""",
        re.MULTILINE,
    )
    re_DateTime3 = re.compile(
        r"""(?P<H>[0-9]+):(?P<MIN>[0-9]+):(?P<S>[0-9]+)[\- ]+(?P<Y>[0-9]{4})\/(?P<M>[0-9]{2})\/(?P<D>[0-9]{2})""",
        re.MULTILINE,
    )
    # revised re including timezone (not currently used):
    # re_DateTime     = re.compile("""(?P<Y>[0-9]{4})\/(?P<M>[0-9]{2})\/(?P<D>[0-9]{2})[\- ]+(?P<H>[0-9]+):(?P<MIN>[0-9]+):(?P<S>[0-9]+) \(?(?P<TZ>[A-Z0-9]+)""", re.MULTILINE)

    # These used to be compiled per player, but regression tests say
    # we don't have to, and it makes life faster.
    re_PostSB = re.compile(
        r"^{PLYR}:? ((posts|posted) the small blind( of)?|(Post )?SB) (\- )?{CUR}(?P<SB>[{NUM}]+)".format(
            **substitutions
        ),
        re.MULTILINE,
    )
    re_PostBB = re.compile(
        r"^{PLYR}:? ((posts|posted) the big blind( of)?|posts the dead blind of|(Post )?BB) (\- )?{CUR}(?P<BB>[{NUM}]+)".format(
            **substitutions
        ),
        re.MULTILINE,
    )
    re_Antes = re.compile(
        r"^{PLYR}:? ((posts|posted) (the )?ante( of)?|(Post )?Ante) (\- )?{CUR}(?P<ANTE>[{NUM}]+)".format(
            **substitutions
        ),
        re.MULTILINE,
    )
    re_PostBoth1 = re.compile(
        r"^{PLYR}:? (posts|Post|(Post )?DB) {CUR}(?P<SBBB>[{NUM}]+)".format(**substitutions),
        re.MULTILINE,
    )
    re_PostBoth2 = re.compile(
        r"^{PLYR}:? posted to play \- {CUR}(?P<SBBB>[{NUM}]+)".format(**substitutions),
        re.MULTILINE,
    )
    re_HeroCards1 = re.compile(
        r"^Dealt to {PLYR}(?: \[(?P<OLDCARDS>.+?)\])?( \[(?P<NEWCARDS>.+?)\])".format(**substitutions),
        re.MULTILINE,
    )
    re_HeroCards2 = re.compile(
        r"rd(s)? to {PLYR}: (?P<OLDCARDS>NONE)?(?P<NEWCARDS>.+)\n".format(**substitutions),
        re.MULTILINE,
    )
    re_Action1 = re.compile(
        r"""^{PLYR}:?(?P<ATYPE>\sbets|\schecks|\sraises|\scalls|\sfolds|\sBet|\sCheck|\sRaise(\sto)?|\sCall|\sFold|\sAllin)(?P<RAISETO>\s\(NF\))?(\sto)?(?P<ALLIN_BEFORE>[ \t]+Allin)?(\s{CUR}(?P<BET>[{NUM}]+))?(?P<ALLIN_AFTER>[ \t]+Allin)?\s*(and\sis\sall.in)?(and\shas\sreached\sthe\s\[{CUR}\d\.,]+\scap)?(\son|\scards?)?(\s\[(?P<CARDS>.+?)\])?\s*$""".format(
            **substitutions
        ),
        re.MULTILINE | re.VERBOSE,
    )
    # PT4's iPoker export separates the actor from the action with a colon.
    # Requiring it prevents action words in names or dealt-card lines matching.
    re_iPokerAction1 = re.compile(
        re_Action1.pattern.replace(r"^(?P<PNAME>.+?):?", r"^(?P<PNAME>[^\r\n]+?):", 1),
        re.MULTILINE | re.VERBOSE,
    )
    re_Action2 = re.compile(
        r"""
                        ^{PLYR}(?P<ATYPE>\sbet|\schecked|\sraised(\sto)?|\scalled|\sfolded|\swent\sall\-in)
                        (\s(\-\s)?{CUR}(?P<BET>[{NUM}]+))?\s*$""".format(**substitutions),
        re.MULTILINE | re.VERBOSE,
    )
    re_ShownCards1 = re.compile(
        r"^{PLYR}:? (?P<SHOWED>shows|Shows|mucked|mucks|Mucks) \[(?P<CARDS>.*?)\](?:[ \t]+(?P<STRING>.+))?$".format(
            **substitutions,
        ),
        re.MULTILINE,
    )
    re_ShownCards2 = re.compile(
        "^{PLYR} (?P<SHOWED>shows|mucks): (?P<CARDS>.+)\n".format(**substitutions),
        re.MULTILINE,
    )
    re_CollectPot1 = re.compile(
        r"^{PLYR}:? (collects|wins) {CUR}(?P<POT>[{NUM}]+)".format(**substitutions),
        re.MULTILINE,
    )
    re_CollectPot2 = re.compile(
        r"^{PLYR} wins {CUR}(?P<POT>[{NUM}]+)".format(**substitutions),
        re.MULTILINE,
    )
    re_Cancelled = re.compile(r"Hand\scancelled", re.MULTILINE)
    re_Tournament = re.compile(r"\(Tournament:")
    re_Hole = re.compile(r"\*\*\sDealing\scard")
    re_Currency = re.compile(
        r"\s\-\s(?P<CURRENCY>{CUR})[{NUM}]+\s(Max|Min)".format(**substitutions),
    )
    re_Max = re.compile(r"(\s(?P<MAX>(HU|\d+\sSeat))\s)")
    re_FastFold = re.compile(r"^{PLYR}\sQuick\sFolded".format(**substitutions), re.MULTILINE)

    def readFile(self) -> bool | None:
        """Read the file, collapsing accidental double-spacing.

        Some exports double every newline (content lines separated by "\\n\\n",
        section breaks by "\\n\\n\\n\\n"). That both shatters a single hand across
        the "\\n\\n\\n+" splitter and breaks the multi-line header regexes, whose
        inter-line "\\s" cannot span a blank line. When clearly double-spaced,
        halve each newline run so the hand reads as normal single-spaced text.
        """
        result = super().readFile()
        if self.obs:
            # Measure and rewrite on normalised text. The run-halving below counts
            # consecutive newlines, and under CRLF every run is broken by the
            # carriage return, so the heuristic never fires and the file stays
            # split at every doubled blank line.
            self.obs = self.obs.replace("\r\n", "\n")
            self.whole_file = self.whole_file.replace("\r\n", "\n")
            runs = [len(m.group()) for m in re.finditer(r"\n+", self.obs)]
            even = sum(1 for n in runs if n % 2 == 0)
            odd = sum(1 for n in runs if n % 2 == 1)
            if runs and even > odd and any(n >= 4 for n in runs):
                self.obs = re.sub(r"\n+", lambda m: "\n" * (len(m.group()) // 2 or 1), self.obs)
                self.whole_file = re.sub(
                    r"\n+", lambda m: "\n" * (len(m.group()) // 2 or 1), self.whole_file
                )
        return result

    def compilePlayerRegexs(self, hand) -> None:
        pass

    def is_ipoker_skin(self):
        """Check if the current hand is on the iPoker network, whichever room it is filed under."""
        return self.sitename == ipoker_rooms.GENERIC_ROOM or ipoker_rooms.is_room(self.config, self.sitename)

    def readSupportedGames(self):
        return [
            ["ring", "hold", "nl"],
            ["ring", "hold", "pl"],
            ["ring", "hold", "fl"],
            ["tour", "hold", "nl"],
            ["tour", "hold", "pl"],
            ["tour", "hold", "fl"],
        ]

    def determineGameType(self, handText):
        m = self.re_Site.search(handText)
        if not m:
            tmp = handText[0:200]
            log.error(f"determine Game Type failed: '{tmp}'")
            raise FpdbParseError

        room, self.site_id = self.sites[m.group("SITE")]  # site_id needs to match id entry in Sites database
        # The header stops at the network: an iPoker hand keeps the room IdentifySite gave it (#702).
        if room != ipoker_rooms.GENERIC_ROOM or not self.is_ipoker_skin():
            self.sitename = room

        info: dict[str, Any] = {}
        if self.is_ipoker_skin() or self.sitename == "Merge":
            m = self.re_GameInfo1.search(handText)
        elif self.sitename == "Everest":
            m = self.re_GameInfo2.search(handText)
        elif self.sitename == "Microgaming":
            m = self.re_GameInfo3.search(handText)
        if not m:
            tmp = handText[0:200]
            log.error(f"determine Game Type failed: '{tmp}'")
            raise FpdbParseError

        mg = m.groupdict()
        # print 'DEBUG determineGameType', '%r' % mg
        if "LIMIT" in mg and mg["LIMIT"] is not None:
            info["limitType"] = self.limits[mg["LIMIT"]]
        if "GAME" in mg:
            (info["base"], info["category"]) = self.games[mg["GAME"]]
            if mg["LIMIT"] is None:
                if info["category"] == "omahahi":
                    info["limitType"] = "pl"
                elif info["category"] == "holdem":
                    info["limitType"] = "nl"
        if "SB" in mg:
            info["sb"] = self.clearMoneyString(mg["SB"])
        if "BB" in mg:
            info["bb"] = self.clearMoneyString(mg["BB"])
        if "CURRENCY" in mg and mg["CURRENCY"] is not None:
            if self.sitename == "Microgaming" and not mg["CURRENCY"]:
                m1 = self.re_Currency.search(mg["TABLE"])
                if m1:
                    mg["CURRENCY"] = m1.group("CURRENCY")
            if self.is_ipoker_skin() and not mg["CURRENCY"]:
                m1 = self.re_PlayerInfo1.search(handText)
                if m1:
                    mg["CURRENCY"] = m1.group("CURRENCY")
            info["currency"] = self.currencies[mg["CURRENCY"]]
        if "MIXED" in mg and mg["MIXED"] is not None:
            info["mix"] = self.mixes[mg["MIXED"]]

        if "TOUR" in mg and mg["TOUR"] is not None:
            info["type"] = "tour"
            info["currency"] = "T$"
        else:
            info["type"] = "ring"

        if info["limitType"] == "fl" and info["bb"] is not None:
            if info["type"] == "ring":
                try:
                    bb = self.clearMoneyString(mg["BB"])
                    info["sb"] = self.Lim_Blinds[bb][0]
                    info["bb"] = self.Lim_Blinds[bb][1]
                except KeyError:
                    tmp = handText[0:200]
                    log.exception(f"Lim_Blinds has no lookup for '{mg['BB']}' - '{tmp}'")
                    raise FpdbParseError
            else:
                sb = self.clearMoneyString(mg["SB"])
                info["sb"] = str(((Decimal(sb)) // (2)).quantize(Decimal("0.01")))
                info["bb"] = str(Decimal(sb).quantize(Decimal("0.01")))

        return info

    def readHandInfo(self, hand) -> None:
        info: dict[str, Any] = {}
        m = None
        if self.is_ipoker_skin() or self.sitename == "Merge":
            m3 = self.re_Tournament.search(hand.handText, re.DOTALL)
            if m3:
                m = self.re_HandInfo_Tour.search(hand.handText, re.DOTALL)
            else:
                m = self.re_HandInfo_Cash.search(hand.handText, re.DOTALL)
            m2 = self.re_GameInfo1.search(hand.handText)
        elif self.sitename == "Everest":
            m2 = self.re_GameInfo2.search(hand.handText)
        elif self.sitename == "Microgaming":
            m2 = self.re_GameInfo3.search(hand.handText)
        if (m is None and self.sitename not in ("Everest", "Microgaming")) or m2 is None:
            tmp = hand.handText[0:200]
            log.error(f"read Hand Info failed: '{tmp}'")
            raise FpdbParseError

        if self.sitename not in ("Everest", "Microgaming") and m is not None:
            info.update(m.groupdict())
        info.update(m2.groupdict())

        # print 'readHandInfo', info
        for key in sorted(info.keys(), key=lambda x: 0 if x == "DATETIME" else 1):
            if key == "DATETIME":
                # 2008/11/12 10:00:48 CET [2008/11/12 4:00:48 ET] # (both dates are parsed so ET date overrides the other)
                # 2008/08/17 - 01:14:43 (ET)
                # 2008/09/07 06:23:14 ET
                if self.is_ipoker_skin() or self.sitename == "Microgaming":
                    m1 = self.re_DateTime1.finditer(info[key])
                elif self.sitename == "Merge":
                    m1 = self.re_DateTime2.finditer(info[key])
                elif self.sitename == "Everest":
                    m1 = self.re_DateTime3.finditer(info[key])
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
                # iPoker headers say "/GMT"; the others carry no zone and are taken as ET.
                hand.startTime = HandHistoryConverter.changeTimezone(
                    hand.startTime,
                    "UTC" if info[key].rstrip().endswith("/GMT") else "ET",
                    "UTC",
                )
            if key == "HID":
                if self.sitename == "Merge":
                    hand.handid = info[key][:8] + info[key][9:]
                else:
                    hand.handid = info[key]
            if key == "TOURNO":
                hand.tourNo = info[key]
            if key == "BUYIN" and info[key] is not None and hand.tourNo is not None:
                tourneyname = ""
                if self.sitename == "Merge":
                    if self.Structures is None:
                        self.Structures = MergeStructures.MergeStructures()
                    if m is None:
                        raise FpdbParseError("Could not identify tournament table")
                    tourneyname = re.split(",", m.group("TABLE"))[0].strip()
                    structure = self.Structures.lookupSnG(
                        tourneyname,
                        hand.startTime,
                    )
                    if structure is not None:
                        hand.buyin = int(100 * structure["buyIn"])
                        hand.fee = int(100 * structure["fee"])
                        hand.buyinCurrency = structure["currency"]
                        hand.maxseats = structure["seats"]
                        hand.gametype["maxSeats"] = hand.maxseats
                        hand.isSng = True
                    else:
                        # print 'DEBUG', 'no match for tourney %s tourNo %s' % (tourneyname, hand.tourNo)
                        hand.buyin = 0
                        hand.fee = 0
                        hand.buyinCurrency = "NA"
                        hand.maxseats = None
                        hand.gametype["maxSeats"] = None
                if self.sitename != "Merge" or hand.buyin == 0:
                    if info[key] == "Freeroll" or self.re_FreerollName.search(tourneyname):
                        hand.buyin = 0
                        hand.fee = 0
                        hand.buyinCurrency = "FREE"
                    else:
                        if info[key].find("$") != -1:
                            hand.buyinCurrency = "USD"
                        elif info[key].find("£") != -1:
                            hand.buyinCurrency = "GBP"
                        elif info[key].find("€") != -1:
                            hand.buyinCurrency = "EUR"
                        elif re.match("^[0-9+]*$", info[key]):
                            hand.buyinCurrency = "play"
                        else:
                            log.error(
                                f"Failed to detect currency. Hand ID: {hand.handid}: '{info[key]}'",
                            )
                            raise FpdbParseError

                        info["BIAMT"] = self.clearMoneyString(info["BIAMT"].strip("$€£"))
                        info["BIRAKE"] = self.clearMoneyString(info["BIRAKE"].strip("$€£"))

                        # Progressive-knockout buy-ins have a middle bounty part
                        # (e.g. "€22,25 + €22,25 + €5,50"): buy-in + bounty + fee.
                        if info.get("BIBOUNTY") is not None:
                            info["BIBOUNTY"] = self.clearMoneyString(info["BIBOUNTY"].strip("$€£"))
                            hand.koBounty = int(100 * Decimal(info["BIBOUNTY"]))
                            hand.isKO = True

                        hand.buyin = int(100 * Decimal(info["BIAMT"])) + hand.koBounty
                        hand.fee = int(100 * Decimal(info["BIRAKE"]))
            if key == "TABLE":
                if hand.gametype["type"] == "tour":
                    hand.tablename = "0"
                elif hand.gametype["type"] == "tour" and self.sitename == "Microgaming":
                    hand.tablename = info[key]
                else:
                    hand.tablename = re.split(",", info[key])[0]
                    hand.tablename = hand.tablename.strip()
                if "Blaze" in hand.tablename:
                    hand.gametype["fast"] = True
                if self.sitename == "Microgaming":
                    m3 = self.re_Max.search(hand.tablename)
                    if m3 and m3.group("MAX"):
                        if m3.group("MAX") == "HU":
                            hand.maxseats = 2
                            hand.gametype["maxSeats"] = hand.maxseats
                        elif len(m3.group("MAX").split(" ")) == 2:
                            hand.maxseats = int(m3.group("MAX").split(" ")[0])
                            hand.gametype["maxSeats"] = hand.maxseats
            if key == "BUTTON":
                hand.buttonpos = info[key]
            if key == "MAX" and info[key] is not None:
                seats = int(info[key])
                if seats <= 10:
                    hand.maxseats = int(info[key])
                    hand.gametype["maxSeats"] = hand.maxseats

            if key == "PLAY" and info["PLAY"] is not None and info["PLAY"] == "Play":
                #                hand.currency = 'play' # overrides previously set value
                hand.gametype["currency"] = "play"

        if info.get("TICKET_BUYIN"):
            # A satellite ticket has no stated cash entry value.
            hand.isSatellite = True
            hand.buyin = None
            hand.fee = None
            hand.buyinCurrency = "NA"

        if self.re_FastFold.search(hand.handText):
            hand.fastFold = True

        if self.re_Cancelled.search(hand.handText):
            msg = f"Hand '{hand.handid}' was cancelled."
            raise FpdbHandPartial(msg)

    def readSummaryInfo(self, summaryInfoList) -> bool:
        log.info("enter method readSummaryInfo.")
        log.debug("Method readSummaryInfo non implemented.")
        return True

    def readButton(self, hand) -> None:
        m = self.re_Button.search(hand.handText)
        if m:
            hand.buttonpos = int(m.group("BUTTON"))
        else:
            log.info("readButton: not found")

    def readPlayerStacks(self, hand) -> None:
        if self.sitename != "Microgaming":
            m = self.re_PlayerInfo1.finditer(hand.handText)
        else:
            m = self.re_PlayerInfo2.finditer(hand.handText)
        for a in m:
            # print a.group('SEAT'), a.group('PNAME'), a.group('CASH')
            hand.addPlayer(int(a.group("SEAT")), a.group("PNAME"), a.group("CASH"))
            if a.group("BUTTON") is not None:
                hand.buttonpos = int(a.group("SEAT"))
        if len(hand.players) == 1:
            msg = f"Hand '{hand.handid}' was cancelled."
            raise FpdbHandPartial(msg)

    def markStreets(self, hand) -> None:
        # PREFLOP = ** Dealing down cards **
        # This re fails if,  say, river is missing; then we don't get the ** that starts the river.
        if self.sitename == "Microgaming":
            m = re.search(
                r"\*\* Dealing ca(?P<PREFLOP>.+(?=\*\* Dealing the flop)|.+)"
                r"(\*\* Dealing the flop(?P<FLOP>:\s.+(?=\*\* Dealing the turn)|.+))?"
                r"(\*\* Dealing the turn(?P<TURN>:\s.+(?=\*\* Dealing the river)|.+))?"
                r"(\*\* Dealing the river(?P<RIVER>:\s.+))?",
                hand.handText,
                re.DOTALL,
            )
        else:
            m = re.search(
                r"\*\*\* HOLE CARDS \*\*\*(?P<PREFLOP>.+(?=\*\*\* FLOP \*\*\*)|.+)"
                r"(\*\*\* FLOP \*\*\*(?P<FLOP> \[\S\S\S? \S\S\S? \S\S\S?\].+(?=\*\*\* TURN \*\*\*)|.+))?"
                r"(\*\*\* TURN \*\*\* (?P<TURN>\[[^\]\r\n]+\].+(?=\*\*\* RIVER \*\*\*)|.+))?"
                r"(\*\*\* RIVER \*\*\* (?P<RIVER>\[[^\]\r\n]+\].+))?",
                hand.handText,
                re.DOTALL,
            )
        hand.addStreets(m)

    def readCommunityCards(
        self,
        hand,
        street,
    ) -> None:  # street has been matched by markStreets, so exists in this hand
        if street in (
            "FLOP",
            "TURN",
            "RIVER",
        ):  # a list of streets which get dealt community cards (i.e. all but PREFLOP)
            # print "DEBUG readCommunityCards:", street, hand.streets.group(street)
            if self.sitename == "Microgaming":
                m = self.re_Board2.search(hand.streets[street])
                if m is None:
                    raise FpdbParseError("Could not identify community cards")
                cards = [c.replace("10", "T").strip() for c in m.group("CARDS").replace(" of ", "").split(", ")]
            else:
                m = self.re_Board1.search(hand.streets[street])
                if m is None:
                    raise FpdbParseError("Could not identify community cards")
                if self.is_ipoker_skin():
                    cards = [c[1:].replace("10", "T") + c[0].lower() for c in m.group("CARDS").split(" ")]
                else:
                    cards = [c.replace("10", "T").strip() for c in m.group("CARDS").split(" ")]
            # Some archives print the entire board on each street. Store only
            # the newly dealt card after checking the shared prefix.
            expected = {"TURN": 4, "RIVER": 5}.get(street)
            if expected and len(cards) == expected:
                previous = list(hand.board.get("FLOP") or [])
                if street == "RIVER":
                    previous += list(hand.board.get("TURN") or [])
                normalized = [hand.card(card) for card in cards]
                if normalized[:-1] != previous:
                    raise FpdbParseError("Board prefix differs from previous street")
                cards = cards[-1:]
            hand.setCommunityCards(street, cards)

    def readAntes(self, hand) -> None:
        log.debug("reading antes")
        m = self.re_Antes.finditer(hand.handText)
        for player in m:
            # ~ logging.debug("hand.addAnte(%s,%s)" %(player.group('PNAME'), player.group('ANTE')))
            self.adjustMergeTourneyStack(
                hand,
                player.group("PNAME"),
                player.group("ANTE"),
            )
            hand.addAnte(player.group("PNAME"), player.group("ANTE"))

    def readBlinds(self, hand) -> None:
        liveBlind, bb, sb = True, None, None
        for a in self.re_PostSB.finditer(hand.handText):
            sb = self.clearMoneyString(a.group("SB"))
            if liveBlind:
                self.adjustMergeTourneyStack(hand, a.group("PNAME"), a.group("SB"))
                hand.addBlind(a.group("PNAME"), "small blind", sb)
                if not hand.gametype["sb"]:
                    hand.gametype["sb"] = sb
                liveBlind = False
            elif hand.gametype["type"] == "tour":
                self.adjustMergeTourneyStack(hand, a.group("PNAME"), a.group("SB"))
                if not hand.gametype["bb"]:
                    hand.gametype["bb"] = sb
                    hand.addBlind(a.group("PNAME"), "big blind", sb)
            else:
                # Post dead blinds as ante
                self.adjustMergeTourneyStack(hand, a.group("PNAME"), a.group("SB"))
                hand.addBlind(a.group("PNAME"), "secondsb", sb)
        for a in self.re_PostBB.finditer(hand.handText):
            bb = self.clearMoneyString(a.group("BB"))
            self.adjustMergeTourneyStack(hand, a.group("PNAME"), a.group("BB"))
            if not hand.gametype["bb"]:
                hand.gametype["bb"] = bb
                hand.addBlind(a.group("PNAME"), "big blind", bb)
            else:
                # A returning player posts "both" = big blind + dead small blind.
                # Use the actual small blind; the old (bb/2).to_integral_value()
                # rounded the SB to 0 at micro stakes, mistagging a plain second
                # big blind (a dead BB) as "both" and inflating the pot.
                sb_amt = Decimal(hand.gametype["sb"]) if hand.gametype.get("sb") else Decimal(hand.gametype["bb"]) / 2
                both = Decimal(hand.gametype["bb"]) + sb_amt
                if both == Decimal(a.group("BB")):
                    hand.addBlind(a.group("PNAME"), "both", bb)
                else:
                    hand.addBlind(a.group("PNAME"), "big blind", bb)

        if self.sitename == "Microgaming":
            for a in self.re_PostBoth2.finditer(hand.handText):
                if self.clearMoneyString(a.group("SBBB")) == hand.gametype["sb"]:
                    hand.addBlind(
                        a.group("PNAME"),
                        "secondsb",
                        self.clearMoneyString(a.group("SBBB")),
                    )
                else:
                    bet = self.clearMoneyString(a.group("SBBB"))
                    amount = str(Decimal(bet) + (Decimal(bet)) // (2))
                    hand.addBlind(a.group("PNAME"), "both", amount)
            for a in self.re_Action2.finditer(self.re_Hole.split(hand.handText)[0]):
                if a.group("ATYPE") == " went all-in":
                    player = a.group("PNAME")
                    if bb is None:
                        hand.addBlind(
                            player,
                            "big blind",
                            self.clearMoneyString(a.group("BET")),
                        )
                        self.allInBlind(hand, "PREFLOP", a, "big blind")
                    elif sb is None:
                        hand.addBlind(
                            player,
                            "small blind",
                            self.clearMoneyString(a.group("BET")),
                        )
                        self.allInBlind(hand, "PREFLOP", a, "small blind")
        else:
            for a in self.re_PostBoth1.finditer(hand.handText):
                self.adjustMergeTourneyStack(hand, a.group("PNAME"), a.group("SBBB"))
                if Decimal(str(hand.sb)) == Decimal(
                    self.clearMoneyString(a.group("SBBB")),
                ):
                    hand.addBlind(
                        a.group("PNAME"),
                        "small blind",
                        self.clearMoneyString(a.group("SBBB")),
                    )
                else:
                    hand.addBlind(
                        a.group("PNAME"),
                        "both",
                        self.clearMoneyString(a.group("SBBB")),
                    )

        # Merge and iPoker tournament hands state no blind level, so the level
        # can only be inferred from what was posted. A player left short by the
        # ante posts less than the blind ("Post SB $5.00" against a $400 big
        # blind), which would otherwise be recorded as the level itself.
        #
        # Rebuilding the level assumes it is 2:1. A single hand cannot tell a
        # short post apart from a genuinely uneven level, so a structure such as
        # 10/25 would be squared up to 12/25. No such structure is known on
        # either site, whereas short posts occur in the corpus.
        if (
            hand.gametype["type"] == "tour"
            and (self.sitename == "Merge" or self.is_ipoker_skin())
            and (hand.gametype["sb"] is not None or hand.gametype["bb"] is not None)
        ):
            # A tournament hand whose text states no blind level keeps unknown
            # stakes (None) instead of an invented placeholder level (#1311);
            # the one-None derivations below are kept (tournament level rebuild).
            if hand.gametype["sb"] is None:
                hand.gametype["sb"] = str((int(Decimal(hand.gametype["bb"]))) // (2))
            elif hand.gametype["bb"] is None:
                hand.gametype["bb"] = str(int(Decimal(hand.gametype["sb"])) * 2)
            if (int(Decimal(hand.gametype["bb"]))) // (2) != int(
                Decimal(hand.gametype["sb"]),
            ):
                if (int(Decimal(hand.gametype["bb"]))) // (2) < int(
                    Decimal(hand.gametype["sb"]),
                ):
                    hand.gametype["bb"] = str(int(Decimal(hand.gametype["sb"])) * 2)
                else:
                    hand.gametype["sb"] = str(
                        (int(Decimal(hand.gametype["bb"]))) // (2),
                    )

    def readHoleCards(self, hand) -> None:
        #    streets PREFLOP, PREDRAW, and THIRD are special cases beacause
        #    we need to grab hero's cards
        re_HeroCards = self.re_HeroCards1 if self.sitename != "Microgaming" else self.re_HeroCards2
        for street in ("PREFLOP", "DEAL"):
            if street in list(hand.streets.keys()):
                m = re_HeroCards.finditer(hand.streets[street])
                for found in m:
                    #                    if m == None:
                    #                        hand.involved = False
                    #                    else:
                    hand.hero = found.group("PNAME")
                    if self.is_ipoker_skin():
                        newcards = [c[1:].replace("10", "T") + c[0].lower() for c in found.group("NEWCARDS").split(" ")]
                    elif self.sitename == "Microgaming":
                        newcards = [
                            c.replace("10", "T").strip()
                            for c in found.group("NEWCARDS").replace(" of ", "").split(", ")
                        ]
                    else:
                        newcards = [c.replace("10", "T").strip() for c in found.group("NEWCARDS").split(" ")]
                    hand.addHoleCards(
                        street,
                        hand.hero,
                        closed=newcards,
                        shown=False,
                        mucked=False,
                        dealt=True,
                    )

        for street, text in list(hand.streets.items()):
            if not text or street in ("PREFLOP", "DEAL"):
                continue  # already done these
            m = re_HeroCards.finditer(hand.streets[street])
            for found in m:
                player = found.group("PNAME")
                if found.group("NEWCARDS") is None:
                    newcards = []
                elif self.is_ipoker_skin():
                    newcards = [c[1:].replace("10", "T") + c[0].lower() for c in found.group("NEWCARDS").split(" ")]
                elif self.sitename == "Microgaming":
                    newcards = [
                        c.replace("10", "T").strip() for c in found.group("NEWCARDS").replace(" of ", "").split(", ")
                    ]
                else:
                    newcards = [c.replace("10", "T").strip() for c in found.group("NEWCARDS").split(" ")]
                if found.group("OLDCARDS") is None:
                    oldcards = []
                elif self.is_ipoker_skin():
                    oldcards = [c[1:].replace("10", "T") + c[0].lower() for c in found.group("OLDCARDS").split(" ")]
                else:
                    oldcards = [c.replace("10", "T").strip() for c in found.group("OLDCARDS").split(" ")]

                hand.addHoleCards(
                    street,
                    player,
                    open=newcards,
                    closed=oldcards,
                    shown=False,
                    mucked=False,
                    dealt=False,
                )

    def readAction(self, hand, street) -> None:
        if self.is_ipoker_skin():
            m = self.re_iPokerAction1.finditer(hand.streets[street])
        elif self.sitename != "Microgaming":
            m = self.re_Action1.finditer(hand.streets[street])
        else:
            m = self.re_Action2.finditer(hand.streets[street])
        curr_pot = Decimal(0)
        for action in m:
            action.groupdict()
            # print "DEBUG: acts: %s" %acts
            if action.group("ATYPE") in (" folds", " Fold", " folded"):
                hand.addFold(street, action.group("PNAME"))
            elif action.group("ATYPE") in (" checks", " Check", " checked"):
                hand.addCheck(street, action.group("PNAME"))
            elif action.group("ATYPE") in (" calls", " Call", " called"):
                hand.addCall(street, action.group("PNAME"), action.group("BET"))
            elif action.group("ATYPE") in (
                " raises",
                " Raise",
                " raised",
                " raised to",
                " Raise to",
            ):
                amount = Decimal(self.clearMoneyString(action.group("BET")))
                if self.is_ipoker_skin() and action.group("RAISETO"):
                    player = action.group("PNAME")
                    hand.checkPlayerExists(player, "readAction")
                    if (action.group("ALLIN_BEFORE") or action.group("ALLIN_AFTER")) and (
                        amount - sum(hand.bets[street][player]) != hand.stacks[player]
                    ):
                        raise FpdbHandPartial("Contradictory iPoker export all-in")
                    hand.addRaiseTo(street, player, action.group("BET"))
                elif self.sitename == "Merge":
                    hand.addRaiseTo(street, action.group("PNAME"), action.group("BET"))
                elif self.sitename == "Microgaming" or action.group("ATYPE") == " Raise to":
                    hand.addCallandRaise(
                        street,
                        action.group("PNAME"),
                        action.group("BET"),
                    )
                elif curr_pot > amount:
                    hand.addCall(street, action.group("PNAME"), action.group("BET"))
                # elif not action.group('RAISETO') and action.group('ATYPE')==' Raise':
                #    hand.addRaiseBy( street, action.group('PNAME'), action.group('BET') )
                else:
                    hand.addRaiseTo(
                        street,
                        action.group("PNAME"),
                        action.group("BET"),
                    )
                curr_pot = amount
            elif action.group("ATYPE") in (" bets", " Bet", " bet"):
                if self.sitename == "Microgaming" and street in (
                    "PREFLOP",
                    "THIRD",
                    "DEAL",
                ):
                    hand.addCallandRaise(
                        street,
                        action.group("PNAME"),
                        action.group("BET"),
                    )
                else:
                    hand.addBet(street, action.group("PNAME"), action.group("BET"))
                curr_pot = Decimal(self.clearMoneyString(action.group("BET")))
            elif action.group("ATYPE") in (" Allin", " went all-in"):
                amount = Decimal(self.clearMoneyString(action.group("BET")))
                hand.addAllIn(street, action.group("PNAME"), action.group("BET"))
                curr_pot = amount
            else:
                log.debug(
                    f"Unimplemented readAction: '{action.group('PNAME')}' '{action.group('ATYPE')}'",
                )

    def allInBlind(self, hand, street, action, actiontype) -> None:
        pass

    def adjustMergeTourneyStack(self, hand, player, amount) -> None:
        if self.sitename == "Merge":
            amount = Decimal(self.clearMoneyString(amount))
            if hand.gametype["type"] == "tour":
                for p in hand.players:
                    if p[1] == player:
                        stack = Decimal(p[2])
                        stack += amount
                        p[2] = str(stack)
                        hand.updateSourceStartingStack(player, stack)
                hand.stacks[player] += amount

    def readCollectPot(self, hand) -> None:
        if self.sitename == "Microgaming":
            for m in self.re_CollectPot2.finditer(hand.handText):
                hand.addCollectPot(
                    player=m.group("PNAME"),
                    pot=re.sub(",", "", m.group("POT")),
                )
        else:
            for m in self.re_CollectPot1.finditer(hand.handText):
                hand.addCollectPot(
                    player=m.group("PNAME"),
                    pot=re.sub(",", "", m.group("POT")),
                )

    def readShowdownActions(self, hand) -> None:
        pass

    def readShownCards(self, hand) -> None:
        found = []
        re_ShownCards = self.re_ShownCards2 if self.sitename == "Microgaming" else self.re_ShownCards1
        for m in re_ShownCards.finditer(hand.handText):
            if m.group("CARDS") is not None and m.group("PNAME") not in found:
                if self.is_ipoker_skin():
                    cards = [c[1:].replace("10", "T") + c[0].lower() for c in m.group("CARDS").split(" ")]
                elif self.sitename == "Microgaming":
                    cards = [c.replace("10", "T").strip() for c in m.group("CARDS").replace(" of ", "").split(", ")]
                else:
                    cards = [c.replace("10", "T").strip() for c in m.group("CARDS").split(" ")]

                (shown, mucked) = (False, False)
                if m.group("SHOWED") in ("shows", "Shows"):
                    shown = True
                elif m.group("SHOWED") in ("mucked", "mucks", "Mucks"):
                    mucked = True
                found.append(m.group("PNAME"))

                combo = m.groupdict().get("STRING")

                # print "DEBUG: hand.addShownCards(%s, %s, %s, %s)" %(cards, m.group('PNAME'), shown, mucked)
                hand.addShownCards(
                    cards=cards,
                    player=m.group("PNAME"),
                    shown=shown,
                    mucked=mucked,
                    string=combo.strip() if combo else None,
                )

    def readBringIn(self, hand) -> None:
        """Read bring-in for stud games."""
        log.debug("reading bring-in")
        m = self.re_BringIn.search(hand.handText) if hasattr(self, "re_BringIn") else None
        if m:
            self.adjustMergeTourneyStack(hand, m.group("PNAME"), m.group("BRINGIN"))
            hand.addBringIn(m.group("PNAME"), m.group("BRINGIN"))

    def readSTP(self, hand) -> None:
        """Read STP (Sit and Play) information."""
        log.debug("reading STP")
        # Placeholder implementation - PokerTracker format doesn't typically have STP info

    def readTourneyResults(self, hand) -> None:
        """Read tournament results from hand text."""
        log.debug("reading tournament results")
        # PokerTracker format typically doesn't include tournament results in hand history
        # Tournament results would be in separate summary files

    def readOther(self, hand) -> None:
        """Read other information from hand that doesn't fit standard categories."""
        log.debug("reading other information")
