"""Conservative English PokerStars tournament transcript policy (#1628).

Only recognised structural forms are rewritten. Unknown text blocks export.
"""

from __future__ import annotations

import re
from collections import Counter
from datetime import datetime

import pytz

from fpdb_3_legacy.hh_stars_showdown import safe_split_show_action, split_summary_amount

from .contracts import Finding, Severity, SourceFacts, TransformContext, TransformOutput
from .policies import Category, ContributorPolicy, LocalPreview, PreviewWriter, Treatment

_HEADER = re.compile(
    r"(?P<prefix>PokerStars (?:Hand|Game) #)(?P<hand>\d+)"
    r"(?P<middle>: (?i:Tournament) #)(?P<tournament>\d+)"
    r"(?P<game>, (?:[$€£]\d+(?:\.\d+)?\+[$€£]\d+(?:\.\d+)? [A-Z]{3} )?"
    r"(?:HORSE \((?:Hold'em|Omaha Hi/Lo|7 Card Stud|7 Card Stud Hi/Lo|Razz) Limit\)"
    r"|8-Game \((?:Triple Draw 2-7 Lowball|Hold'em) Limit\)"
    r"|(?:Hold'em|Omaha|Omaha Hi/Lo|7 Card Stud|7 Card Stud Hi/Lo|Razz) (?:Limit|No Limit|Pot Limit))"
    r" - Level [IVXLCDM]+ \([\d,/ .]+\) - )"
    r"(?P<date>\d{4}/\d{2}/\d{2} \d{2}:\d{2}:\d{2})(?P<zone> ET)"
)
_TABLE = re.compile(r"Table '(?P<tour>\d+) (?P<table>\d+)'(?P<tail> \d+-max(?: Seat #\d+ is the button)?)")
_SEAT = re.compile(r"Seat (?P<seat>\d+): (?P<name>.+?) \((?P<stack>[\d,]+(?:\.\d+)?) in chips\)(?P<tail> is sitting out)?")
_TITLE = re.compile(r"Transcript for Tournament #(?P<tour>\d+)", re.IGNORECASE)
_NUMBER = re.compile(r"\*{5,} # \d+ \*{5,}")
_CARDS = r"(?:\[(?:[2-9TJQKA][cdhs] ?)+\])"
_AMOUNT = r"[$€£]?[\d,]+(?:\.\d+)?"
_ACTION = re.compile(
    rf"(?:folds|checks|doesn't show hand|mucks hand|"
    rf"stands pat|discards [1-5] cards?(?: {_CARDS})?|"
    rf"posts (?:the ante|small blind|big blind|small & big blinds|dead blind) {_AMOUNT}|"
    rf"brings in for {_AMOUNT}|(?:calls|bets) {_AMOUNT}|raises {_AMOUNT} to {_AMOUNT}"
    rf")(?: and is all-in)?"
)
_STREET = re.compile(
    rf"\*\*\* (?:HOLE CARDS|DEALING HANDS|FIRST DRAW|SECOND DRAW|THIRD DRAW|DRAW|FLOP|TURN|RIVER|SHOW DOWN|SHOWDOWN|SUMMARY|"
    rf"[3-7](?:rd|th) STREET) \*\*\*(?: {_CARDS}){{0,2}}"
)
_TOTAL = re.compile(rf"Total pot {_AMOUNT}(?: Main pot {_AMOUNT})?(?:\.? Side pot(?:-\d+)? {_AMOUNT})* \| Rake {_AMOUNT}")
_BOARD = re.compile(rf"Board {_CARDS}")
_SUMMARY_TAIL = re.compile(
    rf"(?: \((?:button|small blind|big blind)\)){{0,2}}"
    rf"(?: folded (?:before|on) (?:the )?(?:Flop|Turn|River|[3-7](?:rd|th) Street|[123](?:st|nd|rd) Draw)"
    rf"(?: \(didn't bet\))?| collected \({_AMOUNT}\)| won \({_AMOUNT}\))"
)
_RETURN = re.compile(rf"Uncalled bet \({_AMOUNT}\) returned to (?P<name>.+)")
_AWARD = re.compile(rf"(?P<name>.+?) collected {_AMOUNT} from (?:pot|main pot|side pot(?:[- #]\d+)?)")
_DEALT = re.compile(rf"Dealt to (?P<name>.+?) {_CARDS}(?: {_CARDS})?")
_CHAT = re.compile(r'.+? said, ".*"')


class PokerStarsPolicy:
    """One instance per batch, holding private identifier reservations."""

    room = "PokerStars"

    def __init__(self) -> None:
        self._reserved: dict[str, set[str]] = {kind: set() for kind in ("hand", "tournament", "table")}
        self._hand_tournaments: dict[str, str] = {}
        self._conflict = False

    def supports(self, text: str) -> bool:
        return any(_HEADER.fullmatch(line.strip()) for line in text.splitlines())

    def converter_view(self, text: str) -> str:
        return "\n".join(
            line.strip() for line in text.splitlines()
            if not _TITLE.fullmatch(line.strip()) and not _NUMBER.fullmatch(line.strip())
        ) + "\n"

    def check_identifiers(self, facts: list[SourceFacts]) -> tuple[Finding, ...]:
        return (Finding("privacy.conflicting_hand_id", Severity.BLOCKER),) if self._conflict else ()

    def scan(self, text: str, file_ordinal: int) -> SourceFacts:
        return self._process(text, file_ordinal, None)[0]

    def transform(self, text: str, context: TransformContext, file_ordinal: int) -> TransformOutput:
        for kind, table in context.ids.tables.items():
            if kind not in self._reserved or any(
                not source.isdecimal() or not target.isdecimal() or target in self._reserved[kind]
                for source, target in table.items()
            ) or len(set(table.values())) != len(table):
                return TransformOutput(None, findings=(Finding("privacy.invalid_id_mapping", Severity.BLOCKER, file_ordinal),))
        aliases = context.identities.aliases.values()
        if any(not re.fullmatch(r"Hero|Player[0-9]{4,}", alias) for alias in aliases):
            return TransformOutput(None, findings=(Finding("privacy.invalid_alias", Severity.BLOCKER, file_ordinal),))
        facts, lines, counts, annotations = self._process(text, file_ordinal, context)
        if facts.findings:
            return TransformOutput(None, findings=facts.findings)
        return TransformOutput(
            "\n".join(lines) + "\n", f"history-{file_ordinal:04d}.txt",
            masked=dict(counts),
            retained=tuple(rule.category.value for rule in ContributorPolicy("pokerstars_tournament_en").rules()
                           if rule.treatment is Treatment.RETAINED),
            spans=annotations.spans,
            removed_lines=annotations.removed_lines,
            removed_positions=annotations.removed_positions,
        )

    def _id(self, kind: str, original: str, context: TransformContext | None) -> str:
        if context is None:
            self._reserved[kind].add(original)
            return original
        table = context.ids.tables.setdefault(kind, {})
        if original in table:
            return table[original]
        number = 700000000000 if kind == "hand" else 7000000000 if kind == "tournament" else 1000
        used = self._reserved[kind] | set(table.values())
        while str(number) in used:
            number += 1
        table[original] = str(number)
        return table[original]

    # The ordered grammar dispatch is kept together to make the default rejection visible.
    def _process(  # noqa: C901, PLR0912, PLR0915
        self, text: str, ordinal: int, context: TransformContext | None
    ) -> tuple[SourceFacts, list[str], Counter[str], LocalPreview]:
        names: list[str] = []
        ids: dict[str, list[str]] = {kind: [] for kind in self._reserved}
        seats: list[list[tuple[int, str]]] = []
        findings: list[Finding] = []
        lines: list[str] = []
        counts: Counter[str] = Counter()
        writer = PreviewWriter()

        def emit(value: str, marks: tuple = ()) -> None:
            lines.append(value)
            if context is not None:
                previous = 0
                for start, end, category in sorted(marks):
                    writer.unchanged(value[previous:start])
                    writer.masked(Category.TIME if category == "time_shift" else Category(category), value[start:end])
                    previous = end
                writer.unchanged(value[previous:] + "\n")

        def mark(start: int, end: int, category: str) -> tuple:
            return ((start, end, category),)

        summary = False
        hand_index = -1
        tournament = None
        pending_title = None
        pending_number = False
        current_names: list[str] = []

        def identifier(kind: str, value: str) -> str:
            ids[kind].append(value)
            if context is not None:
                counts[kind + "_ids"] += 1
            return self._id(kind, value, context)

        def alias(name: str) -> str:
            if context is None:
                return name
            counts["names"] += 1
            return context.identities.aliases[name]

        def reject() -> None:
            findings.append(Finding("privacy.unknown_line", Severity.BLOCKER, ordinal, max(0, hand_index)))

        for source_line, raw in enumerate(text.splitlines()):
            line = raw.strip()
            if not line:
                emit("")
                continue
            header = _HEADER.fullmatch(line)
            if header:
                if pending_title is not None and pending_title != header["tournament"]:
                    reject()
                pending_title = None
                pending_number = False
                hand_index += 1
                seats.append([])
                current_names = []
                summary = False
                tournament = header["tournament"]
                if context is None:
                    previous = self._hand_tournaments.setdefault(header["hand"], tournament)
                    self._conflict |= previous != tournament
                hand = identifier("hand", header["hand"])
                tour = identifier("tournament", tournament)
                date = header["date"]
                try:
                    parsed = datetime.strptime(date, "%Y/%m/%d %H:%M:%S")  # noqa: DTZ007
                    if context is not None:
                        eastern = pytz.timezone("US/Eastern")
                        try:
                            parsed = (eastern.localize(parsed, is_dst=None).astimezone(pytz.UTC)
                                      + context.time_shift).astimezone(eastern)
                            # The transcript has only an ET wall time. During the
                            # autumn fold it cannot identify which instant was meant.
                            eastern.localize(parsed.replace(tzinfo=None), is_dst=None)
                        except (pytz.AmbiguousTimeError, pytz.NonExistentTimeError):
                            findings.append(Finding("privacy.ambiguous_time", Severity.BLOCKER, ordinal, hand_index))
                        date = parsed.strftime("%Y/%m/%d %H:%M:%S")
                        counts["time"] += 1
                except (ValueError, OverflowError):
                    reject()
                value = f'{header["prefix"]}{hand}{header["middle"]}{tour}{header["game"]}{date}{header["zone"]}'
                match = _HEADER.fullmatch(value)
                if match is None:
                    reject()
                    continue
                emit(value, tuple((*match.span(group), category) for group, category in
                                  (("hand", "hand_ids"), ("tournament", "tournament_ids"), ("date", "time_shift"))))
                continue
            title = _TITLE.fullmatch(line)
            if title:
                if pending_title is not None:
                    reject()
                pending_title = title["tour"]
                tour = identifier("tournament", title["tour"])
                value = f"Transcript for Tournament #{tour}"
                emit(value, mark(len(value) - len(tour), len(value), "tournament_ids"))
                continue
            if _NUMBER.fullmatch(line):
                if pending_number:
                    reject()
                pending_number = True
                value = f"*********** # {hand_index + 2} **************"
                emit(value, mark(len("*********** # "), value.index(" ", len("*********** # ")), "hand_ids"))
                continue
            if hand_index < 0:
                reject()
                continue
            table = _TABLE.fullmatch(line)
            if table:
                if table["tour"] != tournament:
                    reject()
                tour = identifier("tournament", table["tour"])
                number = identifier("table", table["table"])
                value = f"Table '{tour} {number}'{table['tail']}"
                match = _TABLE.fullmatch(value)
                if match is None:
                    reject()
                    continue
                emit(value, ((*match.span("tour"), "tournament_ids"), (*match.span("table"), "table_ids")))
                continue
            seat = _SEAT.fullmatch(line) if not summary else None
            if seat:
                name = seat["name"]
                if name in current_names or any(n == int(seat["seat"]) for n, _ in seats[-1]):
                    reject()
                current_names.append(name)
                seats[-1].append((int(seat["seat"]), name))
                if name not in names:
                    names.append(name)
                prefix = f"Seat {seat['seat']}: "
                replacement = alias(name)
                value = f"{prefix}{replacement} ({seat['stack']} in chips){seat['tail'] or ''}"
                emit(value, mark(len(prefix), len(prefix) + len(replacement), "names"))
                continue
            if line == "*** SUMMARY ***":
                summary = True
                emit(line)
                continue
            if _STREET.fullmatch(line) or _TOTAL.fullmatch(line) or _BOARD.fullmatch(line):
                emit(line)
                continue
            if _CHAT.fullmatch(line):
                if context is not None:
                    counts["chat"] += 1
                    writer.removed_line(Category.CHAT, source_line=source_line)
                continue
            handled = False
            for pattern in (_RETURN, _AWARD, _DEALT):
                match = pattern.fullmatch(line)
                if match and match["name"] in current_names:
                    start, end = match.span("name")
                    replacement = alias(match["name"])
                    value = line[:start] + replacement + line[end:]
                    emit(value, mark(start, start + len(replacement), "names"))
                    handled = True
                    break
            if handled:
                continue
            for name in sorted(current_names, key=len, reverse=True):
                if line.startswith(name + ": ") and (
                    _ACTION.fullmatch(line[len(name) + 2:]) or safe_split_show_action(line[len(name) + 2:])
                ):
                    replacement = alias(name)
                    value = replacement + line[len(name):]
                    emit(value, mark(0, len(replacement), "names"))
                    handled = True
                    break
                summary_prefix = re.match(r"Seat \d+: ", line) if summary else None
                if summary_prefix and line[summary_prefix.end():].startswith(name):
                    tail = line[summary_prefix.end() + len(name):]
                    if _SUMMARY_TAIL.fullmatch(tail) or split_summary_amount(tail)[0]:
                        replacement = alias(name)
                        value = summary_prefix[0] + replacement + tail
                        emit(value, mark(len(summary_prefix[0]), len(summary_prefix[0]) + len(replacement), "names"))
                        handled = True
                        break
            if not handled:
                reject()
        if pending_title is not None or pending_number:
            reject()
        facts = SourceFacts(
            seats=tuple(tuple(group) for group in seats), names=tuple(names),
            ids={kind: tuple(values) for kind, values in ids.items()},
            hands=len(seats), findings=tuple(findings),
        )
        return facts, lines, counts, writer.finish()
