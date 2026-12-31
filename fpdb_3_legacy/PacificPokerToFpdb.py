#!/usr/bin/env python
from __future__ import annotations

#
#    Copyright 2008-2010, Carl Gherardi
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
from decimal import Decimal
from typing import Any

from fpdb_3_legacy.HandHistoryConverter import FpdbHandPartial, FpdbParseError, HandHistoryConverter
from fpdb_3_legacy.loggingFpdb import get_logger

# PacificPoker(888) HH Format
log = get_logger("pacific_poker_parser")


class PacificPoker(HandHistoryConverter):
    # Class Variables

    sitename = "PacificPoker"
    filetype = "text"
    codepage = ("utf8", "cp1252")
    siteId = 10  # Needs to match id entry in Sites database

    mixes = {"HORSE": "horse", "8-Game": "8game", "HOSE": "hose"}  # Legal mixed games
    sym = {
        "USD": r"\$",
        "CAD": r"\$",
        "T$": "",
        "EUR": "€",
        "GBP": "\xa3",
        "play": "",
    }  # ADD Euro, Sterling, etc HERE
    substitutions = {
        "LEGAL_ISO": "USD|EUR|GBP|CAD|FPP",  # legal ISO currency codes
        "PLYR": r"(?P<PNAME>.+?)",
        "LS": r"\$|€|",  # legal currency symbols - Euro(cp1252, utf-8)
        "NUM": r"\s.,\d\xa0",
        "CUR": r"(\$|€|)",
    }

    # translations from captured groups to fpdb info strings
    # not needed for PacificPoker
    # Lim_Blinds = {      '0.01': ('0.01', '0.02'),
    #                    '0.02': ('0.02', '0.04'),
    #                    '0.03': ('0.03', '0.06'),
    #                    '0.05': ('0.05', '0.10'),
    #                    '0.12': ('0.12', '0.25'),
    #                    '0.25': ('0.25', '0.50'),
    #                    '0.50': ('0.50', '1.00'),
    #                    '1.00': ('1.00', '2.00'),         '1': ('1.00', '2.00'),
    #                    '2.00': ('2.00', '4.00'),         '2': ('2.00', '4.00'),
    #                    '3.00': ('3.00', '6.00'),         '3': ('3.00', '6.00'),
    #                    '5.00': ('5.00', '10.00'),        '5': ('5.00', '10.00'),
    #                   '10.00': ('10.00', '20.00'),      '10': ('10.00', '20.00'),
    #                   '15.00': ('15.00', '30.00'),      '15': ('15.00', '30.00'),
    #                   '30.00': ('30.00', '60.00'),      '30': ('30.00', '60.00'),
    #                   '50.00': ('50.00', '100.00'),     '50': ('50.00', '100.00'),
    #                   '75.00': ('75.00', '150.00'),     '75': ('75.00', '150.00'),
    #                  '100.00': ('100.00', '200.00'),   '100': ('100.00', '200.00'),
    #                  '200.00': ('200.00', '400.00'),   '200': ('200.00', '400.00'),
    #                  '250.00': ('250.00', '500.00'),   '250': ('250.00', '500.00')
    #              }

    limits = {
        "No Limit": "nl",
        "Pot Limit": "pl",
        "Limit": "fl",
        "LIMIT": "fl",
        "Fix Limit": "fl",
    }

    games = {  # base, category
        "Hold'em": ("hold", "holdem"),
        "Holdem": ("hold", "holdem"),
        "Omaha": ("hold", "omahahi"),
        "Omaha Hi/Lo": ("hold", "omahahilo"),
        "OmahaHL": ("hold", "omahahilo"),
        "Omaha PL": ("hold", "omahahi"),
        "Omaha Hi/Lo PL": ("hold", "omahahilo"),
    }

    # 888 heads a 5-card Omaha hand exactly like a 4-card one ("Pot Limit Omaha"),
    # so only the number of cards in the hand itself tells them apart.
    five_card_categories = {"omahahi": "5_omahahi", "omahahilo": "5_omaha8"}

    currencies = {"€": "EUR", "$": "USD", "": "T$"}

    # Static regexes
    re_GameInfo_old = re.compile(
        """
          (\\#Game\\sNo\\s:\\s[0-9]+\\n)?
          \\*\\*\\*\\*\\*?\\s(Cassava|888poker|888)(\\.[a-z]{{2}})?(\\-[a-z]{{2}})?\\s(?P<FAST>Snap\\sPoker\\s)?(BLAST\\s)?Hand\\sHistory\\sfor\\sGame\\s(?P<HID>[0-9]+)\\s\\*\\*\\*\\*\\*\\n
          (?P<CURRENCY1>{LS})?\\s?(?P<SB>[{NUM}]+)\\s?(?P<CURRENCY2>{LS})?/({LS})?\\s?(?P<BB>[{NUM}]+)\\s?({LS})?\\sBlinds\\s
          (?P<LIMIT>No\\sLimit|Fix\\sLimit|Pot\\sLimit)\\s
          (?P<GAME>Holdem|Omaha|OmahaHL|Hold\'em|Omaha\\sHi/Lo|OmahaHL)
          (\\sJackpot\\stable)?
          \\s-\\s\\*\\*\\*\\s
          (?P<DATETIME>.*$)\\s
          (Tournament\\s\\#(?P<TOURNO>\\d+))?
          """.format(**substitutions),
        re.MULTILINE | re.VERBOSE,
    )

    re_GameInfo_new = re.compile(
        r"GAME\s\#(?P<HID2>[0-9]+)\sVersion:[^\n]*\s(?P<GAME2>Omaha\sPL)\s(?P<CURRENCY3>€|\$)(?P<SB2>[0-9.,]+)\s?(?P<CURRENCY4>€|\$)?/(€|\$)?\s?(?P<BB2>[0-9.,]+)[^\n]*\n\s*Table\sInfo:\sBlinds:\s(€|\$)?(?P<SB3>[0-9.,]+)\s?(€|\$)?/(€|\$)?\s?(?P<BB3>[0-9.,]+)\s?(€|\$)?\nTable\s(?P<TABLE>[^,]+),\s(?P<TABLEID>[0-9]+)",
        re.MULTILINE,
    )

    re_GameInfo = re_GameInfo_old

    re_PlayerInfo = re.compile(
        r"""
          ^Seat\s(?P<SEAT>[0-9]+):\s
          (?P<PNAME>.*)\s
          \(\s?({LS})?\s?(?P<CASH>[{NUM}]+)\s?({LS})?(\sin\schips)?\s?\)""".format(**substitutions),
        re.MULTILINE | re.VERBOSE,
    )

    re_HandInfo_old = re.compile(
        """
          ^(
            (Table\\s(?P<TABLE>[-\\ \\#a-zA-Z\\d]+?)\\s)
            |
            (Tournament\\s\\#(?P<TOURNO>\\d+)\\s
              (
                (?P<BUYIN>(
                  ((?P<BIAMT>({LS})?\\s?[{NUM}]+\\s?({LS})?)(\\s\\+\\s?(?P<BIRAKE>({LS})?\\s?[{NUM}]+\\s?({LS})?))?)
                  |
                  (Free)
                  |
                  (.+?)
                ))
              )
              (\\s-\\sTable\\s\\#(?P<TABLEID>\\d+))?\\s
            )
           )
          ((?P<MAX>\\d+)\\sMax\\s)?
          (\\(Real\\sMoney\\))?
          (?P<PLAY>\\((Practice\\sPlay|Play\\sMoney)\\))?
          \\n
          Seat\\s(?P<BUTTON>[0-9]+)\\sis\\sthe\\sbutton
          """.format(**substitutions),
        re.MULTILINE | re.VERBOSE,
    )

    re_HandInfo_new = re.compile(
        r"Table\s(?P<TABLE>[-\\ \#a-zA-Z\d]+?),\s(?P<TABLEID>\d+)",
        re.MULTILINE,
    )

    re_HandInfo = re_HandInfo_old

    re_identify = re.compile(
        r"(\*{4,5}\s(Cassava|888poker|888)(\.[a-z]{2})?(\-[a-z]{2})?\s(Snap\sPoker\s|BLAST\s)?Hand\sHistory\sfor\sGame\s\d+\s)"
    )
    re_SplitHands = re.compile("\n\n+")
    re_TailSplitHands = re.compile("(\n\n\n+)")
    re_Button = re.compile(r"Seat (?P<BUTTON>\d+) is the button", re.MULTILINE)
    re_Board = re.compile(r"\[\s(?P<CARDS>.+)\s\]")
    re_Spanish_10 = re.compile("D([tpeo])")

    re_DateTime = re.compile(
        r"""(?P<D>[0-9]{2})\s(?P<M>[0-9]{2})\s(?P<Y>[0-9]{4})[\- ]+(?P<H>[0-9]+):(?P<MIN>[0-9]+):(?P<S>[0-9]+)""",
        re.MULTILINE,
    )

    short_subst = {"PLYR": r"(?P<PNAME>.+?)", "CUR": r"\$?", "NUM": ".,\\d\xa0"}
    re_PostSB = re.compile(
        r"^{PLYR} posts small blind \[({CUR})?\s?(?P<SB>[{NUM}]+)\s?({CUR})?\]".format(**substitutions),
        re.MULTILINE,
    )
    re_PostBB = re.compile(
        r"^{PLYR} posts big blind \[({CUR})?\s?(?P<BB>[{NUM}]+)\s?({CUR})?\]".format(**substitutions),
        re.MULTILINE,
    )
    re_Antes = re.compile(
        r"^{PLYR} posts (the\s)?ante \[({CUR})?\s?(?P<ANTE>[{NUM}]+)\s?({CUR})?\]".format(**substitutions),
        re.MULTILINE,
    )
    # Required by the converter interface. Pacific's supported catalog below
    # contains community-card games only, so no bring-in is expected there.
    re_BringIn = re.compile(
        r"^{PLYR}: brings[- ]in( low|) for ({CUR})?\s?(?P<BRINGIN>[{NUM}]+)\s?({CUR})?".format(**substitutions),
        re.MULTILINE,
    )
    re_PostBoth = re.compile(
        r"^{PLYR} posts dead blind \[({CUR})?\s?(?P<SB>[{NUM}]+)\s?({CUR})?\s\+\s({CUR})?\s?(?P<BB>[{NUM}]+)\s?({CUR})?\]".format(
            **substitutions
        ),
        re.MULTILINE,
    )
    re_HeroCards = re.compile(
        r"^Dealt to {PLYR}( \[\s(?P<NEWCARDS>.+?)\s\])".format(**substitutions),
        re.MULTILINE,
    )
    re_Action = re.compile(
        r"""
                        ^{PLYR}(?P<ATYPE>\sbets|\schecks|\sraises|\scalls|\sfolds|\sdiscards|\sstands\spat)
                        (\s\[({CUR})?\s?(?P<BET>[{NUM}]+)\s?({CUR})?\])?
                        (\s*and\sis\sall.in)?
                        (\s*and\shas\sreached\sthe\s[{CUR}\s?\d\.]+\scap)?
                        (\s*cards?(\s\[(?P<DISCARDED>.+?)\])?)?\s*$""".format(**substitutions),
        re.MULTILINE | re.VERBOSE,
    )
    re_ShowdownAction = re.compile(
        r"^{} shows \[(?P<CARDS>.*)\]".format(substitutions["PLYR"]),
        re.MULTILINE,
    )
    re_sitsOut = re.compile("^{} sits out".format(substitutions["PLYR"]), re.MULTILINE)
    re_ShownCards = re.compile(
        r"^{} ?(?P<SHOWED>shows|mucks) \[ (?P<CARDS>.*) \]$".format(substitutions["PLYR"]),
        re.MULTILINE,
    )
    re_CollectPot = re.compile(
        r"^{PLYR} collected \[ ({CUR})?\s?(?P<POT>[{NUM}]+)\s?({CUR})? \]$".format(**substitutions),
        re.MULTILINE,
    )
    re_UncalledAnte = re.compile(
        r"^Uncalled (?:ante|bet) \[\s*[$€]?\s*(?P<AMOUNT>[\d,.]+)\s*\] returned to (?P<PNAME>.+?)\.?\s*$",
        re.MULTILINE | re.IGNORECASE,
    )

    def compilePlayerRegexs(self, hand) -> None:
        pass

    def readSupportedGames(self):
        return [
            ["ring", "hold", "nl"],
            ["ring", "hold", "pl"],
            ["ring", "hold", "fl"],
            ["tour", "hold", "nl"],
            ["tour", "hold", "pl"],
            ["tour", "hold", "fl"],
        ]

    def _hole_card_count(self, hand_text: str) -> int:
        """Return the size of the largest hole-card line, 0 if the hand reveals none.

        A hand we observed and that ended without a showdown has no such line.
        """
        lines = [m.group("NEWCARDS") for m in self.re_HeroCards.finditer(hand_text)]
        lines += [m.group("CARDS") for m in self.re_ShownCards.finditer(hand_text)]
        return max((len(line.split(",")) for line in lines), default=0)

    def determineGameType(self, handText):
        info: dict[str, Any] = {}
        m = self.re_GameInfo_old.search(handText)
        is_new = False
        if not m:
            m = self.re_GameInfo_new.search(handText)
            if not m:
                tmp = handText[0:200]
                log.error(f"determine GameType failed: '{tmp}'")
                raise FpdbParseError
            is_new = True

        mg = m.groupdict()
        # print "DEBUG: mg: ", mg

        # Handle both old and new formats
        if not is_new:  # Old format
            mg["HID"]
            limit = mg.get("LIMIT")
            game = mg.get("GAME")
            sb = mg.get("SB")
            bb = mg.get("BB")
            currency1 = mg.get("CURRENCY1")
            currency2 = mg.get("CURRENCY2")
        else:  # New format
            mg["HID2"]
            limit = "Pot Limit"  # These are PLO hands from gametype_id=2
            game = mg.get("GAME2")
            sb = mg.get("SB3", mg.get("SB2"))
            bb = mg.get("BB3", mg.get("BB2"))
            currency1 = mg.get("CURRENCY3")  # From first line
            currency2 = None

        if limit:
            # print "DEBUG: re_GameInfo[LIMIT] \'", limit, "\'"
            info["limitType"] = self.limits[limit]
        if game:
            # print "DEBUG: re_GameInfo[GAME] \'", game, "\'"
            (info["base"], info["category"]) = self.games[game]
            if info["category"] in self.five_card_categories and self._hole_card_count(handText) == 5:
                info["category"] = self.five_card_categories[info["category"]]
        if sb:
            # print "DEBUG: re_GameInfo[SB] \'", sb, "\'"
            info["sb"] = self.clearMoneyString(sb)
        if bb:
            # print "DEBUG: re_GameInfo[BB] \'", bb, "\'"
            info["bb"] = self.clearMoneyString(bb)
        if currency1:
            # print "DEBUG: re_GameInfo[CURRENCY] \'", currency1, "\'"
            info["currency"] = self.currencies[currency1]
        if currency2:
            # print "DEBUG: re_GameInfo[CURRENCY] \'", currency2, "\'"
            info["currency"] = self.currencies[currency2]
        if "FAST" in mg and mg["FAST"] is not None:
            info["fast"] = True

        tour_match = re.search(r"Tournament\s\#(?P<TOURNO>\d+)", handText)
        if tour_match:
            info["TOURNO"] = tour_match.group("TOURNO")
            info["type"] = "tour"
            info["currency"] = "T$"
        elif "TOURNO" in mg and mg["TOURNO"] is not None:
            info["type"] = "tour"
            info["currency"] = "T$"
        else:
            info["type"] = "ring"

        if "currency" not in info:
            if "Play Money" in handText or "Practice Play" in handText:
                info["currency"] = "play"
            else:
                info["currency"] = "USD"

        # Pacific Poker includes the blind levels in the gametype, the following is not needed.
        # if info['limitType'] == 'fl' and info['bb'] is not None and info['type'] == 'ring' and info['base'] != 'stud':
        #    try:
        #        info['sb'] = self.Lim_Blinds[mg['BB']][0]
        #        info['bb'] = self.Lim_Blinds[mg['BB']][1]
        #    except KeyError:
        #        log.error(("determineGameType: Lim_Blinds has no lookup for '%s'" % mg['BB']))
        #        log.error(("determineGameType: Raising FpdbParseError"))
        #        raise FpdbParseError(("Lim_Blinds has no lookup for '%s'") % mg['BB'])

        return info

    def readHandInfo(self, hand) -> None:
        info = {}
        # Try old format first
        m = self.re_HandInfo_old.search(hand.handText, re.DOTALL)
        m2 = self.re_GameInfo_old.search(hand.handText)
        if m is None or m2 is None:
            # Fall back to new format
            m = self.re_HandInfo_new.search(hand.handText, re.DOTALL)
            m2 = self.re_GameInfo_new.search(hand.handText)
            if m is None or m2 is None:
                tmp = hand.handText[0:200]
                log.error(f"readHandInfo failed: '{tmp}'")
                raise FpdbParseError

        info.update(m.groupdict())
        info.update(m2.groupdict())

        # Check for tournament number directly
        tour_match = re.search(r"Tournament\s\#(?P<TOURNO>\d+)", hand.handText)
        if tour_match:
            info["TOURNO"] = tour_match.group("TOURNO")

        # For new format, info might not have DATETIME from re_GameInfo_new.
        # Find DATETIME in handText using re_DateTime.
        if "DATETIME" not in info or not info["DATETIME"]:
            m_dt = self.re_DateTime.search(hand.handText)
            if m_dt:
                info["DATETIME"] = m_dt.group(0)

        # log.debug("readHandInfo: %s" % info)
        for key in info:
            if key == "DATETIME":
                # 28 11 2011 19:05:11
                m1 = self.re_DateTime.finditer(info[key])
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
                hand.startTime = datetime.datetime.strptime(
                    datetimestr,
                    "%Y/%m/%d %H:%M:%S",
                )
                hand.startTime = HandHistoryConverter.changeTimezone(
                    hand.startTime,
                    "ET",
                    "UTC",
                )
                hand.newFormat = datetime.datetime.strptime(
                    "20220908000000",
                    "%Y%m%d%H%M%S",
                )  # this is a guess
                hand.newFormat = HandHistoryConverter.changeTimezone(
                    hand.newFormat,
                    "ET",
                    "UTC",
                )
            if key in ("HID", "HID2"):
                hand.handid = info[key]
            if key == "TOURNO" and info["TOURNO"] is not None:
                hand.tourNo = info[key]
                hand.isKO = False
            if key == "BUYIN" and info["BUYIN"] is not None:
                if info[key] == "Free" or info["BIAMT"] is None:
                    hand.buyin = 0
                    hand.fee = 0
                    hand.buyinCurrency = "FREE"
                else:
                    if info["BUYIN"].find("$") != -1:
                        hand.buyinCurrency = "USD"
                    elif info["BUYIN"].find("€") != -1:
                        hand.buyinCurrency = "EUR"
                    elif info.get("PLAY") is not None:
                        # Practice Play / Play Money tables state a buy-in without
                        # any symbol; the amount is play chips, not real money.
                        hand.buyinCurrency = "play"
                    else:
                        log.error(
                            f"Failed to detect currency. Hand ID: {hand.handid}: '{info[key]}'",
                        )
                        raise FpdbParseError

                    info["BIAMT"] = self.clearMoneyString(info["BIAMT"].strip("$€"))
                    hand.buyin = int(100 * Decimal(info["BIAMT"]))

                    if info["BIRAKE"] is None:
                        hand.fee = 0
                    else:
                        info["BIRAKE"] = self.clearMoneyString(
                            info["BIRAKE"].strip("$€"),
                        )
                        hand.fee = int(100 * Decimal(info["BIRAKE"]))

            if key == "TABLE" and info["TABLE"] is not None:
                hand.tablename = info[key]
            if key == "TABLEID" and info["TABLEID"] is not None:
                hand.tablename = info[key]
            if key == "BUTTON":
                hand.buttonpos = info[key]
            if key == "MAX" and info["MAX"] is not None:
                hand.maxseats = int(info[key])
                hand.gametype["maxSeats"] = hand.maxseats

            if key == "PLAY" and info["PLAY"] is not None:
                # hand.currency = 'play' # overrides previously set value
                hand.gametype["currency"] = "play"

        if "TOURNO" in info and info["TOURNO"] is not None and hand.tablename == "":
            hand.tablename = 1

    def readButton(self, hand) -> None:
        m = self.re_Button.search(hand.handText)
        if m:
            hand.buttonpos = int(m.group("BUTTON"))
        else:
            log.info("readButton: not found")

    def readPlayerStacks(self, hand) -> None:
        m = self.re_PlayerInfo.finditer(hand.handText)
        for a in m:
            if len(a.group("PNAME")) == 0:
                # Some 888/Pacific exports blank out every player name (seats and
                # actions alike), so the hand can't be reconstructed — the actions
                # cannot be attributed to a player. Skip it cleanly as a partial
                # hand instead of reporting a hard parse error.
                msg = f"{hand.handid}: blank player name(s) in an anonymised hand"
                raise FpdbHandPartial(msg)
            hand.addPlayer(
                int(a.group("SEAT")),
                a.group("PNAME"),
                self.clearMoneyString(a.group("CASH")),
            )

    def markStreets(self, hand) -> None:
        # PREFLOP = ** Dealing down cards ** (observed hands don't have this line)
        # This re fails if,  say, river is missing; then we don't get the ** that starts the river.
        if hand.gametype["base"] in ("hold"):
            m = re.search(
                r"(?P<PREFLOP>.+(?=\*\* Dealing flop \*\*)|.+)"
                r"(\*\* Dealing flop \*\* (?P<FLOP>\[ \S\S, \S\S, \S\S \].+(?=\*\* Dealing turn \*\*)|.+))?"
                r"(\*\* Dealing turn \*\* (?P<TURN>\[ \S\S \].+(?=\*\* Dealing river \*\*)|.+))?"
                r"(\*\* Dealing river \*\* (?P<RIVER>\[ \S\S \].+?(?=\*\* Summary \*\*)|.+))?",
                hand.handText,
                re.DOTALL,
            )
        if m is None:
            log.error(f"Unable to recognise streets {hand.handid}")
            raise FpdbParseError
        # print "DEBUG: Matched markStreets"
        m.groupdict()
        #            if 'PREFLOP' in mg:
        #                print "DEBUG: PREFLOP: ", [mg['PREFLOP']]
        #            if 'FLOP' in mg:
        #                print "DEBUG: FLOP: ", [mg['FLOP']]
        #            if 'TURN' in mg:
        #                print "DEBUG: TURN: ", [mg['TURN']]
        #            if 'RIVER' in mg:
        #                print "DEBUG: RIVER: ", [mg['RIVER']]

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
            m = self.re_Board.search(hand.streets[street])
            if m is None:
                raise FpdbHandPartial("Could not identify community cards")
            cards = self.splitCards(m.group("CARDS"))
            hand.setCommunityCards(street, cards)

    def readAntes(self, hand) -> None:
        m = self.re_Antes.finditer(hand.handText)
        for player in m:
            # ~ logging.debug("hand.addAnte(%s,%s)" %(player.group('PNAME'), player.group('ANTE')))
            hand.addAnte(
                player.group("PNAME"),
                self.clearMoneyString(player.group("ANTE")),
            )
            self.allInBlind(hand, "PREFLOP", player, "ante")

    def readBringIn(self, hand) -> None:
        m = self.re_BringIn.search(hand.handText, re.DOTALL)
        if m:
            # ~ logging.debug("readBringIn: %s for %s" %(m.group('PNAME'),  m.group('BRINGIN')))
            hand.addBringIn(m.group("PNAME"), m.group("BRINGIN"))

    def readBlinds(self, hand) -> None:
        liveBlind, hand.allInBlind = True, False
        for a in self.re_PostSB.finditer(hand.handText):
            if a.group("PNAME") in hand.stacks:
                if liveBlind:
                    hand.addBlind(
                        a.group("PNAME"),
                        "small blind",
                        self.clearMoneyString(a.group("SB")),
                    )
                    liveBlind = False
                else:
                    # Post dead blinds as ante
                    hand.addBlind(
                        a.group("PNAME"),
                        "secondsb",
                        self.clearMoneyString(a.group("SB")),
                    )
                self.allInBlind(hand, "PREFLOP", a, "secondsb")
            else:
                log.error(
                    f"readBlinds (SB): '{hand.handid}', '{a.group('PNAME')}' not in hand.stacks",
                )
                raise FpdbParseError
        for a in self.re_PostBB.finditer(hand.handText):
            if a.group("PNAME") in hand.stacks:
                hand.addBlind(
                    a.group("PNAME"),
                    "big blind",
                    self.clearMoneyString(a.group("BB")),
                )
                self.allInBlind(hand, "PREFLOP", a, "big blind")
            else:
                log.error(
                    f"readBlinds (BB): '{hand.handid}', '{a.group('PNAME')}' not in hand.stacks",
                )
                raise FpdbParseError
        for a in self.re_PostBoth.finditer(hand.handText):
            if a.group("PNAME") in hand.stacks:
                if Decimal(self.clearMoneyString(a.group("BB"))) > 0:
                    bb = self.clearMoneyString(a.group("BB"))
                    sb = self.clearMoneyString(a.group("SB"))
                    both = str(Decimal(bb) + Decimal(sb))
                    hand.addBlind(a.group("PNAME"), "both", both)
                else:
                    hand.addBlind(
                        a.group("PNAME"),
                        "secondsb",
                        self.clearMoneyString(a.group("SB")),
                    )
                self.allInBlind(hand, "PREFLOP", a, "both")
            else:
                log.error(
                    f"readBlinds (Both): '{hand.handid}', '{a.group('PNAME')}' not in hand.stacks",
                )
                raise FpdbParseError

    def readHoleCards(self, hand) -> None:
        #    streets PREFLOP, PREDRAW, and THIRD are special cases beacause
        #    we need to grab hero's cards
        for street in ("PREFLOP", "DEAL"):
            if street in list(hand.streets.keys()):
                m = self.re_HeroCards.finditer(hand.streets[street])
                for found in m:
                    #                    if m == None:
                    #                        hand.involved = False
                    #                    else:
                    hand.hero = found.group("PNAME")
                    newcards = self.splitCards(found.group("NEWCARDS"))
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
            m = self.re_HeroCards.finditer(hand.streets[street])
            for found in m:
                player = found.group("PNAME")
                newcards = [] if found.group("NEWCARDS") is None else self.splitCards(found.group("NEWCARDS"))
                oldcards = [] if found.group("OLDCARDS") is None else self.splitCards(found.group("OLDCARDS"))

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

    def readAction(self, hand, street) -> None:
        m = self.re_Action.finditer(hand.streets[street])
        for action in m:
            action.groupdict()
            # print "DEBUG: acts: %s" %acts
            bet = self.clearMoneyString(action.group("BET")) if action.group("BET") else None
            if action.group("PNAME") in hand.stacks:
                if action.group("ATYPE") == " folds":
                    hand.addFold(street, action.group("PNAME"))
                elif action.group("ATYPE") == " checks":
                    hand.addCheck(street, action.group("PNAME"))
                elif action.group("ATYPE") == " calls":
                    hand.addCall(street, action.group("PNAME"), bet)
                elif action.group("ATYPE") == " raises":
                    hand.addCallandRaise(street, action.group("PNAME"), bet)
                elif action.group("ATYPE") == " bets":
                    hand.addBet(street, action.group("PNAME"), bet)
                elif action.group("ATYPE") == " discards":
                    hand.addDiscard(
                        street,
                        action.group("PNAME"),
                        bet,
                        action.group("DISCARDED"),
                    )
                elif action.group("ATYPE") == " stands pat":
                    hand.addStandsPat(street, action.group("PNAME"))
                else:
                    log.warning(
                        f"Unimplemented readAction: '{action.group('PNAME')}' '{action.group('ATYPE')}'",
                    )

                if action.group("ATYPE") not in (" checks", " folds") and not hand.allInBlind:
                    if hand.stacks[action.group("PNAME")] == 0 and action.group("ATYPE") == " raises":
                        hand.checkForUncalled = True
            else:
                log.error(
                    f"readAction: '{hand.handid}', '{action.group('PNAME')}' not in hand.stacks",
                )
                raise FpdbParseError

    def allInBlind(self, hand, street, action, actiontype) -> None:
        if street in ("PREFLOP", "DEAL") and hand.stacks[action.group("PNAME")] == 0:
            if actiontype == "ante":
                if action.group("PNAME") in [p for (p, b) in hand.posted]:
                    hand.checkForUncalled = True
                    hand.allInBlind = True
            elif actiontype in (
                "secondsb",
                "big blind",
                "both",
            ) and not self.re_Antes.search(hand.handText):
                hand.checkForUncalled = True
                hand.allInBlind = True

    def readShowdownActions(self, hand) -> None:
        for shows in self.re_ShowdownAction.finditer(hand.handText):
            cards = shows.group("CARDS").split(", ")
            hand.addShownCards(cards, shows.group("PNAME"))

    def _settle_allin_antes(self, hand, awards):
        """Separate a proven unmatched ante from heads-up all-in awards."""
        antes = hand.pot.antes
        if hand.gametype["type"] != "tour" or hand.sb is None or hand.bb is None:
            return awards
        if Decimal(str(hand.sb)) != 0 or Decimal(str(hand.bb)) != 0:
            return awards
        if len(antes) != 2 or any(value <= 0 for value in antes.values()):
            return awards
        if any(hand.stacks[player] != 0 for player in antes):
            return awards
        if any(hand.actions.get(street) for street in hand.actionStreets if street != "BLINDSANTES"):
            return awards
        ordered = sorted(antes, key=antes.get)
        low, high = ordered
        refund = antes[high] - antes[low]
        contested = 2 * antes[low]
        gross = sum(antes.values(), Decimal(0))
        returns = list(self.re_UncalledAnte.finditer(hand.handText))
        return_lines = re.findall(r"^Uncalled (?:ante|bet)\b.*$", hand.handText, re.MULTILINE | re.IGNORECASE)
        if len(return_lines) != len(returns) or len(returns) > 1:
            raise FpdbHandPartial("Ambiguous Pacific all-in ante return")
        if returns and (returns[0].group("PNAME") != high or
                        Decimal(self.clearMoneyString(returns[0].group("AMOUNT"))) != refund):
            raise FpdbHandPartial("Contradictory Pacific all-in ante return")
        if any(player not in antes or amount < 0 for player, amount in awards):
            raise FpdbHandPartial("Invalid Pacific all-in ante award")
        collected = sum((amount for _, amount in awards), Decimal(0))
        if collected == gross and refund:
            # Some exports include the refund in the high contributor's collection.
            if sum((amount for player, amount in awards if player == high), Decimal(0)) < refund:
                raise FpdbHandPartial("Pacific ante refund has no matching recipient")
            remaining = refund
            adjusted = []
            for player, amount in awards:
                returned = min(amount, remaining) if player == high else Decimal(0)
                remaining -= returned
                if amount != returned:
                    adjusted.append((player, amount - returned))
            awards = adjusted
        elif collected != contested:
            raise FpdbHandPartial("Pacific all-in ante awards do not match the contested pot")
        by_player = {player: sum((amount for name, amount in awards if name == player), Decimal(0))
                     for player in antes}
        high_low = hand.gametype.get("category") in {"omahahilo", "5_omaha8", "6_omaha8", "studhilo", "sstudhilo"}
        if not high_low and all(by_player.values()) and abs(by_player[high] - by_player[low]) > 1:
            raise FpdbHandPartial("Ambiguous Pacific split of the contested pot")
        if refund:
            hand.addUncalledAnte(high, refund)
            hand.pot.returned[high] = hand.pot.returned.get(high, Decimal(0)) + refund
            hand.pacific_ante_return = (high, refund)
        return awards

    def readCollectPot(self, hand) -> None:
        awards = []
        for m in self.re_CollectPot.finditer(hand.handText):
            player = m.group("PNAME")
            for prefix in ("First runout ", "Second runout "):
                if player.startswith(prefix):
                    player = player[len(prefix):]
            awards.append((player, Decimal(self.clearMoneyString(m.group("POT")))))
        hand.pacific_raw_ante_awards = tuple(awards)
        for player, amount in self._settle_allin_antes(hand, awards):
            hand.addCollectPot(player, str(amount))

    def readShownCards(self, hand) -> None:
        for m in self.re_ShownCards.finditer(hand.handText):
            if m.group("CARDS") is not None:
                cards = m.group("CARDS")
                cards = self.splitCards(cards)

                (shown, mucked) = (False, False)
                if m.group("SHOWED") == "shows":
                    shown = True
                elif m.group("SHOWED") == "mucks":
                    mucked = True

                # print "DEBUG: hand.addShownCards(%s, %s, %s, %s)" %(cards, m.group('PNAME'), shown, mucked)
                hand.addShownCards(
                    cards=cards,
                    player=m.group("PNAME"),
                    shown=shown,
                    mucked=mucked,
                )

    def splitCards(self, cards):
        # Polish
        cards = cards.replace("Kreuz", "c")
        cards = cards.replace("Karo", "d")
        cards = cards.replace("Pik", "s")
        cards = cards.replace("Herz", "h")
        cards = cards.replace("10", "T")
        # Russian
        cards = cards.replace("\xd2", "Q")
        cards = cards.replace("\xc2", "A")
        cards = cards.replace("\xc4", "J")
        # Spanish
        cards = self.re_Spanish_10.sub(r"T\g<1>", cards)
        cards = cards.replace("t", "h")
        cards = cards.replace("p", "s")
        cards = cards.replace("e", "d")
        cards = cards.replace("o", "h")
        # Dutch
        cards = cards.replace("B", "J")
        cards = cards.replace("V", "Q")
        cards = cards.replace("H", "K")
        # Swedish
        cards = cards.replace("Kn", "J")
        cards = cards.replace("D", "Q")
        cards = cards.replace("E", "A")
        return cards.split(", ")

    @staticmethod
    def getTableTitleRe(type, table_name=None, tournament=None, table_number=None):
        # Tournament tables look like:
        # Tour NLH 50+5 Brouhaha ID #28353026 Table #7 Blinds: 200/400
        log.info(
            f"read Table Title: table_name='{table_name}' tournament='{tournament}' table_number='{table_number}'",
        )
        regex = f"{table_name}"
        if tournament:
            regex = f"{tournament} Table #{table_number}"

        log.info(f"read Table Title returns: '{regex}'")
        return regex

    def readSummaryInfo(self, summaryInfoList):
        self.status = True
        return self.status

    def readSTP(self, hand) -> None:
        """Read Splash the Pot - not implemented for Pacific."""
        pass

    def readTourneyResults(self, hand) -> None:
        """Read tourney results - not implemented for Pacific."""
        pass

    def readOther(self, hand) -> None:
        """Read other info - not implemented for Pacific."""
        pass
