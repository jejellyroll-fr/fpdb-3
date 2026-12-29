#!/usr/bin/env python
from __future__ import annotations

# -*- coding: utf-8 -*-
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
from fpdb_3_legacy import L10n

_ = L10n.get_translation()

import datetime
import re
from decimal import Decimal

from fpdb_3_legacy.HandHistoryConverter import FpdbHandPartial, FpdbParseError, HandHistoryConverter, log

# Class for converting Everleaf HH format.


class Everleaf(HandHistoryConverter):
    sitename = "Everleaf"
    filetype = "text"
    codepage = ("utf-8", "cp1252")
    siteId = 3  # Needs to match id entry in Sites database
    compiledPlayers: set[str] = set()

    substitutions = {
        "LEGAL_ISO": "USD|EUR|GBP|CAD|FPP",  # legal ISO currency codes
        # The hand history is decoded before these regexes run, so both UTF-8
        # and cp1252 euro bytes arrive here as the same Unicode character.
        # This value is interpolated inside regex character classes: keeping
        # alternation pipes here would incorrectly accept ``|`` as currency.
        "LS": "\\$\u20ac\u02c6",
        "PLAYERS": r"(?P<PNAME>.+?)",
        "TAB": "-\u2013'\\s\\da-zA-Z#_()",  # legal characters for tablename
        "NUM": ".,\\d",  # legal characters in number format
    }

    Lim_Blinds = {
        "0.04": ("0.01", "0.02"),
        "0.10": ("0.02", "0.05"),
        "0.20": ("0.05", "0.10"),
        "0.50": ("0.12", "0.25"),
        "1.00": ("0.25", "0.50"),
        "1": ("0.25", "0.50"),
    }

    # Static regexes
    re_Identify = re.compile("\\*{5}\\sHand\\shistory\\sfor\\sgame\\s#\\d+\\s|Partouche\\sPoker\\s")
    re_SplitHands = re.compile(r"\n\n\n+")
    re_TailSplitHands = re.compile(r"(\n\n\n+)")
    re_HID = re.compile(r"(Game\s\#|partie\s)(?P<HID>[0-9]+)")
    re_GameInfo = re.compile(
        r"^(Blinds )? ?(?P<CURRENCY>[{LS}]?)(?P<SB>[{NUM}]+) ?/ ? ?[{LS}]?(?P<BB>[{NUM}]+) (?P<LIMIT>NL|PL|) ?(?P<GAME>Hold\'em|Omaha(?: Hi/Lo)?|7\sCard\sStud(?: Hi/Lo)?|Razz)(?=[ \t]*(?:-|$))".format(
            **substitutions
        ),
        re.MULTILINE,
    )
    re_HandInfo = re.compile(
        r".*\n(.*#|.* partie )[0-9]+.*(\n|\n\n)(Blinds )? ?(?P<CURRENCY>[{LS}])?(?P<SB>[{NUM}]+) ?/ ?(?:[{LS}])?(?P<BB>[{NUM}]+) (?P<GAMETYPE>.+?)(\s-\s(?P<MAX>\d+)\sMax)? - (?P<DATETIME>\d\d\d\d/\d\d/\d\d - \d\d:\d\d:\d\d)\nTable (?P<TABLE>.+$)".format(**substitutions),
        re.MULTILINE,
    )
    re_Button = re.compile(r"^Seat (?P<BUTTON>\d+) is the button$", re.MULTILINE)
    re_PlayerInfo = re.compile(
        r"""^Seat\s(?P<SEAT>[0-9]+):\s(?P<PNAME>.*)\s+
                                    \(
                                      \s+[{LS}]?\s?(?P<CASH>[{NUM}]+)
                                          (\s(USD|EURO|EUR|Chips|GEL)?(new\splayer|All-in)?)?
                                  \s?\)$
                                  """.format(**substitutions),
        re.MULTILINE | re.VERBOSE,
    )
    re_Board = re.compile(r"\[ (?P<CARDS>.+) \]")
    re_TourneyInfoFromFilename = re.compile(r".*TID_(?P<TOURNO>[0-9]+)-(?P<TABLE>[0-9]+).*\.txt")
    re_TourneyFromHH = re.compile("Tournament\\s\\#(?P<TOURNO>[0-9]+)")

    @staticmethod
    def _set_tournament_identity(hand, tournament_number, table_name):
        """Store the tournament metadata available in an Everleaf history.

        Everleaf hand histories contain no buy-in or fee. Import therefore
        remains deterministic and offline, and explicitly records those
        unavailable values instead of consulting an external service.
        """
        hand.tourNo = tournament_number
        hand.tablename = table_name
        hand.buyin = 0
        hand.fee = 0
        hand.buyinCurrency = "NA"

    def compilePlayerRegexs(self, hand):
        players = set([player[1] for player in hand.players])
        if not players <= self.compiledPlayers:  # x <= y means 'x is subset of y'
            # we need to recompile the player regexs.
            self.compiledPlayers = players

            self.re_PostSB = re.compile(
                r"^{PLAYERS}: posts small blind \[ ?[{LS}]? ?(?P<SB>[{NUM}]+)\s?.*\]$".format(**self.substitutions),
                re.MULTILINE,
            )
            self.re_PostBB = re.compile(
                r"^{PLAYERS}: posts big blind \[ ?[{LS}]? ?(?P<BB>[{NUM}]+)\s?.*\]$".format(**self.substitutions),
                re.MULTILINE,
            )
            self.re_PostBoth = re.compile(
                r"^{PLAYERS}: posts both blinds \[ ?[{LS}]? ?(?P<SBBB>[{NUM}]+)\s.*\]$".format(**self.substitutions),
                re.MULTILINE,
            )
            self.re_Antes = re.compile(
                r"^{PLAYERS}: posts ante \[ ?[{LS}]? ?(?P<ANTE>[{NUM}]+)\s.*\]$".format(**self.substitutions),
                re.MULTILINE,
            )
            self.re_BringIn = re.compile(
                r"^{PLAYERS} posts bring-in  ?[{LS}]?\s?(?P<BRINGIN>[{NUM}]+)\.".format(**self.substitutions),
                re.MULTILINE,
            )
            self.re_Completes = re.compile(
                r"^{PLAYERS} completes to  ?[{LS}]?\s?(?P<BET>[{NUM}]+)\.".format(**self.substitutions), re.MULTILINE
            )
            self.re_HeroCards = re.compile(
                r"^Dealt to {PLAYERS} \[ (?P<CARDS>.*) \]$".format(**self.substitutions), re.MULTILINE
            )
            # ^%s(?P<ATYPE>: bets| checks| raises| calls| folds)(\s\[(?:\$| €|) (?P<BET>[.,\d]+) (USD|EURO|EUR|Chips)\])?
            self.re_Action = re.compile(
                r"^{PLAYERS}(?P<ATYPE>: bets| checks| raises| calls| folds)(\s\[(?: ?[{LS}]?) ?(?P<BET>[{NUM}]+)\s?(USD|EURO|EUR|Chips|GEL|)\])?".format(**self.substitutions),
                re.MULTILINE,
            )
            self.re_ShowdownAction = re.compile(
                # The combination may be separated from the cards by a space or
                # glued directly to the bracket (Partouche skin), or absent.
                r"^{PLAYERS} (?P<SHOWED>shows|mucks) \[ (?P<CARDS>.*?) \](?:[ \t]*(?P<STRING>.+))?$".format(**self.substitutions),
                re.MULTILINE,
            )
            self.re_CollectPot = re.compile(
                # ChazDazzle, fpdb-chaz #142. Horizontal whitespace cannot
                # consume the next player's payout line.
                r"^{PLAYERS} wins[ \t]+(?:(?:high|low)[ \t]+)?\(?[ \t]?[{LS}]?[ \t]?(?P<POT>[{NUM}]+)[ \t]?(USD|EURO|EUR|chips|GEL)?\)?".format(**self.substitutions),
                re.MULTILINE,
            )

    def readSupportedGames(self):
        return [
            ["ring", "hold", "nl"],
            ["ring", "hold", "pl"],
            ["ring", "hold", "fl"],
            ["ring", "stud", "fl"],
            ["tour", "hold", "nl"],
            ["tour", "hold", "fl"],
            ["tour", "hold", "pl"],
        ]

    def determineGameType(self, handText):
        """return dict with keys/values:
            'type'       in ('ring', 'tour')
            'limitType'  in ('nl', 'cn', 'pl', 'cp', 'fl')
            'base'       in ('hold', 'stud', 'draw')
            'category'   in ('holdem', 'omahahi', omahahilo', 'razz', 'studhi', 'studhilo', 'fivedraw', '27_1draw', '27_3draw', 'badugi')
            'hilo'       in ('h','l','s')
            'smallBlind' int?
            'bigBlind'   int?
            'smallBet'
            'bigBet'
            'currency'  in ('USD', 'EUR', 'T$', <countrycode>)
        or None if we fail to get the info"""
        # Blinds $0.50/$1 PL Omaha - 2008/12/07 - 21:59:48
        # Blinds $0.05/$0.10 NL Hold'em - 2009/02/21 - 11:21:57
        # $0.25/$0.50 7 Card Stud - 2008/12/05 - 21:43:59

        # Tourney:
        # Everleaf Gaming Game #75065769
        # ***** Hand history for game #75065769 *****
        # Blinds 10/20 NL Hold'em - 2009/02/25 - 17:30:32
        # Table 2
        info = {"type": "ring"}

        m = self.re_GameInfo.search(handText)
        if not m:
            tmp = handText[0:200]
            log.error(_("EverleafToFpdb.determineGameType: '%s'") % tmp)
            raise FpdbParseError

        mg = m.groupdict()

        # translations from captured groups to our info strings
        limits = {"NL": "nl", "PL": "pl", "": "fl"}
        games = {  # base, category
            "Hold'em": ("hold", "holdem"),
            "Omaha": ("hold", "omahahi"),
            "Omaha Hi/Lo": ("hold", "omahahilo"),
            "Razz": ("stud", "razz"),
            "7 Card Stud": ("stud", "studhi"),
            "7 Card Stud Hi/Lo": ("stud", "studhilo"),
        }
        currencies = {"ˆ": "EUR", "€": "EUR", "$": "USD", "": "T$"}
        if "LIMIT" in mg:
            info["limitType"] = limits[mg["LIMIT"]]
        if "GAME" in mg:
            (info["base"], info["category"]) = games[mg["GAME"]]
        if "SB" in mg:
            info["sb"] = self.clearMoneyString(mg["SB"])
        if "BB" in mg:
            info["bb"] = self.clearMoneyString(mg["BB"])
        if "CURRENCY" in mg:
            info["currency"] = currencies[mg["CURRENCY"]]
            if info["currency"] == "T$":
                info["type"] = "tour"
        # NB: SB, BB must be interpreted as blinds or bets depending on limit type.
        if info["limitType"] == "fl" and info["bb"] is not None:
            if info["type"] == "ring":
                try:
                    bb = self.clearMoneyString(mg["BB"].replace(",", ""))
                    info["sb"] = self.Lim_Blinds[bb][0]
                    info["bb"] = self.Lim_Blinds[bb][1]
                except KeyError:
                    tmp = handText[0:200]
                    log.error(
                        _("EverleafToFpdb.determineGameType: Lim_Blinds has no lookup for '%s' - '%s'")
                        % (mg["BB"], tmp)
                    )
                    raise FpdbParseError
            else:
                sb = self.clearMoneyString(mg["SB"].replace(",", ""))
                info["sb"] = str((Decimal(sb) / 2).quantize(Decimal("0.01")))
                info["bb"] = str(Decimal(sb).quantize(Decimal("0.01")))
        return info

    def readHandInfo(self, hand):
        m = self.re_HandInfo.search(hand.handText)
        if m is None:
            tmp = hand.handText[0:200]
            log.error(_("EverleafToFpdb.readHandInfo: '%s'") % tmp)
            raise FpdbParseError

        # log.debug("HID %s, Table %s" % (m.group('HID'),  m.group('TABLE')))
        mh = self.re_HID.search(hand.handText)
        if mh is None:
            raise FpdbParseError("Could not identify hand ID")
        hand.handid = mh.group("HID")
        hand.tablename = m.group("TABLE")
        if m.group("MAX"):
            hand.maxseats = int(
                m.group("MAX")
            )  # assume 4-max unless we have proof it's a larger/smaller game, since everleaf doesn't give seat max info

        currencies = {"ˆ": "EUR", "€": "EUR", "$": "USD", "": "T$"}
        mg = m.groupdict()
        if mg["CURRENCY"] is not None:
            hand.gametype["currency"] = currencies[mg["CURRENCY"]]
        else:
            hand.gametype["currency"] = "T$"

        t = self.re_TourneyInfoFromFilename.search(self.in_path)
        if t:
            self._set_tournament_identity(hand, t.group("TOURNO"), t.group("TABLE"))
        else:
            t1 = self.re_TourneyFromHH.search(hand.handText)
            if t1:
                self._set_tournament_identity(hand, t1.group("TOURNO"), m.group("TABLE"))

        # Everleaf time is GMT/UTC; make the value explicitly UTC-aware.
        hand.startTime = datetime.datetime.strptime(
            m.group("DATETIME"), "%Y/%m/%d - %H:%M:%S"
        ).replace(tzinfo=datetime.UTC)
        return

    def readPlayerStacks(self, hand):
        m = self.re_PlayerInfo.finditer(hand.handText)
        for a in m:
            seatnum = int(a.group("SEAT"))
            hand.addPlayer(seatnum, a.group("PNAME"), a.group("CASH"))

    def markStreets(self, hand):
        if hand.gametype["base"] == "hold":
            m = re.search(
                r"\*\* Dealing down cards \*\*(?P<PREFLOP>.+(?=\*\* Dealing Flop \*\*)|.+)"
                r"(\*\* Dealing Flop \*\*(?P<FLOP> \[ \S\S, \S\S, \S\S \].+(?=\*\* Dealing Turn \*\*)|.+))?"
                r"(\*\* Dealing Turn \*\*(?P<TURN> \[ \S\S \].+(?=\*\* Dealing River \*\*)|.+))?"
                r"(\*\* Dealing River \*\*(?P<RIVER> \[ \S\S \].+))?",
                hand.handText,
                re.DOTALL,
            )
        elif hand.gametype["base"] == "stud":
            # Everleaf used both two-star title-case and four-star lower-case
            # markers. Split at complete lines before assigning any actions.
            markers = list(re.finditer(r"(?im)^[ \t]*\*+\s*dealing\b[^\r\n]*", hand.handText))
            names = {
                "down cards": "THIRD",
                "4th street": "FOURTH",
                "5th street": "FIFTH",
                "6th street": "SIXTH",
                "7th street": "SEVENTH",
                "river": "SEVENTH",
            }
            streets = ("THIRD", "FOURTH", "FIFTH", "SIXTH", "SEVENTH")
            boundaries: list[tuple[str, int, int]] = []
            for marker in markers:
                match = re.fullmatch(r"(\*{2}|\*{4})[ \t]+dealing[ \t]+(.+?)[ \t]+\1", marker.group().strip(), re.I)
                street = names.get(match.group(2).lower()) if match else None
                if street is None or len(boundaries) >= len(streets) or street != streets[len(boundaries)]:
                    hand.addStreets(None)
                    return
                boundaries.append((street, marker.start(), marker.end()))
            if not boundaries:
                hand.addStreets(None)
                return
            hand.streets["ANTES"] = hand.handText[: boundaries[0][1]]
            for index, (street, _, end) in enumerate(boundaries):
                next_start = boundaries[index + 1][1] if index + 1 < len(boundaries) else len(hand.handText)
                hand.streets[street] = hand.handText[end:next_start]
            return
        hand.addStreets(m)

    def readCommunityCards(self, hand, street):  # street has been matched by markStreets, so exists in this hand
        # If this has been called, street is a street which gets dealt community cards by type hand
        # but it might be worth checking somehow.
        #        if street in ('FLOP','TURN','RIVER'):   # a list of streets which get dealt community cards (i.e. all but PREFLOP)
        log.debug(f"readCommunityCards ({street})")
        m = self.re_Board.search(hand.streets[street])
        if m is None:
            raise FpdbParseError("Could not identify community cards")
        cards = m.group("CARDS")
        cards = [card.strip() for card in cards.split(",")]
        hand.setCommunityCards(street=street, cards=cards)

    def readAntes(self, hand):
        log.debug(_("reading antes"))
        m = self.re_Antes.finditer(hand.handText)
        for player in m:
            log.debug("hand.addAnte({},{})".format(player.group("PNAME"), player.group("ANTE")))
            hand.addAnte(player.group("PNAME"), self.clearMoneyString(player.group("ANTE")))

    def readBringIn(self, hand):
        m = self.re_BringIn.search(hand.handText, re.DOTALL)
        if m:
            log.debug("Player bringing in: {} for {}".format(m.group("PNAME"), m.group("BRINGIN")))
            hand.addBringIn(m.group("PNAME"), self.clearMoneyString(m.group("BRINGIN")))
        else:
            log.warning(_("No bringin found."))

    def readBlinds(self, hand):
        m = self.re_PostSB.search(hand.handText)
        if m is not None:
            hand.addBlind(m.group("PNAME"), "small blind", self.clearMoneyString(m.group("SB")))
        else:
            log.debug(_("No small blind"))
            hand.addBlind(None, None, None)
        for a in self.re_PostBB.finditer(hand.handText):
            hand.addBlind(a.group("PNAME"), "big blind", self.clearMoneyString(a.group("BB")))
        for a in self.re_PostBoth.finditer(hand.handText):
            hand.addBlind(a.group("PNAME"), "both", self.clearMoneyString(a.group("SBBB")))

    def readButton(self, hand):
        button_match = self.re_Button.search(hand.handText)
        if button_match is None:
            raise FpdbParseError("Could not identify button")
        hand.buttonpos = int(button_match.group("BUTTON"))

    def readHoleCards(self, hand):
        if hand.gametype["base"] == "stud":
            self._read_stud_deals(hand)
            return
        m = self.re_HeroCards.search(hand.handText)
        if m:
            hand.hero = m.group("PNAME")
            # "2c, qh" -> ["2c","qc"]
            # Also works with Omaha hands.
            cards = m.group("CARDS")
            cards = [card.strip() for card in cards.split(",")]
            #            hand.addHoleCards(cards, m.group('PNAME'))
            hand.addHoleCards("PREFLOP", hand.hero, closed=cards, shown=False, mucked=False, dealt=True)

        else:
            # Not involved in hand
            hand.involved = False

    def _read_stud_deals(self, hand):
        """Keep each observed Stud deal on its own street and visibility slot."""
        private_holders = set()
        deal = re.compile(r"^Dealt to (?P<PNAME>.+?) \[ (?P<CARDS>.*?) \]\.?[ \t\r]*$", re.MULTILINE)
        for street in ("THIRD", "FOURTH", "FIFTH", "SIXTH", "SEVENTH"):
            for match in deal.finditer(hand.streets.get(street) or ""):
                player = match.group("PNAME")
                cards = [card.strip() for card in match.group("CARDS").split(",")]
                if not all(re.fullmatch(r"[2-9TJQKA][cdhs]", card) for card in cards):
                    raise FpdbParseError("Invalid Everleaf Stud deal")
                if street == "THIRD" and len(cards) == 3:
                    # The native format lists the two downcards before the door card.
                    private_holders.add(player)
                    hand.addHoleCards(street, player, open=cards[2:], closed=cards[:2], dealt=True)
                elif len(cards) == 1:
                    if street == "SEVENTH":
                        hand.addHoleCards(street, player, closed=cards)
                    else:
                        hand.addHoleCards(street, player, open=cards)
                else:
                    raise FpdbParseError("Invalid Everleaf Stud deal length")
        if len(private_holders) == 1:
            hand.hero = next(iter(private_holders))
        else:
            hand.involved = False

    def readStudPlayerCards(self, hand, street):
        log.warning(_("%s cannot read all stud/razz hands yet.") % hand.sitename)

    def readAction(self, hand, street):
        log.debug(f"readAction ({street})")
        actions = list(self.re_Action.finditer(hand.streets[street]))
        if street == "THIRD":
            actions.extend(self.re_Completes.finditer(hand.streets[street]))
            actions.sort(key=lambda action: action.start())
        for action in actions:
            if action.re is self.re_Completes:
                hand.addComplete(street, action.group("PNAME"), action.group("BET"))
                continue
            # log.error("%s %s" % (action.group('ATYPE'), action.groupdict()))
            if action.group("ATYPE") == " folds":
                hand.addFold(street, action.group("PNAME"))
            elif action.group("ATYPE") == " checks":
                hand.addCheck(street, action.group("PNAME"))
            elif action.group("ATYPE") == " calls":
                hand.addCall(street, action.group("PNAME"), action.group("BET"))
            elif action.group("ATYPE") == " raises":
                hand.addCallandRaise(street, action.group("PNAME"), action.group("BET"))
            elif action.group("ATYPE") == ": bets":
                hand.addBet(street, action.group("PNAME"), action.group("BET"))
            elif action.group("ATYPE") == " complete to":
                hand.addComplete(street, action.group("PNAME"), action.group("BET"))
            else:
                log.debug(
                    _("Unimplemented %s: '%s' '%s'") % ("readAction", action.group("PNAME"), action.group("ATYPE"))
                )

    def readShowdownActions(self, hand):
        """Reads lines where holecards are reported in a showdown"""
        log.debug("readShowdownActions")
        for shows in self.re_ShowdownAction.finditer(hand.handText):
            cards = shows.group("CARDS")
            cards = cards.split(", ")
            log.debug("readShowdownActions {} {}".format(cards, shows.group("PNAME")))
            hand.addShownCards(cards, shows.group("PNAME"))

    def readCollectPot(self, hand):
        for line in hand.handText.splitlines():
            if any(line.startswith(player[1] + " wins ") for player in hand.players) and not self.re_CollectPot.match(line):
                raise FpdbHandPartial("Unrecognized payout")
        for m in self.re_CollectPot.finditer(hand.handText):
            hand.addCollectPot(player=m.group("PNAME"), pot=m.group("POT"))

    def readShownCards(self, hand):
        """Reads lines where hole & board cards are mixed to form a hand (summary lines)"""
        for m in self.re_ShowdownAction.finditer(hand.handText):
            if m.group("CARDS") is not None:
                cards = m.group("CARDS")
                cards = cards.split(", ")
                string = m.group("STRING")
                player = m.group("PNAME")

                (shown, mucked) = (False, False)
                if m.group("SHOWED") in ("shows", "showed"):
                    shown = True
                elif m.group("SHOWED") in ("mucks", "mucked"):
                    mucked = True

                log.debug(f"readShownCards {player} cards={cards}")
                #                hand.addShownCards(cards=None, player=m.group('PNAME'), holeandboard=cards)
                hand.addShownCards(cards=cards, player=player, shown=shown, mucked=mucked, string=string)

    @staticmethod
    def getTableTitleRe(type, table_name=None, tournament=None, table_number=None):
        if tournament:
            return re.escape(f"{table_number} - Tournament ID: {tournament} - ")
        return f"{re.escape(table_name)} (\\(\\d+\\) )?-"

    def readSTP(self, hand):
        """Read Splash the Pot - not implemented."""
        pass

    def readTourneyResults(self, hand):
        """Read tourney results - not implemented."""
        pass

    def readOther(self, hand):
        """Read other info - not implemented."""
        pass

    def readSummaryInfo(self, summaryInfoList):
        """Read summary info - not implemented."""
        return True
