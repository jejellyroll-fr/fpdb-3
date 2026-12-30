"""parses and stores summary sections from e.g. eMail or summary files."""

from __future__ import annotations

# Copyright 2009-2011 Stephane Alessio
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU Affero General Public License as published by
# the Free Software Foundation, version 3 of the License.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU Affero General Public License
# along with this program. If not, see <http://www.gnu.org/licenses/>.
# In the "official" distribution you can find the license in agpl-3.0.txt.
# import L10n
# _ = L10n.get_translation()
import datetime
import pprint
import re
import sys
from typing import Any

from fpdb_3_legacy import Database
from fpdb_3_legacy.HandHistoryConverter import HandHistoryConverter
from fpdb_3_legacy.loggingFpdb import get_logger

try:
    import xlrd
except ImportError:
    xlrd = None


log = get_logger("tourney_summary_parser")


def _normalise_line_endings(text: str) -> str:
    """Strip carriage returns, as the hand-history path does on its own input.

    A converter that captures a value at end of line otherwise keeps the "\r"
    in it, and every later comparison against a plain literal fails silently.
    Winamax read "semiturbo\r" that way and filed turbo tournaments as normal
    ones on any machine whose files use CRLF.
    """
    return text.replace("\r\n", "\n").replace("\r", "\n")


class TourneySummary:
    ################################################################
    #    Class Variables
    UPS = {
        "a": "A",
        "t": "T",
        "j": "J",
        "q": "Q",
        "k": "K",
        "S": "s",
        "C": "c",
        "H": "h",
        "D": "d",
    }  # SAL- TO KEEP ??
    LCS = {"H": "h", "D": "d", "C": "c", "S": "s"}  # SAL- TO KEEP ??
    SYMBOL = {"USD": "$", "EUR": "$", "T$": "", "play": ""}
    MS = {"horse": "HORSE", "8game": "8-Game", "hose": "HOSE", "ha": "HA"}
    SITEIDS = {
        "Fulltilt": 1,
        "Full Tilt Poker": 1,
        "PokerStars": 2,
        "Everleaf": 3,
        "Boss": 4,
        "OnGame": 5,
        "UltimateBet": 6,
        "Betfair": 7,
        "Absolute": 8,
        "PartyPoker": 9,
        "PacificPoker": 10,
        "Partouche": 11,
        "Merge": 12,
        "PKR": 13,
        "iPoker": 14,
        "GGPoker": 27,
        "Winamax": 15,
        "Everest": 16,
        "Cake": 17,
        "Entraction": 18,
        "BetOnline": 19,
        "Microgaming": 20,
        "Bovada": 21,
        "Enet": 22,
        "SealsWithClubs": 23,
        "WinningPoker": 24,
        "Run It Once Poker": 26,
    }

    def __init__(
        self,
        db,
        config,
        siteName,
        summaryText,
        in_path="-",
        builtFrom="HHC",
        header="",
    ) -> None:
        self.db = db
        self.authoritative_entry_counts: dict[str, int] = {}
        self.config = config
        self.import_parameters = self.config.get_import_parameters()
        self.siteName = siteName
        self.siteId = None

        # Try to get site ID from database first
        if self.db and hasattr(self.db, "get_site_id"):
            try:
                site_id_result = self.db.get_site_id(siteName)
                if site_id_result and len(site_id_result) > 0:
                    self.siteId = site_id_result[0][0]
                    log.debug(f"Got siteId {self.siteId} from database for {siteName}")
            except (
                Exception
            ) as e:  # intentional broad catch: DB site-id lookup best-effort, falls back to hardcoded SITEIDS
                log.exception(f"Error getting site ID from database: {e}")

        # Fallback to hardcoded SITEIDS if database lookup fails
        if self.siteId is None and siteName in self.SITEIDS:
            self.siteId = self.SITEIDS[siteName]
            log.debug(f"Using hardcoded siteId {self.siteId} for {siteName}")

        if self.siteId is None:
            log.error(f"Could not determine site ID for {siteName}")

        self.in_path = in_path
        self.header = header

        self.summaryText = summaryText
        self.tourneyName: str | None = None
        self.tourneyTypeId: int | None = None
        self.tourneyId: int | None = None
        self.startTime: datetime.datetime | None = None
        self.endTime: datetime.datetime | None = None
        self.tourNo: str | None = None
        self.currency: str | None = None
        self.buyinCurrency: str | None = None
        self.buyin = 0
        self.fee = 0
        self.hero: str | None = None
        self.maxseats = 0
        self.entries = 0
        self.speed = "Normal"
        self.prizepool = 0  # Make it a dict in order to deal (eventually later) with non-money winnings : {'MONEY' : amount, 'OTHER' : Value ??}
        self.buyInChips = 0
        self.mixed: str | None = None
        self.isRebuy = False
        self.isAddOn = False
        self.isKO = False
        self.isProgressive = False
        self.isMatrix = False
        self.isShootout = False
        self.isFast = False
        self.rebuyChips: int | None = None
        self.addOnChips: int | None = None
        self.rebuyCost = 0
        self.addOnCost = 0
        self.totalRebuyCount: int | None = None
        self.totalAddOnCount: int | None = None
        self.koBounty = 0
        self.isSng = False
        self.stack = "Regular"
        self.isStep = False
        self.stepNo = 0
        self.isChance = False
        self.chanceCount = 0
        self.isMultiEntry = False
        self.isReEntry = False
        self.isNewToGame = False
        self.isHomeGame = False
        self.isSplit = False
        self.isFifty50 = False
        self.isTime = False
        self.timeAmt = 0
        self.isSatellite = False
        self.isDoubleOrNothing = False
        self.isCashOut = False
        self.isOnDemand = False
        self.isFlighted = False
        self.isGuarantee = False
        self.guaranteeAmt = 0
        self.added: int | None = None
        self.addedCurrency: str | None = None
        self.isLottery = False
        self.tourneyMultiplier = 1
        self.gametype: dict[str, str | None] = {"category": None, "limitType": None, "mix": "none"}
        self.players: dict[str, list[int]] = {}
        self.comment: str | None = None
        self.commentTs: datetime.datetime | None = None

        # Collections indexed by player names
        self.playerIds: dict[str, int] = {}
        self.tourneysPlayersIds: dict[str, int] = {}
        self.ranks: dict[str, list[int | None]] = {}
        self.winnings: dict[str, list[int | None]] = {}
        self.winningsCurrency: dict[str, list[str | None]] = {}
        self.rebuyCounts: dict[str, list[int | None]] = {}
        self.addOnCounts: dict[str, list[int | None]] = {}
        self.koCounts: dict[str, list[int | None]] = {}
        # Bounty money won, in hundredths (#447): the rank lines' winnings are prize money only.
        self.koWinnings: dict[str, list[int | None]] = {}

        if builtFrom == "IMAP":
            # Fix line endings?
            pass
        if self.db is None:
            self.db = Database.Database(config)

        self.parseSummary()

    # end def __init__

    def __str__(self) -> str:
        vars = (
            (("SITE"), self.siteName),
            (("START TIME"), self.startTime),
            (("END TIME"), self.endTime),
            (("TOURNEY NAME"), self.tourneyName),
            (("TOURNEY NO"), self.tourNo),
            (("TOURNEY TYPE ID"), self.tourneyTypeId),
            (("TOURNEY ID"), self.tourneyId),
            (("BUYIN"), self.buyin),
            (("FEE"), self.fee),
            (("CURRENCY"), self.currency),
            (("HERO"), self.hero),
            (("MAX SEATS"), self.maxseats),
            (("ENTRIES"), self.entries),
            (("SPEED"), self.speed),
            (("PRIZE POOL"), self.prizepool),
            (("STARTING CHIP COUNT"), self.buyInChips),
            (("MIXED"), self.mixed),
            (("REBUY"), self.isRebuy),
            (("ADDON"), self.isAddOn),
            (("KO"), self.isKO),
            (("PROGRESSIVE"), self.isProgressive),
            (("MATRIX"), self.isMatrix),
            (("SHOOTOUT"), self.isShootout),
            (("FAST"), self.isFast),
            (("MULTI ENTRY"), self.isMultiEntry),
            (("RE-ENTRY"), self.isReEntry),
            (("NEW TO GAME"), self.isNewToGame),
            (("HOME GAME"), self.isHomeGame),
            (("SPLIT"), self.isSplit),
            (("FIFTY50"), self.isFifty50),
            (("TIME"), self.isTime),
            (("TIME AMOUNT"), self.timeAmt),
            (("STEP"), self.isStep),
            (("STEP NUMBER"), self.stepNo),
            (("CHANCE"), self.isChance),
            (("CHANCE COUNT"), self.chanceCount),
            (("REBUY CHIPS"), self.rebuyChips),
            (("ADDON CHIPS"), self.addOnChips),
            (("REBUY COST"), self.rebuyCost),
            (("ADDON COST"), self.addOnCost),
            (("TOTAL REBUYS"), self.totalRebuyCount),
            (("TOTAL ADDONS"), self.totalAddOnCount),
            (("KO BOUNTY"), self.koBounty),
            (("SNG"), self.isSng),
            (("SATELLITE"), self.isSatellite),
            (("DOUBLE OR NOTHING"), self.isDoubleOrNothing),
            (("CASH OUT"), self.isCashOut),
            (("ON DEMAND"), self.isOnDemand),
            (("FLIGHTED"), self.isFlighted),
            (("GUARANTEE"), self.isGuarantee),
            (("GUARANTEE AMOUNT"), self.guaranteeAmt),
            (("LOTTERY"), self.isLottery),
            (("TOURNEY MULTIPLIER"), self.tourneyMultiplier),
            (("ADDED"), self.added),
            (("ADDED CURRENCY"), self.addedCurrency),
            (("COMMENT"), self.comment),
            (("COMMENT TIMESTAMP"), self.commentTs),
        )

        structs = (
            (("PLAYER IDS"), self.playerIds),
            (("PLAYERS"), self.players),
            (("TOURNEYS PLAYERS IDS"), self.tourneysPlayersIds),
            (("RANKS"), self.ranks),
            (("WINNINGS"), self.winnings),
            (("WINNINGS CURRENCY"), self.winningsCurrency),
            (("COUNT REBUYS"), self.rebuyCounts),
            (("COUNT ADDONS"), self.addOnCounts),
            (("COUNT KO"), self.koCounts),
            (("BOUNTY MONEY"), self.koWinnings),
        )
        str = ""
        for name, var in vars:
            str = str + f"\n{name} = " + pprint.pformat(var)

        for name, struct in structs:
            str = str + f"\n{name} =\n" + pprint.pformat(struct, 4)
        return str

    # end def __str__

    def getSplitRe(self, head: str) -> re.Pattern[str] | None:
        return None

    """Function to return a re object to split the summary text into separate tourneys, based on head of file"""

    def parseSummary(self) -> None:
        pass

    """should fill the class variables with the parsed information"""

    def getSummaryText(self):
        return self.summaryText

    @staticmethod
    def clearMoneyString(money):
        """Renders 'numbers' like '1 200' and '2,000'."""
        money = money.replace("&euro;", "").strip("€$ ")
        return HandHistoryConverter.clearMoneyString(money)

    def insertOrUpdate(self, printtest=False):
        # First : check all needed info is filled in the object, especially for the initial select

        # Notes on DB Insert
        # Some identified issues for tourneys already in the DB (which occurs when the HH file is parsed and inserted before the Summary)
        # Be careful on updates that could make the HH import not match the tourney inserted from a previous summary import !!
        # BuyIn/Fee can be at 0/0 => match may not be easy
        # Only one existinf Tourney entry for Matrix Tourneys, but multiple Summary files
        # Starttime may not match the one in the Summary file : HH = time of the first Hand / could be slighltly different from the one in the summary file
        # Note: If the TourneyNo could be a unique id .... this would really be a relief to deal with matrix matches ==> Ask on the IRC / Ask Fulltilt ??
        self.db.set_printdata(printtest)
        if self.authoritative_entry_counts:
            self.db.validateSummaryEntryCounts(self)

        self.playerIds = self.db.getSqlPlayerIDs(
            self.players.keys(),
            self.siteId,
            self.hero,
        )
        # for player in self.players:
        #    id=self.db.get_player_id(self.config, self.siteName, player)
        #    if not id:
        #        id=self.db.insertPlayer(unicode(player), self.siteId)
        #    self.playerIds.update({player:id})

        # print "TS.insert players",self.players,"playerIds",self.playerIds

        # print "TS.self before starting insert",self
        self.tourneyTypeId = self.db.createOrUpdateTourneyType(self)
        self.tourneyId = self.db.createOrUpdateTourney(self)
        self.db.createOrUpdateTourneysPlayers(self)
        self.db.commit()

        log.debug("Tourney Insert/Update done")

        # TO DO : Return what has been done (tourney created, updated, nothing)
        # ?? stored = 1 if tourney is fully created / duplicates = 1, if everything was already here and correct / partial=1 if some things were already here (between tourney, tourneysPlayers and handsPlayers)
        # if so, prototypes may need changes to know what has been done or make some kind of dict in Tourney object that could be updated during the insert process to store that information
        stored = 0
        duplicates = 0
        partial = 0
        errors = 0
        ttime = 0
        return (stored, duplicates, partial, errors, ttime)

    def addPlayer(
        self,
        rank,
        name,
        winnings,
        winningsCurrency,
        rebuyCount,
        addOnCount,
        koCount,
        entryId=None,
        koWinnings=None,
    ) -> None:
        """Adds a player to the tourney, and initialises data structures indexed by player.
        rank        (int) indicating the finishing rank (can be -1 if unknown)
        name        (string) player name
        winnings    (int) the money the player ended the tourney with (can be 0, or -1 if unknown).
        """
        log.debug(f"addPlayer: rank:{rank} - name : '{name}' - Winnings ({winnings})")
        # setdefault: some callers build a summary without __init__ (#447 added the field).
        ko_winnings = self.__dict__.setdefault("koWinnings", {})
        if self.players.get(name) is not None:
            if entryId is None:
                entries = self.players[name][-1]
                self.players[name].append(entries + 1)
            elif entryId in self.players[name]:
                return
            else:
                self.players[name].append(entryId)
            if rank is not None:
                self.ranks[name].append(rank)
                self.winnings[name].append(winnings)
                self.winningsCurrency[name].append(winningsCurrency)
            else:
                self.ranks[name].append(None)
                self.winnings[name].append(winnings)
                self.winningsCurrency[name].append(winningsCurrency)
            self.rebuyCounts[name].append(None)
            self.addOnCounts[name].append(None)
            self.koCounts[name].append(None)
            ko_winnings.setdefault(name, []).append(koWinnings)
        else:
            self.players[name] = [entryId if entryId is not None else 1]
            if rank is not None:
                self.ranks.update({name: [rank]})
                self.winnings.update({name: [winnings]})
                self.winningsCurrency.update({name: [winningsCurrency]})
            else:
                self.ranks.update({name: [None]})
                self.winnings.update({name: [winnings]})
                self.winningsCurrency.update({name: [winningsCurrency]})
            self.rebuyCounts.update({name: [rebuyCount]})
            self.addOnCounts.update({name: [addOnCount]})
            self.koCounts.update({name: [koCount]})
            ko_winnings[name] = [koWinnings]

    # end def addPlayer

    def writeSummary(self, fh=sys.__stdout__) -> None:
        log.warning("writeSummary method needs to be overridden")
        fh.write("Override me\n")

    def printSummary(self) -> None:
        self.writeSummary(sys.stdout)

    @staticmethod
    def summaries_from_excel(filenameXLS, tourNoField):
        wb = xlrd.open_workbook(filenameXLS)
        sh = wb.sheet_by_index(0)
        summaryTexts: list[list[dict[str, Any]]] = []
        rows: list[list[str]] = []
        header: Any = None
        keys: list[str] | None = None
        entries: dict[str, list[dict[str, Any]]] = {}
        for rownum in range(sh.nrows):
            if rownum == 0:
                header = sh.row_values(rownum)[0]
            elif tourNoField in sh.row_values(rownum):
                keys = [str(c) for c in sh.row_values(rownum)]
            elif keys is not None:
                rows.append([str(c) for c in sh.row_values(rownum)])
        if keys is None:
            return summaryTexts
        for row in rows:
            data = dict(zip(keys, row, strict=False))
            data["header"] = header
            # The tournament-id column name varies by export; skip the sheet
            # gracefully instead of raising KeyError when it is absent.
            tour_no = data.get(tourNoField)
            if tour_no and len(tour_no) > 0:
                if entries.get(tour_no) is None:
                    entries[tour_no] = []
                entries[tour_no].append(data)
        for item in entries.values():  # itervalues() was Python 2 only
            summaryTexts.append(item)
        return summaryTexts

    @staticmethod
    def readFile(self, filename):
        # A UTF-16 byte-order mark is unambiguous, so honour it directly. Otherwise
        # cp1252/utf-16 in the codepage list can mis-decode the file (utf-16 turns
        # even-length ASCII into mojibake, cp1252 swallows utf-16 bytes as garbage).
        try:
            with open(filename, "rb") as in_fh:
                raw_data = in_fh.read()
        except OSError as e:
            log.exception(f"TS.readFile: '{filename}' : '{e}'")
            return None

        if raw_data[:2] in (b"\xff\xfe", b"\xfe\xff"):
            return _normalise_line_endings(raw_data.decode("utf-16", errors="ignore"))

        for kodec in self.codepage:
            try:
                return _normalise_line_endings(raw_data.decode(kodec))
            except (UnicodeDecodeError, UnicodeError) as e:
                log.warning(f"TS.readFile: '{filename}' : '{e}'")

        return None
