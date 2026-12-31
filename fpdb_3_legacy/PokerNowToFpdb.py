# pylint: disable=invalid-name
"""Offline PokerNow CSV import through the validated chip ledger."""

from __future__ import annotations

import csv
import os
import re
from io import StringIO
from pathlib import Path

from fpdb_3_legacy.Exceptions import FpdbHandPartial, FpdbHandSkipped, FpdbParseError
from fpdb_3_legacy.HandHistoryConverter import HandHistoryConverter
from fpdb_3_legacy.pokernow_csv import read_pokernow_csv
from fpdb_3_legacy.pokernow_hand import build_pokernow_hand
from fpdb_3_legacy.pokernow_ledger import LedgerError

_SESSION_FILE = re.compile(r"poker_now_log_(pgl-[A-Za-z0-9_-]+)\.csv", re.IGNORECASE)


class PokerNow(HandHistoryConverter):
    """Import complete local CSV exports with a source session ID in the filename."""

    siteId = 168
    sitename = "PokerNow"
    codepage = ("utf-8-sig",)
    re_identify = re.compile(
        r'^\ufeff?(?:entry|"entry")(?:,(?:at|"at"|order|"order")){0,2}\r?\n'
        r"(?=[\s\S]*-- starting hand #\d+\s+\(id:)"
        r"(?=[\s\S]*Player stacks:)"
    )

    def __init__(self, *args, session_key=None, **kwargs):
        self._session_key = session_key
        self._records = {}
        self._rejections = {}
        self._identities = None
        super().__init__(*args, **kwargs)

    def allHandsAsList(self):
        if not self.readFile():
            return []
        if self._session_key is None:
            match = _SESSION_FILE.fullmatch(Path(os.fsdecode(self.in_path)).name)
            self._session_key = match[1] if match else None
        if not self._session_key:
            return self._file_error("PokerNow requires a source session ID.")
        try:
            parsed = read_pokernow_csv(StringIO(self.whole_file.lstrip("\ufeff"), newline=""))
        except (ValueError, csv.Error):
            return self._file_error("Invalid PokerNow CSV.")
        self._identities = parsed.identities
        self._records = {str(index): block for index, block in enumerate(parsed.hands)}
        counts = {
            "incomplete": parsed.incomplete, "duplicate": parsed.duplicates,
            "conflict": parsed.conflicts, "unsupported": parsed.unsupported,
        }
        self._rejections = {
            f"{reason}-{index}": reason for reason, count in counts.items() for index in range(count)
        }
        return [*self._records, *self._rejections]

    def _file_error(self, message):
        self._rejections = {"file-error": message}
        return ["file-error"]

    def processHand(self, handText):
        reason = self._rejections.get(handText)
        if handText == "file-error":
            raise FpdbParseError(reason or "Invalid PokerNow CSV.")
        if reason == "incomplete":
            raise FpdbHandPartial("PokerNow incomplete hand")
        if reason == "duplicate":
            raise FpdbHandSkipped("PokerNow duplicate block")
        if reason:
            raise FpdbParseError(f"PokerNow {reason} block")
        if self._identities is None or self._session_key is None:
            raise FpdbParseError("PokerNow file has not been validated")
        try:
            return build_pokernow_hand(self.config, self._records[handText], self._identities, self._session_key)
        except LedgerError as exc:
            raise FpdbHandPartial(f"PokerNow hand rejected: {exc}") from exc

    def readSupportedGames(self):
        return [["ring", "hold", "nl"]]

    def determineGameType(self, _handText):
        # The CSV carries stakes per hand, so there is no file-wide game type.
        return None

    # The base class's text-parser callbacks are unused by processHand.
    def _text_callback(self, *_args, **_kwargs):
        raise NotImplementedError("PokerNow uses validated CSV ledgers")

    readHandInfo = readPlayerStacks = compilePlayerRegexs = markStreets = _text_callback
    readBlinds = readSTP = readAntes = readBringIn = readButton = _text_callback
    readHoleCards = readAction = readCollectPot = readShownCards = readTourneyResults = _text_callback
    readSummaryInfo = _text_callback
