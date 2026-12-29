"""Turn real hand-history files into fixtures that name nobody (#735).

A parser fixture has to stay in the room's own format, byte for byte, or it no
longer tests the parser: only the names may change. The names are not guessed
with patterns of our own -- the room's fpdb converter reads each file and says
who sat at the table and who the hero was, so every room fpdb parses is covered
the day it is. A few things a converter never reports are added per room:
names in tournament summaries, and account tokens such as Unibet's
``name[Unibet_<hex>]``.

The names are the seats the converter reads, so a player who sits out a whole
hand is renamed too. The hero becomes ``Hero`` and the others ``alice``,
``bob``, ... in the order they first appear, consistently across every file of
one run (and of later runs given the same mapping file). A file the converter
cannot read completely is refused: a dropped hand's names would survive
unnoticed. Before anything is written the result is parsed again: it must give
the same hands, with exactly the renamed players, and no real name or token may
survive anywhere in it or in its file name. Otherwise nothing is written.

The real-to-fake mapping is written to ``--map``, which must lie outside the
repository: it is the one file that undoes the anonymisation.

    python tools/anonymize_hh.py --room Unibet --map ~/hh-maps/unibet.json \\
        --out tests/fixtures/hands/unibet  path/to/export.txt  path/to/folder
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import sys
import tempfile
from asyncio import CancelledError
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path

from fpdb_3_legacy.Configuration import Config, _find_example_config
from fpdb_3_legacy.Hand import Hand
from fpdb_3_legacy.ImprovedErrorHandler import ScopedParseErrorHandler  # pylint: disable=no-name-in-module
from fpdb_3_legacy.parse_logging import private_parse_logging  # pylint: disable=no-name-in-module
from fpdb_3_legacy.parser_registry import get_parser_class

REPO = Path(__file__).resolve().parent.parent

HERO = "Hero"
FAKE_NAMES = (
    "alice",
    "bob",
    "carol",
    "dave",
    "erin",
    "frank",
    "grace",
    "heidi",
    "ivan",
    "judy",
    "mallory",
    "niaj",
    "olivia",
    "peggy",
    "rupert",
    "sybil",
    "trent",
    "victor",
    "walter",
)
BOM = b"\xef\xbb\xbf"


@dataclass(frozen=True)
class RoomExtras:
    """What a room's converter does not report but a file may still carry."""

    # Lines naming players outside the hands: tournament summaries.
    summary_names: tuple[re.Pattern[str], ...] = ()
    # Player names in room events the converter does not add to the seating.
    event_names: tuple[re.Pattern[str], ...] = ()
    # An account token: a match's "TOKEN" group is replaced wherever it occurs.
    token: re.Pattern[str] | None = None
    # What a fake token's "TOKEN" group becomes, given its number (1, 2, ...).
    fake_token: str = "{:016x}"


ROOMS: dict[str, RoomExtras] = {
    "Unibet": RoomExtras(
        summary_names=(
            re.compile(r"^[0-9]+:\s(?P<NAME>.+?)\sfinished\b", re.MULTILINE),
            re.compile(r"^-:\s(?P<NAME>.+?)\sstill_playing\b", re.MULTILINE),
            re.compile(r"^(?P<NAME>\S+?)\sfinished\sthe\stournament\b", re.MULTILINE),
        ),
        token=re.compile(r"Unibet_(?P<TOKEN>[0-9a-fA-F]{8,})"),
    ),
    "Winamax": RoomExtras(summary_names=(re.compile(r"^Player\s:\s(?P<NAME>.+?)\s*$", re.MULTILINE),)),
    "PokerStars": RoomExtras(
        # "  1: name (Country), $1.00" and "  2: name [entry] (Country), ".
        summary_names=(re.compile(r"^\s*[0-9]+:\s(?P<NAME>.+?)\s(?:\[\d+\]\s)?\([^()\n]*\),", re.MULTILINE),),
        event_names=(re.compile(r"^(?P<NAME>.+?) joins the table at seat #\d+\s*$", re.MULTILINE),),
    ),
}


@dataclass
class Mapping:
    """Real names and tokens to fake ones, shared by every file of a run."""

    names: dict[str, str] = field(default_factory=dict)
    tokens: dict[str, str] = field(default_factory=dict)
    reserved_names: set[str] = field(default_factory=set, repr=False)
    reserved_tokens: set[str] = field(default_factory=set, repr=False)
    reserved_heroes: set[str] = field(default_factory=set, repr=False)

    @classmethod
    def load(cls, path: Path) -> Mapping:
        if not path.exists():
            return cls()
        data = json.loads(path.read_text(encoding="utf-8"))
        if "format" in data:
            # A batch mapping also keeps identifiers and dates: saving here would drop them.
            msg = "the mapping belongs to the batch anonymizer and is not rewritten by this command"
            raise ValueError(msg)
        mapping = cls(names=dict(data.get("names", {})), tokens=dict(data.get("tokens", {})))
        if len(set(mapping.names.values())) != len(mapping.names):
            raise ValueError("the mapping assigns the same alias to multiple players")
        overlap = set(mapping.names) & set(mapping.names.values())
        # "Hero" is the fixed role label, including in already masked files.
        if mapping.names.get(HERO) == HERO:
            overlap.discard(HERO)
        if overlap:
            raise ValueError("a real name is also used as an alias")
        mapping._validate_tokens()
        return mapping

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"names": self.names, "tokens": self.tokens}, indent=2) + "\n", encoding="utf-8")

    def add_name(self, real: str, *, hero: bool = False) -> None:
        if not real.strip():
            return
        # A summary or join event may precede the hand that identifies the hero.
        hero = hero or real in self.reserved_heroes
        if self.names.get(real) == real == HERO:
            return
        if real in self.names.values() or (
            hero and real != HERO and (HERO in self.names or HERO in self.reserved_names)
        ):
            raise ValueError("a real name is also used as an alias")
        if hero and real in self.names and self.names[real] != HERO:
            raise ValueError("a source name has a conflicting hero role")
        if real in self.names and self.names[real] != real:
            return
        if hero:
            if any(name != real and alias == HERO for name, alias in self.names.items()):
                raise ValueError("the mapping assigns the same alias to multiple players")
            self.names[real] = HERO
            return
        # A fake name is never one a real player goes by.
        taken = set(self.names.values()) | set(self.names) | self.reserved_names | {real}
        fake = next((name for name in FAKE_NAMES if name not in taken), None)
        n = 0
        while fake is None or fake in taken:
            n += 1
            fake = f"player{n}"
        self.names[real] = fake

    def _validate_tokens(self) -> None:
        sources = [token.casefold() for token in self.tokens]
        aliases = [token.casefold() for token in self.tokens.values()]
        if any(not token for token in sources + aliases) or len(set(aliases)) != len(aliases):
            raise ValueError("the token mapping contains empty or duplicate tokens")
        if any(source in alias or alias in source for source in sources for alias in aliases):
            raise ValueError("a real token overlaps an alias")
        if any(a in b or b in a for i, a in enumerate(aliases) for b in aliases[i + 1 :]):
            raise ValueError("token aliases overlap")

    def reserve_tokens(self, tokens: Iterable[str]) -> None:
        self.reserved_tokens.update(tokens)
        if any(
            source.casefold() in alias.casefold() or alias.casefold() in source.casefold()
            for source in self.reserved_tokens
            for alias in self.tokens.values()
        ):
            raise ValueError("a real token overlaps an existing alias")

    def add_token(self, real: str, template: str) -> None:
        self.reserve_tokens([real])
        if real in self.tokens:
            return
        # Try the usual sequential alias first. A source may itself be that
        # alias, or a substring of it, so use deterministic alternatives.
        sources = [token.casefold() for token in self.reserved_tokens | set(self.tokens)]
        aliases = [token.casefold() for token in self.tokens.values()]
        for attempt in range(1024):
            number = len(self.tokens) + 1 if attempt == 0 else int.from_bytes(
                hashlib.sha256(f"account-alias:{len(self.tokens)}:{attempt}".encode()).digest()[:8], "big"
            )
            candidate = template.format(number)
            folded = candidate.casefold()
            if folded and not any(folded in value or value in folded for value in sources + aliases):
                self.tokens[real] = candidate
                return
        raise ValueError("cannot allocate a disjoint token alias")


def _decode(raw: bytes) -> tuple[bytes, str, str]:
    """Split a file into its BOM, its text and the codec that reads it back."""
    if raw.startswith(BOM):
        return BOM, raw[len(BOM) :].decode("utf-8"), "utf-8"
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return b"", raw.decode("utf-16"), "utf-16"
    for codec in ("utf-8", "cp1252"):
        try:
            return b"", raw.decode(codec), codec
        except UnicodeDecodeError:
            continue
    raise ValueError("unreadable file")


def _name_pattern(name: str, *, filename: bool = False) -> re.Pattern[str]:
    # Screen names carry letters, digits, "-" and "_": a name must not match
    # inside a longer one ("Jo" in "Jo128"). In a file name, though, "_" and
    # "-" are separators: "hands_Jo.txt" must not keep "Jo".
    boundary = r"[0-9A-Za-z]" if filename else r"[\w-]"
    return re.compile(rf"(?<!{boundary}){re.escape(name)}(?!{boundary})")


def _temp_config(directory: Path) -> Config:
    """A throwaway configuration: never the user's own HUD_config.xml."""
    example = Path(__file__).resolve().with_name("HUD_config.xml.example")
    if not example.is_file():  # frozen builds may ship it at the bundle root
        example = REPO / "HUD_config.xml.example"
    if not example.is_file():
        example = Path(_find_example_config("HUD_config.xml"))
    shutil.copy(example, directory / "HUD_config.xml")
    config = Config(file=str(directory / "HUD_config.xml"))
    config.dir_database = str(directory)
    return config


@dataclass
class Parsed:
    """What a converter made of one file."""

    hands: list
    # Every name the converter seated, in order. A cash player who sits out
    # the whole hand is seated, then removed from ``hand.players``: their name
    # is in the file all the same.
    seated: list[str]
    # Hands the converter could not read (errors and partial hands): their
    # players may appear nowhere else.
    failed: int
    # Ordered attempts grouped by parse-local hand token, including inactive seats.
    seat_evidence: list[list[tuple]] = field(default_factory=list)
    # Parse-local tokens connect observed seats to the corresponding Hand.
    seat_evidence_by_hand: dict[object, list[tuple]] = field(default_factory=dict, repr=False)

    def players(self) -> list[tuple[str, bool]]:
        """Each seated player once, in order, with whether they are the hero."""
        seen = dict.fromkeys(self.seated, False)
        for hand in self.hands:
            if hand.hero:
                seen[hand.hero] = True
        return list(seen.items())


def _parse(converter, config: Config, path: Path) -> Parsed:
    seated: list[str] = []
    # Tokens identify individual Hand instances even when native IDs repeat.
    # Neither the observer nor its records retain a Hand object.
    identities: dict[object, dict] = {}
    evidence: dict[object, list[tuple]] = {}
    collision = False

    def record(hand_token, seat, name, _chips, _position, _sitout):
        nonlocal collision
        seats = identities.setdefault(hand_token, {})
        evidence.setdefault(hand_token, []).append((seat, name))
        # Some converters admit action-only names using an invented internal
        # seat. Preserve the name for masking without treating it as source evidence.
        if seat is None:
            seated.append(name)
            return
        if (seat in seats and seats[seat] != name) or any(
            other_seat != seat and other_name == name for other_seat, other_name in seats.items()
        ):
            collision = True
        seats[seat] = name
        seated.append(name)

    cancelled = False
    hands: list = []
    try:
        with private_parse_logging():
            parser = converter(
                config=config,
                in_path=str(path),
                autostart=True,
                seat_observer=record,
                error_handler=ScopedParseErrorHandler(),
            )
            failed = int(getattr(parser, "numErrors", 0) or 0) + int(getattr(parser, "numPartial", 0) or 0)
            hands = parser.getProcessedHands()
    except CancelledError:
        cancelled = True
        parser = None
    except Exception:  # noqa: BLE001 - never expose raw converter exceptions
        parser = None
    if parser is None:
        # Raising outside the handler avoids retaining the converter traceback.
        # Clear the frame's private references before exposing this exception.
        del record, seated, identities, evidence, converter, config, path, parser, hands
        if cancelled:
            raise CancelledError from None
        raise ValueError("private hand parsing failed") from None
    if collision:
        del record, seated, identities, evidence, converter, config, path, parser, hands
        raise ValueError("a hand has conflicting seat identities; obtain a consistently masked source")
    return Parsed(hands, list(dict.fromkeys(seated)), failed, list(evidence.values()), evidence)


@dataclass
class Result:
    source: Path
    target: Path
    hands: int


class Anonymizer:
    def __init__(self, room: str, mapping: Mapping, workdir: Path) -> None:
        self.room = room
        self.extras = ROOMS.get(room, RoomExtras())
        self.converter = get_parser_class(room)
        self.mapping = mapping
        self.config = _temp_config(workdir)
        self.workdir = workdir

    def _summary_name_matches(self, text: str) -> list:
        return [match for pattern in self.extras.summary_names for match in pattern.finditer(text)]

    def _event_name_matches(self, text: str) -> list:
        return [match for pattern in self.extras.event_names for match in pattern.finditer(text)]

    def _rename_player_keys(self, players: dict) -> dict:
        """Rename player keys while leaving card data untouched."""
        return {self.mapping.names.get(name, name): cards for name, cards in players.items()}

    def _reserve_names(self, players, summaries, event_names) -> None:
        """Avoid assigning a source name as another player's generated alias."""
        self.mapping.reserved_names.update(name for name, _ in players)
        self.mapping.reserved_heroes.update(name for name, is_hero in players if is_hero)
        for match in summaries:
            name = match.group("NAME")
            if self.extras.token is not None:
                name = re.sub(rf"\[{self.extras.token.pattern}\]$", "", name)
                if name != match.group("NAME"):
                    self.mapping.reserved_heroes.add(name)
            self.mapping.reserved_names.add(name)
        self.mapping.reserved_names.update(match.group("NAME") for match in event_names)

    def reserve_input(self, path: Path) -> Parsed:
        """Parse and reserve names across the whole batch before assigning aliases."""
        parsed = _parse(self.converter, self.config, path)
        _, text, _ = _decode(path.read_bytes())
        self._reserve_names(parsed.players(), self._summary_name_matches(text), self._event_name_matches(text))
        if self.extras.token is not None:
            self.mapping.reserve_tokens(match.group("TOKEN") for match in self.extras.token.finditer(text))
        return parsed

    def collect(self, path: Path, hero: str | None) -> Parsed:
        """Learn the names and tokens of one file; returns what the converter made of it."""
        return self._collect_prepared(path, hero, self.reserve_input(path))

    def _collect_prepared(self, path: Path, hero: str | None, parsed: Parsed) -> Parsed:
        _, text, _ = _decode(path.read_bytes())
        summaries = self._summary_name_matches(text)
        event_names = self._event_name_matches(text)
        # A summary the converter's own isSummary() misses (Winamax writes
        # "Tournament summary", not " Tournament Summary ") registers as a
        # failed hand; recognise it by its summary lines before rejecting.
        is_summary = bool(summaries) and not parsed.hands
        if parsed.failed and not is_summary:
            # A hand the converter drops is a hand whose names it never reads.
            msg = f"{path.name}: {parsed.failed} hand(s) could not be read; remove them or fix the converter first"
            raise ValueError(msg)
        players = parsed.players()
        self._reserve_names(players, summaries, event_names)
        if hero:
            players = [(name, name == hero or is_hero) for name, is_hero in players]
        for name, is_hero in players:
            self.mapping.add_name(name, hero=is_hero)
        for match in summaries:
            name = match.group("NAME")
            stripped = name
            if self.extras.token is not None:
                stripped = re.sub(rf"\[{self.extras.token.pattern}\]$", "", name)
            # A room whose tokens mark the hero marks them in summaries too.
            self.mapping.add_name(stripped, hero=stripped == hero or stripped != name)
        for match in event_names:
            name = match.group("NAME")
            self.mapping.add_name(name, hero=name == hero)
        if not parsed.hands and not summaries:
            msg = f"{path.name}: neither a hand nor a tournament summary this room's tools recognise"
            raise ValueError(msg)
        if self.extras.token is not None:
            for match in self.extras.token.finditer(text):
                self.mapping.add_token(match.group("TOKEN"), self.extras.fake_token)
        return parsed

    def rewrite(self, text: str, *, filename: bool = False) -> str:
        # One pass each, longest first: replacing names one after another would
        # rename again a name another one had just become.
        if self.mapping.tokens:
            tokens = "|".join(re.escape(real) for real in sorted(self.mapping.tokens, key=len, reverse=True))
            text = re.sub(tokens, lambda match: self.mapping.tokens[match.group(0)], text)
        if self.mapping.names:
            names = "|".join(re.escape(real) for real in sorted(self.mapping.names, key=len, reverse=True))
            boundary = r"[0-9A-Za-z]" if filename else r"[\w-]"
            text = re.sub(
                rf"(?<!{boundary})(?:{names})(?!{boundary})", lambda match: self.mapping.names[match.group(0)], text
            )
        return text

    def leftovers(self, text: str, *, filename: bool = False) -> list[str]:
        fakes = set(self.mapping.names.values())
        found = [
            real
            for real in self.mapping.names
            if real not in fakes and _name_pattern(real, filename=filename).search(text)
        ]
        found += [real for real in self.mapping.tokens if real in text]
        return found

    def anonymize(self, source: Path, target: Path, parsed: Parsed) -> Result:
        bom, text, codec = _decode(source.read_bytes())
        rewritten = self.rewrite(text)
        left = self.leftovers(rewritten)
        if left:
            msg = f"{source.name}: {len(left)} real name(s) or token(s) would survive"
            raise ValueError(msg)
        staged = self.workdir / target.name
        staged.write_bytes(bom + rewritten.encode(codec))
        again = _parse(self.converter, self.config, staged)
        is_summary = bool(self._summary_name_matches(rewritten)) and not again.hands
        expected = [{self.mapping.names.get(player[1], player[1]) for player in hand.players} for hand in parsed.hands]
        expected_gametypes = [hand.gametype for hand in parsed.hands]
        expected_boards = [hand.board for hand in parsed.hands]
        expected_holecards = [
            {street: self._rename_player_keys(players) for street, players in hand.holecards.items()}
            for hand in parsed.hands
        ]
        expected_discards = [
            {street: self._rename_player_keys(players) for street, players in hand.discards.items()}
            for hand in parsed.hands
        ]
        expected_winning_hands = [self._rename_player_keys(hand.winningHand) for hand in parsed.hands]
        expected_actions = [
            {
                street: [
                    (self.mapping.names.get(action[0], action[0]), *action[1:])
                    if isinstance(action, tuple) and action
                    else action
                    for action in actions
                ]
                for street, actions in hand.actions.items()
            }
            for hand in parsed.hands
        ]
        no_failed_hands = not again.failed or is_summary
        same_players = [{player[1] for player in hand.players} for hand in again.hands] == expected
        same_seated_players = again.seated == [self.mapping.names.get(name, name) for name in parsed.seated]
        expected_seats = [
            [(seat, self.mapping.names.get(name, name)) for seat, name in hand]
            for hand in parsed.seat_evidence
        ]
        same_seats = again.seat_evidence == expected_seats
        same_gametypes = [hand.gametype for hand in again.hands] == expected_gametypes
        same_actions = [hand.actions for hand in again.hands] == expected_actions
        same_boards = [hand.board for hand in again.hands] == expected_boards
        same_holecards = [hand.holecards for hand in again.hands] == expected_holecards
        same_discards = [hand.discards for hand in again.hands] == expected_discards
        same_winning_hands = [hand.winningHand for hand in again.hands] == expected_winning_hands
        if not all(
            (
                no_failed_hands,
                same_players,
                same_seated_players,
                same_seats,
                same_gametypes,
                same_actions,
                same_boards,
                same_holecards,
                same_discards,
                same_winning_hands,
            )
        ):
            msg = f"{source.name}: the anonymised file no longer parses into the same hands, players, game types, actions and cards"
            raise ValueError(msg)
        return Result(source, target, len(again.hands))


def anonymize_text(text: str, room: str, names: Iterable[str], hero: str | None = None) -> tuple[str, list[str]]:
    """Anonymize one hand with the same name and token rules as the fixture CLI.

    The Parser Debugger can also save a hand the converter refuses, so it cannot
    use :meth:`Anonymizer.collect`'s parse-and-round-trip verification. It still
    shares the CLI's collision-safe aliases, room-specific summary/event names,
    account-token rewriting, and leftover scan. The caller must review the
    returned text before committing a fixture.
    """
    mapping = Mapping()
    known_names = dict.fromkeys(str(name).strip() for name in names if name and str(name).strip())
    extras = ROOMS.get(room, RoomExtras())
    discovered = []
    for pattern in extras.summary_names + extras.event_names:
        for match in pattern.finditer(text):
            name = match.group("NAME")
            stripped = name
            if pattern in extras.summary_names and extras.token is not None:
                stripped = re.sub(rf"\[{extras.token.pattern}\]$", "", name)
            discovered.append((stripped, stripped == hero or stripped != name))
    mapping.reserved_names.update(known_names)
    mapping.reserved_names.update(name for name, _ in discovered)
    mapping.reserved_heroes.update(name for name, is_hero in discovered if is_hero)
    for name in known_names:
        mapping.add_name(name, hero=name == hero)
    for name, is_hero in discovered:
        mapping.add_name(name, hero=is_hero)
    if extras.token is not None:
        mapping.reserve_tokens(match.group("TOKEN") for match in extras.token.finditer(text))
        for match in extras.token.finditer(text):
            mapping.add_token(match.group("TOKEN"), extras.fake_token)

    anonymizer = object.__new__(Anonymizer)
    anonymizer.mapping = mapping
    rewritten = anonymizer.rewrite(text)
    return rewritten, anonymizer.leftovers(rewritten)


def _inputs(paths: Iterable[Path]) -> list[Path]:
    files: list[Path] = []
    for path in paths:
        if path.is_dir():
            files += sorted(p for p in path.rglob("*") if p.is_file() and p.suffix.lower() in (".txt", ".xml"))
        elif path.is_file():
            files.append(path)
        else:
            msg = f"no such file or folder: {path}"
            raise SystemExit(msg)
    return files


def _inside_repo(path: Path) -> bool:
    try:
        path.resolve().relative_to(REPO)
    except ValueError:
        return False
    return True


def check_hand_consistency(parsed: Iterable[Parsed]) -> None:
    """Refuse two different hands sharing one source ID across a batch.

    A repeated source ID can be a duplicate export. Conflicting game or
    tournament identities cannot describe the same hand.
    """
    hand_identities: dict[str, tuple[object, ...]] = {}
    hand_records: dict[str, Hand] = {}
    for parsed_result in parsed:
        for hand in parsed_result.hands:
            identity = (hand.tourNo, hand.gametype)
            if hand_identities.setdefault(str(hand.handid), identity) != identity:
                raise ValueError("a source hand ID has conflicting game or tournament identities")
            previous = hand_records.setdefault(str(hand.handid), hand)
            if previous is not hand and any(
                getattr(previous, field) != getattr(hand, field)
                for field in (
                    "players",
                    "actions",
                    "board",
                    "holecards",
                    "discards",
                    "collectees",
                    "collected",
                    "winningHand",
                )
            ):
                raise ValueError("a source hand ID has conflicting hand contents")


def run(room: str, inputs: list[Path], out: Path, map_path: Path, hero: str | None = None) -> list[Result]:
    """Anonymise ``inputs`` into ``out``; writes nothing unless every file passes."""
    if _inside_repo(map_path):
        msg = f"the mapping undoes the anonymisation: keep it outside the repository, not at {map_path}"
        raise SystemExit(msg)
    files = _inputs(inputs)
    mapping = Mapping.load(map_path)
    with tempfile.TemporaryDirectory() as tmp:
        anonymizer = Anonymizer(room, mapping, Path(tmp))
        prepared = {path: anonymizer.reserve_input(path) for path in files}
        parsed = {path: anonymizer._collect_prepared(path, hero, prepared[path]) for path in files}
        check_hand_consistency(parsed.values())
        results = []
        for path in files:
            name = anonymizer.rewrite(path.name, filename=True)
            left = anonymizer.leftovers(name, filename=True)
            if left:
                msg = f"{path.name}: {len(left)} real name(s) or token(s) would survive in the output file name"
                raise ValueError(msg)
            results.append(anonymizer.anonymize(path, out / name, parsed[path]))
        if len({result.target for result in results}) != len(results):
            raise SystemExit("two inputs would be written to the same file name")
        out.mkdir(parents=True, exist_ok=True)
        for result in results:
            shutil.copyfile(Path(tmp) / result.target.name, result.target)
    mapping.save(map_path)
    return results


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("inputs", nargs="+", type=Path, help="hand-history files or folders (.txt, .xml)")
    parser.add_argument("--room", required=True, help="the fpdb converter's name, e.g. Unibet, Winamax, PokerStars")
    parser.add_argument("--out", required=True, type=Path, help="folder the anonymised files are written to")
    parser.add_argument("--map", required=True, type=Path, help="real-to-fake mapping (JSON), outside the repository")
    parser.add_argument("--hero", help="the hero's real name, when the files do not say")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        results = run(args.room, args.inputs, args.out, args.map.expanduser(), args.hero)
    except ValueError as error:
        print(f"Nothing written: {error}", file=sys.stderr)
        return 1
    for result in results:
        print(f"{result.hands:>5} hands  {result.source.name} -> {result.target}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
