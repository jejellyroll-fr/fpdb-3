"""Capture only unambiguous original byte ranges for an enabled journal."""

import codecs
import hashlib
import sqlite3
from pathlib import Path

from fpdb_3_legacy.hand_provenance import SourceKind
from fpdb_3_legacy.import_recovery_journal import _TOKEN, MAX_RECORD_BYTES, RecoveryRecord
from fpdb_3_legacy.import_review import MAX_FILE_BYTES, source_stamp


def _original_codec(encoding, data):
    codec = codecs.lookup(encoding).name
    if codec == "utf-8-sig":
        return "utf-8"
    if codec == "utf-16":
        if data.startswith(b"\xff\xfe"):
            return "utf-16-le"
        if data.startswith(b"\xfe\xff"):
            return "utf-16-be"
        return None
    return codec


def _unique_range(data, text, codec):
    normalized = text.replace("\r\n", "\n")
    matches = set()
    for variant in (normalized, normalized.replace("\n", "\r\n")):
        raw = variant.encode(codec)
        if not 0 < len(raw) <= MAX_RECORD_BYTES:
            return None
        start = data.find(raw)
        if start >= 0:
            if data.find(raw, start + 1) >= 0:
                return None
            matches.add((start, raw))
    return matches.pop() if len(matches) == 1 else None


class RecoveryCapture:
    """A bounded, private source snapshot for one import file."""

    def __init__(self, source):
        self.path = Path(source).resolve(strict=True)
        self.stamp = source_stamp(self.path)
        if self.stamp is None or self.stamp[2] > MAX_FILE_BYTES or not self.path.is_file():
            raise ValueError("Source unavailable for recovery")
        with self.path.open("rb") as stream:
            self.data = stream.read(MAX_FILE_BYTES + 1)
        if len(self.data) != self.stamp[2] or source_stamp(self.path) != self.stamp:
            raise ValueError("Source changed during capture")
        self.digest = hashlib.sha256(self.data).hexdigest()

    def record(self, text, encoding, *, namespace, parser, parser_version, partial=False):
        """Return metadata only when the parser text identifies one byte range."""
        if (not text or not encoding or source_stamp(self.path) != self.stamp
                or not all(isinstance(v, str) and _TOKEN.fullmatch(v) for v in (namespace, parser, parser_version))):
            return None
        codec = _original_codec(encoding, self.data)
        match = _unique_range(self.data, text, codec) if codec else None
        if match is None or source_stamp(self.path) != self.stamp:
            return None
        offset, raw = match
        return RecoveryRecord(str(self.path), namespace, offset, len(raw), self.digest,
                              hashlib.sha256(raw).hexdigest(), codec, parser, parser_version,
                              "partial" if partial else "parse_error", "partial" if partial else "rejected")


class ImportRecoveryRecorder:
    """Best-effort capture for one explicitly declared import file."""

    def __init__(self, journal, source, declaration, parser, stamp):
        self.journal = journal
        self.source = source
        self.declaration = declaration
        self.parser = parser
        self.stamp = stamp
        self.capture = None
        self.unavailable = False

    def add_failure(self, record, encoding):
        from fpdb_3_legacy.recovery_parser_versions import parser_version

        if (self.unavailable or self.declaration is None or self.declaration.kind != SourceKind.NATIVE
                or not self.declaration.id_namespace or record.get("shared_header", "").strip()):
            return
        try:
            if self.capture is None:
                self.capture = RecoveryCapture(self.source)
            if self.capture.stamp != self.stamp:
                self.unavailable = True
                return
            item = self.capture.record(
                record["raw_text"], encoding, namespace=self.declaration.id_namespace,
                parser=self.parser, parser_version=parser_version(self.parser),
                partial=record["failure_type"] == "partial",
            )
            if item is not None:
                self.journal.add(item)
        except (OSError, ValueError, LookupError, sqlite3.Error):
            # Recovery is optional and must never interrupt the business import.
            self.unavailable = True
