#!/usr/bin/env python
from __future__ import annotations

# Copyright 2008-2011 Carl Gherardi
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
#
import codecs
import contextlib
import datetime
import os
import os.path
import re
import sqlite3
import sys
import time
import xml.parsers.expat
from abc import ABC, abstractmethod
from collections.abc import Callable
from decimal import Decimal, InvalidOperation
from pathlib import Path

import defusedxml.ElementTree
import pytz
from defusedxml.common import DefusedXmlException
from pytz import timezone

from fpdb_3_legacy import Hand, parser_contract
from fpdb_3_legacy.Exceptions import (
    FpdbHandPartial,
    FpdbHandSkipped,
    FpdbParseError,
    FpdbSummaryNotFound,  # noqa: F401 - re-exported for the summary parsers
)
from fpdb_3_legacy.ImprovedErrorHandler import get_improved_error_handler
from fpdb_3_legacy.loggingFpdb import get_logger
from fpdb_3_legacy.parse_logging import private_parse_logging, scoped_private_hand_parse

# import L10n
# _ = L10n.get_translation()


# logging has been set up in fpdb.py or HUD_main.py, use their settings:
log = get_logger("hand_history_converter")

HHC_SITE_ID_ERRORS = (AttributeError, KeyError, TypeError, ValueError)
# A hand history is whatever the poker room wrote, so the XML ones are the
# least trusted input fpdb reads. DefusedXmlException covers the files
# defusedxml refuses outright; it is a ValueError, not an ExpatError.
HHC_XML_PARSE_ERRORS = (
    OSError,
    TypeError,
    xml.parsers.expat.ExpatError,
    defusedxml.ElementTree.ParseError,
    DefusedXmlException,
)

SQLITE_MAGIC = b"SQLite format 3\x00"
# The Microgaming text export separates its hands with this line, so rebuilding
# it lets the existing parser read the database form unchanged.
MICROGAMING_HAND_SEPARATOR = "----PRIMA.DAT----"


def _stakes_as_decimal(value) -> Decimal | None:
    """Convert a gametype stake value to Decimal; None when absent or unparseable.

    Used by the blind-post stakes derivation to cross-check posts against the
    gametype level: a missing or unparseable value means there is no reference
    to establish the full blind reliably.
    """
    if value is None:
        return None
    try:
        return Decimal(str(value))
    except InvalidOperation:
        return None


def unpack_sqlite_hand_history(in_path: str, raw_data: bytes) -> str | None:
    """Return the hand histories stored inside a SQLite hand-history file.

    The Microgaming client keeps its history in ``GameHistory.dat``, a SQLite
    database whose ``HandHistory.XMLDump`` column holds exactly the ``<Game>``
    XML of its text export. fpdb only reads text, so the file was rejected whole
    ("Unable to read file with any codec in list") even though the parser
    understands every hand in it.

    Returns None for anything that is not such a database, so every text history
    takes the normal path.
    """
    if not raw_data.startswith(SQLITE_MAGIC):
        return None
    try:
        uri = f"{Path(in_path).absolute().as_uri()}?mode=ro"
        with contextlib.closing(sqlite3.connect(uri, uri=True)) as connection:
            dumps = [row[0] for row in connection.execute("SELECT XMLDump FROM HandHistory ORDER BY HandDate")]
    except sqlite3.Error as exc:
        log.debug("Not a hand-history database (%s): %s", in_path, exc)
        return None
    texts = [dump for dump in dumps if dump]
    if not texts:
        log.debug("Hand-history database %s holds no hand", in_path)
        return None
    log.info("Read %d hands out of the hand-history database %s", len(texts), in_path)
    return "".join(f"{MICROGAMING_HAND_SEPARATOR}\n{text}\n" for text in texts)


class HandHistoryConverter(ABC):
    READ_CHUNK_SIZE = 10000  # bytes to read at a time from file in tail mode

    # filetype can be "text" or "xml"
    # so far always "text"
    # subclass HHC_xml for xml parsing
    filetype = "text"

    # codepage indicates the encoding of the text file.
    # cp1252 is a safe default
    # "utf_8" is more likely if there are funny characters
    codepage: str | tuple[str, ...] = "cp1252"

    re_tzOffset = re.compile(r"^\w+[+-]\d{4}$")
    _re_stars_archive = re.compile(r"^Hand #\d+", re.MULTILINE)
    _re_ftp_archive = re.compile(r"\*{20}\s#\s\d+\s\*{20,25}\s+", re.MULTILINE)
    copyGameHeader = False
    summaryInFile = False

    # maybe archive params should be one archive param, then call method in specific converter.   if archive:  convert_archive()
    def __init__(
        self,
        config,
        in_path="-",
        out_path="-",
        index=0,
        autostart=True,
        starsArchive=False,
        ftpArchive=False,
        sitename=None,
        error_handler=None,
        seat_observer=None,
        source_declaration=None,
    ) -> None:
        """\
in_path   (default '-' = sys.stdin)
        out_path  (default '-' = sys.stdout).
        """
        self.config = config
        self.import_parameters = self.config.get_import_parameters()
        if sitename is None:
            self.sitename = getattr(self, "sitename", "PokerStars")
        else:
            self.sitename = sitename
        if getattr(error_handler, "redact_diagnostics", False):
            log.info("HandHistory init - private parse")
        else:
            log.info(
                f"HandHistory init - {self.sitename} site, {self.__class__} subclass, in_path '{in_path}'; out_path '{out_path}'",
            )  # should use self.filter, not self.sitename

        self.index = index
        self.starsArchive = starsArchive
        self.ftpArchive = ftpArchive

        self.in_path = in_path
        self.base_name = self.getBasename()
        self.out_path = out_path
        self.kodec: str | None = None
        self.obs = ""
        self.whole_file = ""

        # Ensure site_id is initialized from the class variable or a default
        self.site_id = getattr(self, "site_id", getattr(self, "siteId", None))
        if self.site_id is None and self.sitename:
            try:
                self.site_id = self.config.get_site_id(self.sitename)
            except HHC_SITE_ID_ERRORS:
                self.site_id = None
        self._initial_site_identity = (self.sitename, self.site_id)
        self.source_declaration = source_declaration
        self.provenance_counts: dict[str, int] = {}

        self.processedHands: list[object] = []
        self.numHands = 0
        self.numErrors = 0
        self.numPartial = 0
        self.parsing_issues: list[str] = []
        self.failed_hand_callback: Callable[..., None] | None = None
        self.cooperative_checkpoint: Callable[[], None] | None = None
        self.isCarraige = False
        self.autoPop = False

        # Initialize improved error handler
        self.error_handler = error_handler if error_handler is not None else get_improved_error_handler()
        self.seat_observer = seat_observer

        # Tourney object used to store TourneyInfo when called to deal with a Summary file
        self.tourney = None

        if in_path == "-":
            self.in_fh = sys.stdin
        self.out_fh = get_out_fh(out_path, self.import_parameters)

        self.compiledPlayers: set[str] = set()
        self.maxseats = 0

        self.parsedObjectType = (
            "HH"  # default behaviour : parsing HH files, can be "Summary" if the parsing encounters a Summary File
        )

        if autostart:
            self.start()

    @property
    def siteId(self) -> int | None:
        """Backward compatibility property for siteId access."""
        return getattr(self, "site_id", None)

    def __str__(self) -> str:
        return """
HandHistoryConverter: '{sitename}'
    filetype    '{filetype}'
    in_path     '{in_path}'
    out_path    '{out_path}'
    """.format(**locals())

    def start(self) -> None:
        """Process a hand at a time from the input specified by in_path."""
        if getattr(getattr(self, "error_handler", None), "redact_diagnostics", False):
            with private_parse_logging():
                return self._start()
        return self._start()

    def _start(self) -> None:
        """Parse the input using the selected error handler."""
        starttime = time.time()
        if not self.sanityCheck():
            log.warning("Failed sanity check")
            return

        self.numHands = 0
        self.numPartial = 0
        self.numSkipped = 0
        self.numErrors = 0
        lastParsed = None
        handsList = self.allHandsAsList()
        if not getattr(getattr(self, "error_handler", None), "redact_diagnostics", False):
            log.debug(f"Hands list is: {handsList}")
        log.info(f"Parsing {len(handsList)} hands")
        # Determine if we're dealing with a HH file or a Summary file
        # quick fix : empty files make the handsList[0] fail ==> If empty file, go on with HH parsing
        if not handsList or self.isSummary(handsList[0]) is False:
            self.parsedObjectType = "HH"
            last_error_info = None
            for hand_index, hand_text in enumerate(handsList, start=1):
                provenance_before_hand = self.provenance_counts.copy()
                try:
                    hand = self.processHand(hand_text)
                    decision = getattr(hand, "source_provenance", None)
                    # Some converters record decisions during dispatch. Count
                    # other adapters here without counting those twice.
                    if decision is not None and self.provenance_counts == provenance_before_hand:
                        reason = decision.reason.value
                        self.provenance_counts[reason] = self.provenance_counts.get(reason, 0) + 1
                    self.processedHands.append(hand)
                    lastParsed = "stored"
                except FpdbHandPartial as e:
                    self.numPartial += 1
                    lastParsed = "partial"
                    last_error_info = self.error_handler.record_error(
                        self.in_path,
                        "partial",
                        str(e),
                        hand_text,
                    )
                    self._capture_failed_hand(hand_index, hand_text, "partial", str(e), e)
                    if getattr(getattr(self, "error_handler", None), "redact_diagnostics", False):
                        self.parsing_issues.append(f"[PARTIAL] Hand {hand_index}")
                    else:
                        self.parsing_issues.append(f"[PARTIAL] Hand starting with '{hand_text[:30]}...': {e}")
                        log.info(f"partial {e}")
                except FpdbHandSkipped:
                    self.numSkipped += 1
                    lastParsed = "skipped"
                except FpdbParseError as e:
                    self.numErrors += 1
                    lastParsed = "error"
                    last_error_info = self.error_handler.record_error(
                        self.in_path,
                        "error",
                        str(e),
                        hand_text,
                    )
                    self._capture_failed_hand(hand_index, hand_text, "error", str(e), e)
                    if getattr(getattr(self, "error_handler", None), "redact_diagnostics", False):
                        self.parsing_issues.append(f"[ERROR] Hand {hand_index}")
                    else:
                        self.parsing_issues.append(f"[ERROR] Hand starting with '{hand_text[:30]}...': {e}")
                        log.exception(f"FpdbParseError for file '{self.in_path}'")

                # Parsing a whole file happens before the importer's database
                # transaction. Let background importers yield only after a
                # complete hand has been parsed, keeping hand order and resume
                # offsets intact while interactive reads get a chance to run.
                if self.cooperative_checkpoint is not None:
                    self.cooperative_checkpoint()

            # Improved error handling - only reset file position when truly necessary
            if lastParsed in ("partial", "error") and self.autoPop:
                # Use improved error handler to decide whether to reset file position
                should_reset = False
                if last_error_info is not None:
                    should_reset = self.error_handler.should_reset_file_position(self.in_path, last_error_info)

                if should_reset:
                    self.provenance_counts = provenance_before_hand
                    self.index -= len(handsList[-1])
                    if self.isCarraige:
                        self.index -= handsList[-1].count("\n")
                    handsList.pop()
                    if lastParsed == "partial":
                        self.numPartial -= 1
                    else:
                        self.numErrors -= 1
                    log.info("Removing problematic hand & resetting index to retry later (temporary/recoverable error)")
                else:
                    log.info(f"Keeping file position despite {lastParsed} error - skipping as permanent error")
            self.numHands = len(handsList)
            endtime = time.time()
            log.info(
                f"Read {self.numHands} hands ({self.numErrors + self.numPartial} failed) in {endtime - starttime:.3f} seconds",
            )
        else:
            self.parsedObjectType = "Summary"
            summaryParsingStatus = self.readSummaryInfo(handsList)
            endtime = time.time()
            if summaryParsingStatus:
                log.info(
                    f"Summary file '{self.in_path}' correctly parsed (took {endtime - starttime:.3f} seconds)",
                )
            else:
                log.warning(
                    f"Error converting summary file '{self.in_path}' (took {endtime - starttime:.3f} seconds)",
                )

    def _capture_failed_hand(
        self, hand_index: int, hand_text: str, failure_type: str, message: str, error: Exception
    ) -> None:
        """Publish the complete failed hand only when an importer requested capture."""
        if getattr(getattr(self, "error_handler", None), "redact_diagnostics", False):
            return
        callback = self.failed_hand_callback
        if callback is None:
            return
        shared_header = self.failed_hand_shared_header(hand_text)
        hand_identifier = getattr(error, "handid", None)
        try:
            callback(
                hand_index=hand_index,
                failure_type=failure_type,
                message=message,
                raw_text=hand_text,
                shared_header=shared_header,
                hand_identifier=str(hand_identifier) if hand_identifier else None,
            )
        except Exception:  # noqa: BLE001 - debug capture must never interfere with importing
            log.exception("Could not capture a failed hand for Parser Debugger replay")

    def failed_hand_shared_header(self, hand_text: str) -> str:  # noqa: ARG002 - used by overrides
        """The file text a failed hand needs before it to be parsed again on its own.

        Converters that copy a shared game header into every hand
        (``copyGameHeader``) need that header. Others need nothing, unless
        they override this (iPoker keeps the game type in the session header).
        """
        if not (self.copyGameHeader and self.whole_file):
            return ""
        split_hands_re = getattr(self, "re_split_hands", getattr(self, "re_SplitHands", None))
        if split_hands_re is None:
            return ""
        return re.split(split_hands_re, self.whole_file, maxsplit=1)[0].strip()

    def setAutoPop(self, value) -> None:
        self.autoPop = value

    def allHandsAsList(self) -> list[str]:
        """Return the hand-text snapshot from ``in_path``.

        The list and ``whole_file`` are intentionally retained together:
        converters with session-level headers derive game/tournament metadata
        from the complete source, and room-specific overrides post-process the
        complete split. Incremental auto-import still limits work through
        ``index`` by exposing only newly appended text in ``obs``.
        """
        self.readFile()
        lenobs = len(self.obs)
        self.obs = self.obs.rstrip()
        self.index -= lenobs - len(self.obs)
        # Strip leading whitespace plus a stray BOM (﻿) or NUL (\x00) byte:
        # some exports (PartyPoker, Microgaming) prefix the file with one, which
        # str.lstrip() leaves in place and which then corrupts identification of
        # the first hand chunk ("could not identify as a <site> hand").
        self.obs = self.obs.lstrip("﻿\x00 \t\r\n\f\v")
        lenobs = len(self.obs)
        self.obs = self.obs.replace("\r\n", "\n").replace("\xa0", " ")
        if lenobs != len(self.obs):
            self.isCarraige = True
        # maybe archive params should be one archive param, then call method in specific converter?
        # if self.archive:
        #     self.obs = self.convert_archive(self.obs)
        if self.starsArchive is True:
            self.obs = self._re_stars_archive.sub("", self.obs)

        if self.ftpArchive is True:
            # Remove  ******************** # 1 *************************
            self.obs = self._re_ftp_archive.sub("", self.obs)

        if self.obs is None or self.obs == "":
            log.info(f"Read no hands from file: '{self.in_path}'")
            return []
        split_hands_re = getattr(self, "re_split_hands", getattr(self, "re_SplitHands", None))
        if split_hands_re is None:
            msg = f"No hand splitter configured for {self.sitename}"
            raise FpdbParseError(msg)
        handlist = re.split(split_hands_re, self.obs)
        # When re_SplitHands matches at the very start of the file (e.g. the
        # Microgaming/Prima "----PRIMA.DAT----" marker leads the first hand),
        # re.split yields an empty leading element. It carries no hand and would
        # otherwise be flagged as a spurious "could not identify" partial, so drop it.
        while handlist and handlist[0].strip("﻿\x00 \t\r\n\f\v") == "":
            handlist.pop(0)
        # Some HH formats leave dangling text after the split
        # ie. </game> (split) </session>EOL
        # Remove this dangler if less than 50 characters and warn in the log
        if handlist and len(handlist[-1]) <= 50:
            # Rewind the separator before the dangler too, so the index stops
            # where the last hand ends. A splitter that consumes a closing tag
            # (iPoker's </game>, Boss's </HISTORY>) would otherwise leave the
            # index that many characters past it, and the auto-import rewind of
            # an unfinished last hand (start()) would resume inside that hand,
            # cutting "<game gam" off its first line: it was never identified.
            dangler = handlist.pop()
            rewound = dangler
            separators = list(re.finditer(split_hands_re, self.obs))
            if separators and separators[-1].end() == len(self.obs) - len(dangler):
                rewound = separators[-1].group(0) + dangler
            self.index -= len(rewound)
            if self.isCarraige:
                self.index -= rewound.count("\n")
            log.info("Removing text < 50 characters & resetting index")
        return handlist

    def parseHeader(self, handText: str, whole_file: str) -> dict[str, object] | None:
        """Parse a shared game header for converters that enable ``copyGameHeader``."""
        raise NotImplementedError

    def raise_summary_partial(self, hand: Hand.Hand, marker: str) -> None:
        """Reject a hand whose summary sections do not number exactly one.

        Two unrelated situations land here, and reporting both as "not cleanly
        split into pre and post Summary" made either look like a parser bug. A
        hand with no summary is simply unfinished: clients write a hand as it is
        dealt, so the last one in a file is routinely still in progress, and a
        client also stops mid-hand when the hero leaves the table. Auto-import
        rewinds and retries, which picks the hand up once the rest is written.
        Several summaries in one hand, on the other hand, is malformed.

        Args:
            hand: the hand being read; its handid is used when already parsed.
            marker: the summary marker this site writes, quoted back to the user.
        """
        count = hand.handText.count(marker)
        # readHandInfo() runs this check before the id is parsed, leaving it at 0.
        handid = getattr(hand, "handid", 0) or "?"
        if count == 0:
            msg = f"Hand {handid} is unfinished: no '{marker}' section, the hand has no result yet."
        else:
            msg = f"Hand {handid} is malformed: {count} '{marker}' sections, expected one."
        raise FpdbHandPartial(msg)

    @scoped_private_hand_parse
    def processHand(self, handText):
        if self.isPartial(handText):
            msg = f"Could not identify as a {self.sitename} hand"
            raise FpdbHandPartial(msg)

        if self.copyGameHeader:
            gametype = self.parseHeader(
                handText,
                self.whole_file.replace("\r\n", "\n").replace("\xa0", " "),
            )
        else:
            gametype = self.determineGameType(handText)

        hand: Hand.Hand | None = None
        game_details = None

        if gametype is None:
            preview = "\n".join(handText.splitlines()[:5])
            log.error("%s could not determine a game type. Hand text preview:\n%s", self.sitename, preview)
            msg = f"Could not determine game type for {self.sitename} hand"
            raise FpdbParseError(msg)
        else:
            log.debug("game type %s", gametype)
            log.debug("gametypecategory %s", gametype["category"])
            if gametype["category"] in self.import_parameters["importFilters"]:
                msg = "Skipped {} hand".format(gametype["type"])
                raise FpdbHandSkipped(msg)

            # Ensure game type has all necessary attributes
            gametype.setdefault("mix", "none")
            gametype.setdefault("ante", 0)
            gametype.setdefault("buyinType", "regular")
            gametype.setdefault("fast", False)
            gametype.setdefault("newToGame", False)
            gametype.setdefault("homeGame", False)
            gametype.setdefault("split", False)
            gametype.setdefault("currency", "USD")

            type = gametype["type"]
            base = gametype["base"]
            limit = gametype["limitType"]
            game_details = [type, base, limit]

        if gametype is not None and game_details in self.readSupportedGames():
            if gametype["base"] == "hold":
                hand = Hand.HoldemOmahaHand(
                    self.config,
                    self,
                    self.sitename,
                    gametype,
                    handText,
                )
            elif gametype["base"] == "stud":
                hand = Hand.StudHand(
                    self.config,
                    self,
                    self.sitename,
                    gametype,
                    handText,
                )
            elif gametype["base"] == "draw":
                hand = Hand.DrawHand(
                    self.config,
                    self,
                    self.sitename,
                    gametype,
                    handText,
                )
        else:
            log.error(f"{self.sitename} Unsupported game type: {gametype or 'unmatched'}")
            raise FpdbParseError

        if hand:
            # Adapters with a source contract replace this decision after
            # parsing. A grammar match alone cannot establish native origin.
            if getattr(hand, "source_provenance", None) is None:
                from fpdb_3_legacy.hand_provenance import resolve_provenance

                hand.source_provenance = resolve_provenance(
                    text_format=self.__class__.__name__, compatible_room=self.sitename,
                )
            self._warn_if_hand_missing_expected_data(hand)
            # hand.writeHand(self.out_fh)
            return hand
        # Log the first few lines of handText to help with debugging
        preview = "\n".join(handText.split("\n")[:5])  # First 5 lines
        log.error(f"{self.sitename} Unsupported game type: {gametype}")
        log.error(f"Hand text preview:\n{preview}")
        msg = f"Unsupported game type: {gametype}"
        raise FpdbParseError(msg)

    def isPartial(self, handText) -> bool:
        count = 0
        identify_re = getattr(self, "re_identify", getattr(self, "re_Identify", None))
        if identify_re is None:
            msg = f"{self.sitename} parser has no hand-identification regex"
            raise FpdbParseError(msg)
        for _m in identify_re.finditer(handText):
            count += 1
        return count != 1

    def _derive_stakes_from_blind_posts(self, hand) -> None:
        """Derive ``hand.sb``/``hand.bb`` from the hand's own blind-post actions (#1299).

        Some converters (PokerTracker, iPoker) parse small/big blind posts into
        the hand's actions but never copy the amounts into ``hand.sb``/``hand.bb``,
        so the exported game line carries no stakes parenthetical (post-#1301
        rendering) even though the amounts are on file. When BOTH posts are
        present, derive both amounts from them; when either post is missing,
        derive nothing rather than inventing a value (those hands keep the
        honest no-parenthetical rendering). Only attributes that are currently
        ``None`` are filled -- existing values are never overwritten, so hands
        that parsed with stakes keep byte-identical output.

        Review follow-up: a blind post can be SHORT -- an all-in for less than
        the full blind -- and the action's all-in flag is not a reliable
        detector (parsers deduct blinds before antes, so a short post can carry
        allin=False; measured on hand 3616780470 of the PokerTracker SNG
        fixture). The gametype stakes are the codebase's level source of truth
        -- the parsers rebuild them from the big blind precisely because posts
        can be short (pinned by test_pokertracker_parser_debt.py's
        test_short_blind_post_does_not_become_the_level). Derive therefore only
        when the posts AGREE with the gametype stakes; on conflict (or when the
        gametype stakes are absent/unparseable, leaving no reference to
        establish the full blind reliably) retain the missing-stakes
        representation rather than publishing a partial post as the level.
        Measured on the parser corpus: of the 266 both-posts hands with unset
        sb/bb, 9 conflict (all short posts, the gametype carrying the real
        level) and keep missing-stakes; 257 derive.

        Called by the converters that opt in, after ``processHand`` returns,
        i.e. after the hand is fully parsed: parsing behavior is unchanged.
        """
        if hand.sb is not None and hand.bb is not None:
            return
        posts = {}
        for action in hand.actions.get("BLINDSANTES", []):
            player, blindtype, amount = action[0], action[1], action[2]
            if player is not None and blindtype in ("small blind", "big blind"):
                posts[blindtype] = amount
        if "small blind" not in posts or "big blind" not in posts:
            return
        gametype_sb = _stakes_as_decimal(hand.gametype.get("sb"))
        gametype_bb = _stakes_as_decimal(hand.gametype.get("bb"))
        if gametype_sb is None or gametype_bb is None:
            return
        if posts["small blind"] != gametype_sb or posts["big blind"] != gametype_bb:
            return
        if hand.sb is None:
            hand.sb = posts["small blind"]
        if hand.bb is None:
            hand.bb = posts["big blind"]

    # These functions are parse actions that may be overridden by the inheriting class
    # This function should return a list of lists looking like:
    # return [["ring", "hold", "nl"], ["tour", "hold", "nl"]]
    # Showing all supported games limits and types

    @abstractmethod
    def readSupportedGames(self):
        """This method must be implemented by subclasses to define supported games."""

    @abstractmethod
    def determineGameType(self, handText):
        """This method must be implemented by subclasses to define game type determination logic."""

    """return dict with keys/values:
    'type'       in ('ring', 'tour')
    'limitType'  in ('nl', 'cn', 'pl', 'cp', 'fl')
    'base'       in ('hold', 'stud', 'draw')
    'category'   in ('holdem', 'omahahi', omahahilo', 'fusion', 'razz', 'studhi', 'studhilo', 'fivedraw', '27_1draw', '27_3draw', 'badugi')
    'hilo'       in ('h','l','s')
    'mix'        in (site specific, or 'none')
    'smallBlind' int?
    'bigBlind'   int?
    'smallBet'
    'bigBet'
    'currency'  in ('USD', 'EUR', 'T$', <countrycode>)
or None if we fail to get the info """

    @abstractmethod
    def readHandInfo(self, hand):
        """Populate the hand metadata.

        Accepted hands require ``handid``, ``startTime`` and ``tablename``;
        tournament hands additionally require ``tourNo``. Button position,
        seat count, mixed-game name and tournament financial metadata are
        optional when the source history does not expose them.
        """

    """Read and set information about the hand being dealt, and set the correct
    variables in the Hand object 'hand

    * hand.startTime - a datetime object
    * hand.handid - The site identified for the hand - a string.
    * hand.tablename
    * hand.buttonpos
    * hand.maxseats
    * hand.mixed

    Tournament fields:

    * hand.tourNo - The site identified tournament id as appropriate - a string.
    * hand.buyin
    * hand.fee
    * hand.buyinCurrency
    * hand.koBounty
    * hand.isKO
    * hand.level
    """

    @abstractmethod
    def readPlayerStacks(self, hand):
        """Add every parsed seat through ``hand.addPlayer``.

        Seat number, player name and numeric stack are required for each
        player. A zero stack is valid; sitting-out state is optional. A
        non-cancelled hand is expected to contain at least two players.
        """

    """This function is for identifying players at the table, and to pass the
    information on to 'hand' via Hand.addPlayer(seat, name, chips)

    At the time of writing the reference function in the PS converter is:
        log.debug("readPlayerStacks")
        m = self.re_PlayerInfo.finditer(hand.handText)
        for a in m:
            hand.addPlayer(int(a.group('SEAT')), a.group('PNAME'), a.group('CASH'))

    Which is pretty simple because the hand history format is consistent. Other hh formats aren't so nice.

    This is the appropriate place to identify players that are sitting out and ignore them

    *** NOTE: You may find this is a more appropriate place to set hand.maxseats ***
    """

    @abstractmethod
    def compilePlayerRegexs(self, hand: object) -> None:
        pass

    """Compile dynamic regexes -- compile player dependent regexes.

    Depending on the ambiguity of lines you may need to match, and the complexity of
    player names - we found that we needed to recompile some regexes for player actions so that they actually contained the player names.

    eg.
    We need to match the ante line:
    <Player> antes $1.00

    But <Player> is actually named

    YesI antes $4000 - A perfectly legal playername

    Giving:

    YesI antes $4000 antes $1.00

    Which without care in your regexes most people would match 'YesI' and not 'YesI antes $4000'
    """

    # Needs to return a MatchObject with group names identifying the streets into the Hand object
    # so groups are called by street names 'PREFLOP', 'FLOP', 'STREET2' etc
    # blinds are done seperately
    @abstractmethod
    def markStreets(self, hand):
        pass

    """For dividing the handText into sections.

    The function requires you to pass a MatchObject with groups specifically labeled with
    the 'correct' street names.

    The Hand object will use the various matches for assigning actions to the correct streets.

    Flop Based Games:
    PREFLOP, FLOP, TURN, RIVER

    Draw Based Games:
    PREDEAL, DEAL, DRAWONE, DRAWTWO, DRAWTHREE

    Stud Based Games:
    ANTES, THIRD, FOURTH, FIFTH, SIXTH, SEVENTH

    The Stars HHC has a good reference implementation
    """

    # Needs to return a list in the format
    # ['player1name', 'player2name', ...] where player1name is the sb and player2name is bb,
    # addtional players are assumed to post a bb oop
    @abstractmethod
    def readBlinds(self, hand):
        pass

    """Function for reading the various blinds from the hand history.

    Pass any small blind to hand.addBlind(<name>, "small blind", <value>)
    - unless it is a single dead small blind then use:
        hand.addBlind(<name>, 'secondsb', <value>)
    Pass any big blind to hand.addBlind(<name>, "big blind", <value>)
    Pass any play posting both big and small blinds to hand.addBlind(<name>, 'both', <vale>)
    """

    @abstractmethod
    def readSTP(self, hand):
        pass

    @abstractmethod
    def readAntes(self, hand):
        pass

    """Function for reading the antes from the hand history and passing the hand.addAnte"""

    @abstractmethod
    def readBringIn(self, hand):
        pass

    @abstractmethod
    def readButton(self, hand):
        pass

    @abstractmethod
    def readHoleCards(self, hand):
        pass

    @abstractmethod
    def readAction(self, hand, street):
        pass

    @abstractmethod
    def readCollectPot(self, hand):
        pass

    @abstractmethod
    def readShownCards(self, hand):
        pass

    @abstractmethod
    def readTourneyResults(self, hand):
        """This function is for future use in parsing tourney results directly from a hand."""

    # EDIT: readOther is depreciated
    # Some sites do odd stuff that doesn't fall in to the normal HH parsing.
    # e.g., FTP doesn't put mixed game info in the HH, but puts in in the
    # file name. Use readOther() to clean up those messes.
    # @abstractmethod
    # def readOther(self, hand):
    #     pass

    # Some sites don't report the rake. This will be called at the end of the hand after the pot total has been calculated
    # an inheriting class can calculate it for the specific site if need be.
    def getRake(self, hand) -> None:
        if hand.totalcollected is None:
            log.warning(
                f"totalcollected is None for hand ID {hand.handid}. Defaulting to 0.",
            )
            hand.totalcollected = Decimal("0.00")

        log.debug(f"Total pot amount: {hand.totalpot}")
        log.debug(f"Total collected amount: {hand.totalcollected}")
        if hand.totalcollected > hand.totalpot:
            log.debug("collected pot>total pot")
        if hand.rake is None:
            hand.rake = hand.totalpot - hand.totalcollected  #  * Decimal('0.05') # probably not quite right
        if self.site_id == 9 and hand.gametype["type"] == "tour":
            round = -5.0  # round up to 10
        elif hand.gametype["type"] == "tour":
            round = -1.0
        else:
            round = -0.01
        if self.site_id == 15 and hand.totalcollected > hand.totalpot:
            hand.rake = (hand.totalpot) // (10)
            log.debug(hand.rake)
        if hand.rake < 0 and (not hand.roundPenny or hand.rake < round) and not hand.cashedOut:
            if self.site_id == 28 and (
                (hand.rake + Decimal(str(hand.sb)) - (0 if hand.rakes.get("rake") is None else hand.rakes["rake"])) == 0
                or (
                    hand.rake
                    + Decimal(str(hand.sb))
                    + Decimal(str(hand.bb))
                    - (0 if hand.rakes.get("rake") is None else hand.rakes["rake"])
                )
                == 0
            ):
                log.error(
                    f"'{hand.handid}': Missed sb/bb - Amount collected ({hand.totalcollected}) is greater than the pot ({hand.totalpot})",
                )
            else:
                log.error(
                    f"'{hand.handid}': Amount collected ({hand.totalcollected}) is greater than the pot ({hand.totalpot})",
                )
                raise FpdbParseError
        elif (
            hand.totalpot > 0 and hand.totalpot / Decimal("4") < hand.rake and not hand.fastFold and not hand.cashedOut
        ):
            log.error(
                f"'{hand.handid}': Suspiciously high rake ({hand.rake}) > 25 pct of pot ({hand.totalpot})",
            )
            raise FpdbParseError

    def _warn_if_hand_missing_expected_data(self, hand) -> None:
        """Log non-fatal completeness warnings for hands that parsed cleanly.

        The rules are the generic parser contract's (:mod:`parser_contract`),
        shared with the Parser Debugger and the contract test (#903).
        """
        try:
            issues = parser_contract.completeness_issues(hand)
            if not issues:
                return

            hand_id = getattr(hand, "handid", "unknown")
            msg = (
                f"Parsed {self.sitename} hand {hand_id} without parser errors, "
                f"but expected data is missing: {', '.join(issues)}"
            )
            # The import summary sorts issues by their tag; the log line already
            # carries its level, so it must not repeat it (#869).
            if getattr(getattr(self, "error_handler", None), "redact_diagnostics", False):
                self.parsing_issues.append("[WARNING] Incomplete parsed hand")
            else:
                self.parsing_issues.append(f"[WARNING] {msg}")
                log.warning(msg)
        except Exception as exc:
            if getattr(getattr(self, "error_handler", None), "redact_diagnostics", False):
                log.warning("Unable to validate parsed hand completeness")
            else:
                log.warning("Unable to validate parsed hand completeness: %s", exc)

    @staticmethod
    def _is_walk(hand) -> bool:
        """Tell whether a hand ended on the blinds with a single winner (see :func:`parser_contract.is_walk`)."""
        return parser_contract.is_walk(hand)

    def sanityCheck(self):
        """Check we aren't going to do some stupid things."""
        sane = False
        # base_w = False

        # Make sure input and output files are different or we'll overwrite the source file
        if True:  # basically.. I don't know
            sane = True

        if self.in_path != "-" and self.out_path == self.in_path:
            log.debug("Output and input files are the same, check config.")
            sane = False

        return sane

    # Functions not necessary to implement in sub class
    def setFileType(self, filetype="text", codepage="utf8") -> None:
        self.filetype = filetype
        self.codepage = codepage

    # Import from string
    def setObs(self, text) -> None:
        self.obs = text
        self.whole_file = text

    def __listof(self, x):
        if isinstance(x, (list, tuple)):
            return x
        return [x]

    def readFile(self) -> bool | None:
        """Opens in_path according to self.codepage. Exceptions are handled elsewhere."""
        expected_digest = getattr(self, "expected_source_digest", None)
        if expected_digest is not None and self.filetype != "text":
            from fpdb_3_legacy.import_source_revision import SourceRevisionChanged

            raise SourceRevisionChanged("The previewed source must be a text history")
        if self.filetype == "text":
            try:
                if expected_digest is not None:
                    from fpdb_3_legacy.import_source_revision import SourceRevisionChanged, read_preview_source

                    try:
                        stamp, raw_data = read_preview_source(self.in_path)
                    except (OSError, ValueError, OverflowError) as exc:
                        raise SourceRevisionChanged("The selected file changed. Preview it again before importing.") from exc
                    if stamp[-1] != expected_digest:
                        raise SourceRevisionChanged("The selected file changed. Preview it again before importing.")
                else:
                    with open(self.in_path, "rb") as binary_file:
                        raw_data = binary_file.read()
            except OSError as e:
                log.error(f"Unable to open file {self.in_path}: {e}")
                self.obs = ""
                return False

            unpacked = unpack_sqlite_hand_history(self.in_path, raw_data)
            if unpacked is not None:
                self.whole_file = unpacked
                self.obs = self.whole_file[self.index :]
                self.index = len(self.whole_file)
                self.kodec = "utf-8"
                return True

            # A UTF-16 byte-order mark is unambiguous: decode it directly. Without
            # this, cp1252 (which accepts almost any byte) decodes the UTF-16 bytes
            # into garbage — null-separated characters — before utf-16 is reached,
            # and the hand fails to be recognised. errors="ignore" tolerates a stray
            # trailing byte (some exports drop the final NUL, giving an odd length).
            if raw_data[:2] in (b"\xff\xfe", b"\xfe\xff"):
                text = raw_data.decode("utf-16", errors="ignore").replace("\r\n", "\n")
                # Some of these utf-16 exports are double-spaced (a blank line after
                # every line, so hands are separated by four newlines). That breaks
                # blank-line hand splitters, so collapse the doubled newlines back to
                # single spacing when detected.
                if "\n\n\n\n" in text:
                    text = text.replace("\n\n", "\n")
                self.whole_file = text
                self.obs = self.whole_file[self.index :]
                self.index = len(self.whole_file)
                self.kodec = "utf-16"
                log.debug("File decoded as utf-16 (BOM detected)")
                return True

            for kodec in self.__listof(self.codepage):
                try:
                    # Decode using the current codec
                    self.whole_file = raw_data.decode(kodec, errors="strict")

                    self.obs = self.whole_file[self.index :]
                    self.index = len(self.whole_file)
                    self.kodec = kodec
                    log.debug(f"File successfully decoded using codec: {kodec}")
                    return True
                except (OSError, UnicodeDecodeError) as e:
                    log.warning(f"Failed to read file with codec {kodec}: {e}")
            log.error(f"Unable to read file with any codec in list! {self.in_path}")
            self.obs = ""
            return False

        if self.filetype == "xml":
            if hasattr(self, "in_path"):  # Ensure that the file path is available
                try:
                    doc = defusedxml.ElementTree.parse(self.in_path).getroot()
                    self.doc = doc
                    log.debug("XML file successfully parsed.")
                    return True
                except HHC_XML_PARSE_ERRORS as e:
                    log.exception(f"Error while parsing XML file: {e}")
                    return False
            else:
                log.error("No file path provided for XML filetype")
                return False

        elif self.filetype == "":
            return None
        return None

    def guessMaxSeats(self, hand):
        """Return a guess at maxseats when not specified in HH."""
        # if some other code prior to this has already set it, return it
        if not self.copyGameHeader and hand.gametype["type"] == "tour":
            return 10

        if self.maxseats > 1 and self.maxseats < 11:
            return self.maxseats

        mo = self.maxOccSeat(hand)

        if mo == 10:
            hand.gametype["maxSeats"] = 10
            return 10  # that was easy

        if hand.gametype["base"] == "stud" and mo <= 8:
            hand.gametype["maxSeats"] = 8
            return 8

        if hand.gametype["base"] == "draw" and mo <= 6:
            hand.gametype["maxSeats"] = 6
            return 6

        hand.gametype["maxSeats"] = 10
        return 10

    def maxOccSeat(self, hand):
        max = 0
        for player in hand.players:
            if int(player[0]) > max:
                max = int(player[0])
        return max

    def getStatus(self):
        return self.numErrors == 0 and self.numPartial == 0

    def getProcessedHands(self):
        return self.processedHands

    def getProcessedFile(self):
        return self.out_path

    def getLastCharacterRead(self):
        return self.index

    def isSummary(self, topline):
        return " Tournament Summary " in topline

    def getParsedObjectType(self):
        return self.parsedObjectType

    def getBasename(self):
        head, tail = os.path.split(self.in_path)
        base = tail or os.path.basename(head)
        return base.split(".")[0]

    # returns a status (True/False) indicating wether the parsing could be done correctly or not
    @abstractmethod
    def readSummaryInfo(self, summaryInfoList):
        pass

    def getTourney(self):
        return self.tourney

    @staticmethod
    def changeTimezone(time, givenTimezone, wantedTimezone):
        """Takes a givenTimezone in format AAA or AAA+HHMM where AAA is a standard timezone
        and +HHMM is an optional offset (+/-) in hours (HH) and minutes (MM)
        (See OnGameToFpdb.py for example use of the +HHMM part)
        Tries to convert the time parameter (with no timezone) from the givenTimezone to
        the wantedTimeZone (currently only allows "UTC").
        """
        # log.debug("raw time: " + str(time) + " given time zone: " + str(givenTimezone))
        # This routine expects a naive datetime; pytz.localize() raises on an
        # already-aware one. Some callers (e.g. WinningSummary) tag the time
        # UTC before calling, so drop the tzinfo and reinterpret the wall-clock
        # in givenTimezone, which is what the conversion below intends.
        if time.tzinfo is not None:
            time = time.replace(tzinfo=None)
        if wantedTimezone == "UTC":
            wantedTimezone = pytz.utc
        else:
            log.error(f"Unsupported target timezone: {givenTimezone}")
            raise FpdbParseError(("Unsupported target timezone: ") + givenTimezone)

        givenTZ = None
        if HandHistoryConverter.re_tzOffset.match(givenTimezone):
            offset = int(givenTimezone[-5:])
            givenTimezone = givenTimezone[0:-5]
            # log.debug("changeTimeZone: offset=" + str(offset))
        else:
            offset = 0

        if givenTimezone in ("ET", "EST", "EDT"):
            givenTZ = timezone("US/Eastern")
        elif givenTimezone in ("CET", "CEST", "MEZ", "MESZ", "HAEC"):
            # since CEST will only be used in summer time it's ok to treat it as identical to CET.
            givenTZ = timezone("Europe/Berlin")
            # Note: Daylight Saving Time is standardised across the EU so this should be fine
        elif givenTimezone in ("GT", "GMT"):  # GMT is always the same as UTC
            givenTZ = timezone("GMT")
            # GMT cannot be treated as WET because some HH's are explicitly
            # GMT+-delta so would be incorrect during the summertime
            # if substituted as WET+-delta
        elif givenTimezone == "BST":
            givenTZ = timezone("Europe/London")
        elif givenTimezone == "WET":  # WET is GMT with daylight saving delta
            givenTZ = timezone("WET")
        elif givenTimezone in ("HT", "HST", "HDT"):  # Hawaiian Standard Time
            givenTZ = timezone("US/Hawaii")
        elif givenTimezone == "AKT":  # Alaska Time
            givenTZ = timezone("US/Alaska")
        elif givenTimezone in ("PT", "PST", "PDT"):  # Pacific Time
            givenTZ = timezone("US/Pacific")
        elif givenTimezone in ("MT", "MST", "MDT"):  # Mountain Time
            givenTZ = timezone("US/Mountain")
        elif givenTimezone in ("CT", "CST", "CDT"):  # Central Time
            givenTZ = timezone("US/Central")
        elif givenTimezone == "AT":  # Atlantic Time
            givenTZ = timezone("Canada/Atlantic")
        elif givenTimezone == "NT":  # Newfoundland Time
            givenTZ = timezone("Canada/Newfoundland")
        elif givenTimezone == "ART":  # Argentinian Time
            givenTZ = timezone("America/Argentina/Buenos_Aires")
        elif givenTimezone in ("BRT", "BRST"):  # Brasilia Time
            givenTZ = timezone("America/Sao_Paulo")
        elif givenTimezone == "VET":
            givenTZ = timezone("America/Caracas")
        elif givenTimezone == "COT":
            givenTZ = timezone("America/Bogota")
        elif givenTimezone in ("EET", "EEST"):  # Eastern European Time
            givenTZ = timezone("Europe/Bucharest")
        elif givenTimezone in ("MSK", "MESZ", "MSKS", "MSD"):  # Moscow Standard Time
            givenTZ = timezone("Europe/Moscow")
        elif givenTimezone == "GST":
            givenTZ = timezone("Asia/Dubai")
        elif givenTimezone in ("YEKT", "YEKST"):
            givenTZ = timezone("Asia/Yekaterinburg")
        elif givenTimezone in ("KRAT", "KRAST"):
            givenTZ = timezone("Asia/Krasnoyarsk")
        elif givenTimezone == "IST":  # India Standard Time
            givenTZ = timezone("Asia/Kolkata")
        elif givenTimezone == "ICT":
            givenTZ = timezone("Asia/Bangkok")
        elif givenTimezone == "CCT":  # China Coast Time
            givenTZ = timezone("Australia/West")
        elif givenTimezone == "JST":  # Japan Standard Time
            givenTZ = timezone("Asia/Tokyo")
        elif givenTimezone in ("AWST", "AWT"):  # Australian Western Standard Time
            givenTZ = timezone("Australia/West")
        elif givenTimezone in ("ACST", "ACT"):  # Australian Central Standard Time
            givenTZ = timezone("Australia/Darwin")
        elif givenTimezone in ("AEST", "AET"):  # Australian Eastern Standard Time
            # Each State on the East Coast has different DSTs.
            # Melbournce is out because I don't like AFL, Queensland doesn't have DST
            # ACT is full of politicians and Tasmania will never notice.
            # Using Sydney.
            givenTZ = timezone("Australia/Sydney")
        elif givenTimezone in ("NZST", "NZT", "NZDT"):  # New Zealand Time
            givenTZ = timezone("Pacific/Auckland")
        elif givenTimezone == "UTC":  # Universal time co-ordinated
            givenTZ = pytz.UTC
        elif givenTimezone in pytz.all_timezones:
            givenTZ = timezone(givenTimezone)
        else:
            timezone_lookup = {
                pytz.timezone(x).localize(datetime.datetime.now()).tzname(): x for x in pytz.all_timezones
            }
            if givenTimezone in timezone_lookup:
                givenTZ = timezone(timezone_lookup[givenTimezone])

        if givenTZ is None:
            # do not crash if timezone not in list, just return UTC localized time
            log.error(f"Timezone conversion not supported: {givenTimezone} {time}")
            givenTZ = pytz.UTC
            return givenTZ.localize(time)

        localisedTime = givenTZ.localize(time)
        return localisedTime.astimezone(wantedTimezone) + datetime.timedelta(
            seconds=-3600 * ((offset) // (100)) - 60 * (offset % 100),
        )
        # log.debug("utcTime: " + str(utcTime))

    # end @staticmethod def changeTimezone

    @staticmethod
    def getTableTitleRe(type, table_name=None, tournament=None, table_number=None):
        """Returns string to search in windows titles."""
        if type == "tour":
            # "Table <n>" not followed by another digit: table 1 is not table 10.
            # The expression used to read ".+\\Table", an invalid escape, so no
            # tournament window of a room without its own expression was found.
            return re.escape(str(tournament)) + ".+Table " + re.escape(str(table_number)) + r"(?!\d)"
        return re.escape(table_name)

    @staticmethod
    def getTableNoRe(tournament) -> str:
        """Returns string to search window title for tournament table no."""
        # Full Tilt:  $30 + $3 Tournament (181398949), Table 1 - 600/1200 Ante 100 - Limit Razz
        # PokerStars: WCOOP 2nd Chance 02: $1,050 NLHE - Tournament 307521826 Table 1 - Blinds $30/$60
        # PokerStars.it: €0.50 NL Hold'em [6 Giocatori - Turbo] - 10/20 - Torneo 4039582670 Tavolo 1
        return rf"{tournament}.+(?:Table|Torneo|Tavolo) (\d+)"

    @staticmethod
    def clearMoneyString(money):
        """Converts human readable string representations of numbers like
        '1 200', '2,000', '0,01' to more machine processable form - no commas, 1 decimal point.
        """
        if not money:
            return money
        money = money.replace(" ", "")
        money = money.replace("\xa0", "")
        if "K" in money:
            money = money.replace("K", "000")
        if "M" in money:
            money = money.replace("M", "000000")
        if "B" in money:
            money = money.replace("B", "000000000")
        if money[-1] in (".", ","):
            money = money[:-1]
        if len(money) < 3:
            return money  # No commas until 0,01 or 1,00
        if money[-3] == ",":
            money = money[:-3] + "." + money[-2:]
            if len(money) > 15 and money[-15] == ".":
                money = money[:-15] + "," + money[-14:]
            if len(money) > 11 and money[-11] == ".":
                money = money[:-11] + "," + money[-10:]
            if len(money) > 7 and money[-7] == ".":
                money = money[:-7] + "," + money[-6:]
        else:
            if len(money) > 12 and money[-12] == ".":
                money = money[:-12] + "," + money[-11:]
            if len(money) > 8 and money[-8] == ".":
                money = money[:-8] + "," + money[-7:]
            if len(money) > 4 and money[-4] == ".":
                money = money[:-4] + "," + money[-3:]

        return money.replace(",", "").replace("'", "")


def getTableTitleRe(config, sitename, *args, **kwargs):
    """Returns string to search in windows titles for current site."""
    try:
        hhc = getSiteHhc(config, sitename)
    except (KeyError, ImportError, AttributeError):
        # Site enabled without a usable <hhc> converter (e.g. live-capture-only
        # sites, or name-mismatched sites). Fall back to searching
        # the window title for the table name instead of aborting HUD creation.
        game_type = kwargs.get("type", args[0] if args else None)
        if game_type == "tour" and kwargs.get("tournament") is not None:
            # A tournament has no table name: searching for the game type
            # itself ("tour") matched any window whose title holds
            # "Tournament", so the HUD could sit on another table (#990).
            return HandHistoryConverter.getTableTitleRe(
                "tour",
                tournament=kwargs["tournament"],
                table_number=kwargs.get("table_number"),
            )
        return re.escape(str(kwargs.get("table_name") or (args[0] if args else "")))
    import inspect

    func = hhc.getTableTitleRe
    sig = inspect.signature(func)
    # Filter kwargs to only pass those accepted by the signature
    has_kwargs = any(p.kind == p.VAR_KEYWORD for p in sig.parameters.values())
    if has_kwargs:
        filtered_kwargs = kwargs
    else:
        filtered_kwargs = {k: v for k, v in kwargs.items() if k in sig.parameters}
    result = func(*args, **filtered_kwargs)
    if result is None:
        # A converter that stubs getTableTitleRe returns None; leaving that
        # None in Table_Window.search_string crashes window detection later
        # (e.g. "x in None"). Fall back to the table/tournament id instead.
        fallback = kwargs.get("table_name") or kwargs.get("tournament") or ""
        return re.escape(str(fallback))
    return result


def getTableNoRe(config, sitename, *args, **kwargs):
    """Returns string to search window titles for tournament table no.

    A site enabled without a usable converter (no <hhc> of its own, no network
    to borrow one from) falls back to the generic expression, as
    ``getTableTitleRe`` does, instead of aborting HUD creation (#990).
    """
    try:
        hhc = getSiteHhc(config, sitename)
    except (KeyError, ImportError, AttributeError):
        return HandHistoryConverter.getTableNoRe(*args, **kwargs)
    return hhc.getTableNoRe(*args, **kwargs)


def getSiteHhc(config, sitename):
    """Returns HHC class for current site.

    A skin with no <hhc> of its own goes through its network's (#888).
    """
    if sitename in config.hhcs:
        hhc = config.hhcs[sitename]
    else:
        resolve = getattr(config, "get_site_hhc", None)
        hhc = resolve(sitename) if callable(resolve) else None
        if hhc is None:
            raise KeyError(sitename)
    hhcName = hhc.converter
    # Local import to avoid a circular import at module load time.
    from fpdb_3_legacy.IdentifySite import import_fpdb_module

    hhcModule = import_fpdb_module(hhcName)
    return getattr(hhcModule, hhcName[:-6])


def get_out_fh(out_path, parameters):
    if out_path == "-":
        return sys.stdout
    if parameters.get("saveStarsHH", False):
        out_dir = os.path.dirname(out_path)
        if not os.path.isdir(out_dir) and out_dir != "":
            try:
                os.makedirs(out_dir)
            except OSError as e:
                log.exception(f"Unable to create output directory {out_dir} for HHC: {e}")
            else:
                log.info(f"Created directory '{out_dir}'")
        try:
            return codecs.open(out_path, "w", "utf8")
        except OSError as e:
            log.exception(f"Output path {out_path} couldn't be opened: {e}")
            return None
    else:
        return sys.stdout
