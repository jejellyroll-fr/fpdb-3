"""The batch engine: staging, fail-closed rules and the two profiles (#1626).

The privacy policy, identity and integrity stages are replaced by small doubles,
so this file tests the engine's own rules; each stage has its own tests. The
PokerStars converter is the real one.
"""

# An assertion names the empty value it expects.
# pylint: disable=use-implicit-booleaness-not-comparison

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import sys
import types
from datetime import timedelta
from pathlib import Path

import pytest

from fpdb_3_legacy import Configuration, anonymize_hh
from fpdb_3_legacy.Exceptions import FpdbHandSkipped
from fpdb_3_legacy.Hand import Hand
from fpdb_3_legacy.HandHistoryConverter import HandHistoryConverter
from fpdb_3_legacy.hh_batch import engine, inventory, staging
from fpdb_3_legacy.hh_batch.contracts import (
    BatchError,
    BatchOptions,
    FileState,
    Finding,
    IdentityPlan,
    InputStatus,
    Profile,
    Severity,
    SourceFacts,
    TransformOutput,
)
from tests.helpers.hh_synthetic import HAND_IDS, HORSE_TRANSCRIPT, PLAYERS, TOURNAMENT_ID

ALIASES = {"Alice": "anonone", "Bob": "anontwo", "Charlie": "Hero", "David": "anonfour", "Emma": "anonfive"}
FIXTURE = BatchOptions(profile=Profile.DEVELOPER_FIXTURE, room="PokerStars")
SUMMARY = "PokerStars Tournament #9900000001, HORSE Limit\nBuy-In: $10.00/$1.00 USD\n"
SECOND_TRANSCRIPT = HORSE_TRANSCRIPT.replace("12:0", "13:0")


class FakePolicy:
    """Just enough of a room policy: seats in, names and identifiers replaced."""

    room = "PokerStars"
    proposed_name = ""

    def supports(self, text: str) -> bool:
        return "PokerStars Hand #" in text

    def scan(self, text: str, file_ordinal: int) -> SourceFacts:
        if text.startswith("PokerStars Tournament #"):
            finding = Finding("privacy.summary_unsupported", Severity.BLOCKER, file_ordinal)
            return SourceFacts(findings=(finding,), kind="summary")
        hands = re.split(r"(?=PokerStars Hand #)", text)[1:]
        seats = tuple(
            tuple((int(seat), name) for seat, name in re.findall(r"Seat (\d): (\w+) \(\d+ in chips", hand))
            for hand in hands
        )
        return SourceFacts(
            seats=seats,
            names=tuple(dict.fromkeys(name for hand in seats for _, name in hand)),
            ids={
                "hand": tuple(re.findall(r"Hand #(\d+)", text)),
                "tournament": tuple(re.findall(r"Tournament #(\d+)", text)),
            },
            hands=len(hands),
        )

    def check_identifiers(self, facts) -> list[Finding]:
        del facts
        return []

    def converter_view(self, text: str) -> str:
        return text

    def transform(self, text, context, file_ordinal) -> TransformOutput:
        for real, alias in context.identities.aliases.items():
            text = re.sub(rf"\b{real}\b", alias, text)
        hands = context.ids.tables.setdefault("hand", {})
        for source in re.findall(r"Hand #(\d+)", text):
            hands.setdefault(source, str(100 + len(hands)))
            text = text.replace(f"Hand #{source}", f"Hand #{hands[source]}")
        context.ids.tables.setdefault("tournament", {})[TOURNAMENT_ID] = "7700000001"
        text = text.replace(TOURNAMENT_ID, "7700000001")
        name = self.proposed_name or f"transcript-{file_ordinal:04d}.txt"
        return TransformOutput(text, name, masked={"player_names": 5}, retained=("cards",))


def fake_identities(facts, converted, *, hero_override=None, existing_aliases=None, existing_site=None, file_ordinals=None):
    del existing_aliases, existing_site, file_ordinals
    names = dict.fromkeys(name for source in facts for name in source.names)
    hero = hero_override or next((hand.hero for hands in converted for hand in hands if hand.hero), None)
    return IdentityPlan(aliases={name: ALIASES.get(name, f"other{len(name)}") for name in names}, hero=hero)


@pytest.fixture
def stages(monkeypatch):
    """Install the doubles; a test changes one by assigning an attribute."""
    policy = FakePolicy()
    modules = {
        "policies": types.SimpleNamespace(
            policy_for=lambda room: policy if room == "PokerStars" else None,
            decode_source=lambda raw: raw.decode("utf-8"),
            encode_output=lambda text: text.encode("utf-8"),
        ),
        "identity": types.SimpleNamespace(resolve_identities=fake_identities),
        "integrity": types.SimpleNamespace(
            verify_file=lambda *args, **kwargs: [], verify_batch=lambda *args, **kwargs: []
        ),
    }
    for name, module in modules.items():
        monkeypatch.setitem(sys.modules, f"fpdb_3_legacy.hh_batch.{name}", module)
    return types.SimpleNamespace(policy=policy, **modules)


def write(path: Path, content: str | bytes = HORSE_TRANSCRIPT) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content if isinstance(content, bytes) else content.encode("utf-8"))
    return path


def preview(tmp_path: Path, *paths: Path, options: BatchOptions | None = None, staging: str = "staging", **callbacks):
    return engine.build_preview(paths or [tmp_path / "in"], options or BatchOptions(), tmp_path / staging, **callbacks)


def outputs(result) -> list[str]:
    return sorted(path.name for path in (result.staging_dir / "out").iterdir())


def codes(result) -> set[str]:
    report = result.report
    return {f.code for f in report.findings} | {f.code for file in report.files for f in file.findings}


def states(result) -> list[FileState]:
    return [file.state for file in result.report.files]


# Contributor profile


@pytest.mark.usefixtures("stages")
def test_a_validated_batch_is_staged_and_the_sources_are_untouched(tmp_path: Path) -> None:
    source = write(tmp_path / "in" / "Alice_session.txt")
    before = source.read_bytes()
    add_player = Hand.addPlayer
    seen = []

    result = preview(tmp_path, progress=seen.append)

    report = result.report
    assert report.ready
    assert outputs(result) == ["transcript-0001.txt"]
    (file,) = report.files
    assert (file.state, file.hands, file.room, file.kind) == (FileState.VALIDATED, 3, "PokerStars", "transcript")
    assert file.games == ("holdem", "omahahilo", "studhi")
    data = (result.staging_dir / "out" / file.output_name).read_bytes()
    assert not any(value in data.decode() for value in (*PLAYERS, TOURNAMENT_ID, *HAND_IDS))
    assert result.output_sha256 == {file.ordinal: hashlib.sha256(data).hexdigest()}
    assert [(e.file_ordinal, e.hand_ordinal, e.game) for e in result.hands] == [
        (1, 1, "studhi"),
        (1, 2, "holdem"),
        (1, 3, "omahahilo"),
    ]
    assert result.hero == "Charlie"
    assert result.time_shift < timedelta(0)
    assert result.time_shift % timedelta(weeks=1) == timedelta(0)
    assert result.mapping["names"] == ALIASES
    assert set(result.mapping["hand"]) == set(HAND_IDS)
    assert result.mapping["time_shift"] == {"s": str(int(result.time_shift.total_seconds()))}
    assert report.masked == {"player_names": 5}
    assert report.retained == ("cards",)
    assert {p.stage for p in seen} == {"scan", "identity", "transform", "preview", "validate"}
    assert sorted(p.name for p in result.staging_dir.iterdir()) == ["out"]
    assert source.read_bytes() == before
    assert Hand.addPlayer is add_player
    for secret in (*PLAYERS, str(tmp_path), "Alice_session", TOURNAMENT_ID):
        assert secret not in repr(report)
        assert secret not in repr(result)


@pytest.mark.usefixtures("stages")
def test_a_byte_order_mark_and_windows_line_endings_are_read(tmp_path: Path) -> None:
    write(tmp_path / "in" / "a.txt", b"\xef\xbb\xbf" + HORSE_TRANSCRIPT.replace("\n", "\r\n").encode())

    result = preview(tmp_path)

    assert result.report.ready
    assert result.report.files[0].hands == 3


@pytest.mark.usefixtures("stages")
@pytest.mark.parametrize(
    ("module", "code"),
    [
        ("policies", "privacy.module_unavailable"),
        ("identity", "identity.module_unavailable"),
        ("integrity", "integrity.module_unavailable"),
    ],
)
def test_a_missing_stage_blocks_instead_of_passing(tmp_path: Path, monkeypatch, module, code) -> None:
    write(tmp_path / "in" / "a.txt")
    monkeypatch.setitem(sys.modules, f"fpdb_3_legacy.hh_batch.{module}", None)

    result = preview(tmp_path)

    assert not result.report.ready
    assert [f.code for f in result.report.findings] == [code]
    assert outputs(result) == []
    assert "inventory.not_validated" in codes(result)


@pytest.mark.usefixtures("stages")
def test_a_bad_hand_late_in_a_file_rejects_the_file(tmp_path: Path) -> None:
    write(tmp_path / "in" / "a.txt")
    write(tmp_path / "in" / "b.txt", HORSE_TRANSCRIPT + "PokerStars Hand #880000000009: nonsense that is long enough\n")

    result = preview(tmp_path)

    assert not result.report.ready
    assert states(result) == [FileState.VALIDATED, FileState.REJECTED]
    assert "integrity.converter_rejected_hands" in codes(result)
    assert outputs(result) == ["transcript-0001.txt"]


@pytest.mark.usefixtures("stages")
def test_a_hand_the_converter_skips_rejects_the_file(tmp_path: Path, monkeypatch) -> None:
    write(tmp_path / "in" / "a.txt")
    process = HandHistoryConverter.processHand

    def skip_holdem(self, text):
        if "Hold'em" in text:
            raise FpdbHandSkipped
        return process(self, text)

    monkeypatch.setattr(HandHistoryConverter, "processHand", skip_holdem)

    result = preview(tmp_path)

    assert states(result) == [FileState.REJECTED]
    assert "integrity.converter_rejected_hands" in codes(result)
    assert outputs(result) == []


def test_a_hand_count_the_converter_disagrees_with_rejects_the_file(tmp_path: Path, stages, monkeypatch) -> None:
    write(tmp_path / "in" / "a.txt")
    scan = stages.policy.scan

    def one_more(text, ordinal):
        facts = scan(text, ordinal)
        return SourceFacts(facts.seats, facts.names, facts.ids, facts.hands + 1)

    monkeypatch.setattr(stages.policy, "scan", one_more)

    result = preview(tmp_path)

    assert states(result) == [FileState.REJECTED]
    assert "integrity.hand_count_mismatch" in codes(result)


def test_a_transcript_without_hands_is_rejected(tmp_path: Path, stages, monkeypatch) -> None:
    write(tmp_path / "in" / "a.txt")
    monkeypatch.setattr(stages.policy, "scan", lambda text, ordinal: SourceFacts())

    result = preview(tmp_path)

    assert "integrity.no_hands" in codes(result)
    assert not result.report.ready


def test_seats_that_were_not_read_block_the_contributor_profile(tmp_path: Path, stages) -> None:
    write(tmp_path / "in" / "a.txt")

    def unscanned(facts, converted, **kwargs):
        del kwargs
        plan = fake_identities(facts, converted)
        finding = Finding("identity.source_seats_unavailable", Severity.INFO, 1)
        return IdentityPlan(plan.aliases, plan.hero, (finding,))

    stages.identity.resolve_identities = unscanned

    result = preview(tmp_path)

    assert not result.report.ready
    assert outputs(result) == []


def test_an_exception_message_never_reaches_the_report_or_the_log(
    tmp_path: Path, stages, monkeypatch, caplog: pytest.LogCaptureFixture
) -> None:
    write(tmp_path / "in" / "a.txt")

    def explode(*args, **kwargs):
        raise ValueError("Alice said something in /home/Alice")

    monkeypatch.setattr(stages.policy, "transform", explode)
    with caplog.at_level(logging.DEBUG):
        result = preview(tmp_path)

    assert "privacy.transform_failed" in codes(result)
    assert "Alice" not in repr(result.report)
    assert "Alice" not in caplog.text
    assert logging.root.manager.disable == logging.NOTSET


def test_a_broken_stage_ends_the_run_with_a_code_and_no_output(tmp_path: Path, stages) -> None:
    write(tmp_path / "in" / "a.txt")

    def explode(*args, **kwargs):
        raise RuntimeError("Alice")

    stages.identity.resolve_identities = explode

    with pytest.raises(BatchError) as caught:
        preview(tmp_path)

    assert caught.value.code == "worker.engine_failed"
    assert caught.value.__suppress_context__
    assert list((tmp_path / "staging" / "out").iterdir()) == []
    assert not (tmp_path / "staging" / "work").exists()


@pytest.mark.usefixtures("stages")
@pytest.mark.parametrize("stop_after", [0, 4, 9, 14])
def test_cancelling_at_any_point_leaves_no_output(tmp_path: Path, stop_after: int) -> None:
    write(tmp_path / "in" / "a.txt")
    write(tmp_path / "in" / "b.txt", SECOND_TRANSCRIPT)
    calls = []

    def cancel() -> bool:
        calls.append(1)
        return len(calls) > stop_after

    result = preview(tmp_path, should_cancel=cancel)

    assert result.report.cancelled
    assert not result.report.ready
    assert outputs(result) == []
    assert not (result.staging_dir / "work").exists()
    assert FileState.VALIDATED not in states(result)
    assert logging.root.manager.disable == logging.NOTSET


@pytest.mark.usefixtures("stages")
def test_a_retry_in_a_fresh_folder_succeeds_and_a_used_one_is_refused(tmp_path: Path) -> None:
    write(tmp_path / "in" / "a.txt")
    first = preview(tmp_path)

    with pytest.raises(BatchError, match="worker.staging_not_empty"):
        preview(tmp_path)
    second = preview(tmp_path, staging="again")

    assert outputs(first) == outputs(second)
    assert second.report.ready


@pytest.mark.usefixtures("stages")
def test_a_source_changed_after_the_inventory_is_rejected(tmp_path: Path) -> None:
    source = write(tmp_path / "in" / "a.txt")

    def change(progress) -> None:
        if progress.stage == "scan" and progress.done == 0:
            source.write_bytes(HORSE_TRANSCRIPT.replace("Alice", "Zoe").encode())

    result = preview(tmp_path, progress=change)

    assert "inventory.source_changed" in codes(result)
    assert not result.report.ready
    assert outputs(result) == []


def test_output_names_differing_only_in_case_are_made_distinct(tmp_path: Path, stages, monkeypatch) -> None:
    write(tmp_path / "in" / "a.txt")
    write(tmp_path / "in" / "b.txt", SECOND_TRANSCRIPT)
    names = iter(["Same.txt", "same.txt"])
    transform = stages.policy.transform

    def renaming(text, context, ordinal):
        stages.policy.proposed_name = next(names)
        return transform(text, context, ordinal)

    monkeypatch.setattr(stages.policy, "transform", renaming)

    result = preview(tmp_path)

    assert result.report.ready
    assert [file.output_name for file in result.report.files] == ["Same.txt", "same-2.txt"]


def test_output_name_key_normalizes_after_casefold() -> None:
    from fpdb_3_legacy.hh_batch.staging import output_name_key

    assert output_name_key("ϊ\u0301.txt") == output_name_key("Ϊ\u0301.txt")


def test_canonically_equivalent_output_names_are_made_distinct(tmp_path: Path, stages, monkeypatch) -> None:
    write(tmp_path / "in" / "a.txt")
    write(tmp_path / "in" / "b.txt", SECOND_TRANSCRIPT)
    names = iter(["Café.txt", "Cafe\u0301.txt"])
    transform = stages.policy.transform

    def renaming(text, context, ordinal):
        stages.policy.proposed_name = next(names)
        return transform(text, context, ordinal)

    monkeypatch.setattr(stages.policy, "transform", renaming)
    result = preview(tmp_path)

    assert result.report.ready
    assert [file.output_name for file in result.report.files] == ["Café.txt", "Cafe\u0301-2.txt"]
    from fpdb_3_legacy.hh_batch.staging import read_validated_outputs

    assert len(read_validated_outputs(result)) == 2


@pytest.mark.parametrize(
    "name", ["../escape.txt", "sub/dir.txt", "..\\escape.txt", ".hidden", "Alice.txt", f"T{TOURNAMENT_ID}.txt"]
)
def test_an_output_name_that_escapes_or_identifies_is_refused(tmp_path: Path, stages, name: str) -> None:
    write(tmp_path / "in" / "a.txt")
    stages.policy.proposed_name = name

    result = preview(tmp_path)

    assert "privacy.unsafe_output_name" in codes(result)
    assert outputs(result) == []
    assert not (tmp_path / "staging" / "escape.txt").exists()


def test_an_integrity_blocker_removes_the_output(tmp_path: Path, stages) -> None:
    write(tmp_path / "in" / "a.txt")
    seen = {}

    def refuse(before, after, context, *, before_text, after_text, file_ordinal):
        del context
        seen.update(before=len(before), after=len(after), changed=before_text != after_text)
        return [Finding("integrity.action_changed", Severity.BLOCKER, file_ordinal, 0)]

    stages.integrity.verify_file = refuse

    result = preview(tmp_path)

    assert seen == {"before": 3, "after": 3, "changed": True}
    assert states(result) == [FileState.REJECTED]
    assert outputs(result) == []
    assert result.hands == ()


def test_cross_file_findings_are_the_batch_s_and_block_it(tmp_path: Path, stages) -> None:
    write(tmp_path / "in" / "a.txt")
    stages.integrity.verify_batch = lambda files, context: [
        Finding("integrity.summary_unmatched", Severity.BLOCKER, files[0][4])
    ]

    result = preview(tmp_path)

    assert [f.code for f in result.report.findings] == ["integrity.summary_unmatched"]
    assert not result.report.ready


def test_identity_blockers_and_unmapped_names_stop_before_any_output(tmp_path: Path, stages) -> None:
    write(tmp_path / "in" / "a.txt")
    stages.identity.resolve_identities = lambda *args, **kwargs: IdentityPlan(
        aliases={"Alice": "x"}, findings=(Finding("identity.ambiguous_hero", Severity.BLOCKER, 1),)
    )

    result = preview(tmp_path)

    assert {"identity.ambiguous_hero", "identity.unmapped_name", "inventory.not_validated"} <= codes(result)
    assert outputs(result) == []


@pytest.mark.usefixtures("stages")
def test_a_supported_file_the_contributor_profile_cannot_take_blocks(tmp_path: Path) -> None:
    write(tmp_path / "in" / "a.txt")
    write(tmp_path / "in" / "b.txt", "Winamax Poker - Tournament summary : Synthetic(99000002)\nPlayer : Alice\n")

    result = preview(tmp_path)

    assert not result.report.ready
    assert "privacy.room_not_supported" in codes(result)
    assert states(result) == [FileState.VALIDATED, FileState.REJECTED]


@pytest.mark.usefixtures("stages")
def test_a_summary_without_a_policy_and_stray_files_are_left_out_without_blocking(tmp_path: Path) -> None:
    write(tmp_path / "in" / "a.txt")
    write(tmp_path / "in" / "b.txt")
    write(tmp_path / "in" / "c.txt", SUMMARY)
    write(tmp_path / "in" / "d.txt", "shopping list\n")
    write(tmp_path / "in" / "e.txt", "")

    result = preview(tmp_path)

    assert result.report.ready
    assert states(result) == [FileState.VALIDATED] + [FileState.SKIPPED] * 4
    assert [item.status for item in result.items] == [
        InputStatus.SUPPORTED,
        InputStatus.DUPLICATE,
        InputStatus.UNSUPPORTED,
        InputStatus.UNSUPPORTED,
        InputStatus.EMPTY,
    ]
    assert {
        "inventory.duplicate_content",
        "privacy.summary_unsupported",
        "inventory.unknown_format",
        "inventory.empty",
    } <= codes(result)


@pytest.mark.usefixtures("stages")
def test_a_staging_folder_inside_the_input_is_not_read(tmp_path: Path) -> None:
    write(tmp_path / "in" / "a.txt")
    write(tmp_path / "in" / "staging" / "kept" / "old.txt")

    result = preview(tmp_path, staging="in/staging")

    assert result.report.ready
    assert [item.path.name for item in result.items] == ["a.txt", "staging"]


@pytest.mark.usefixtures("stages")
def test_a_stored_mapping_is_reused(tmp_path: Path) -> None:
    write(tmp_path / "in" / "a.txt")
    mapping = write(
        tmp_path / "map.json",
        json.dumps(
            {
                "format": staging.MAPPING_FORMAT,
                "names": {"Zoe": "anonnine"},
                "hand": {"1": "100"},
                "time_shift": {"s": "-1209600"},
            }
        ),
    )

    result = preview(tmp_path, options=BatchOptions(mapping_path=mapping))

    assert result.time_shift == timedelta(weeks=-2)
    assert result.mapping["names"] == {"Zoe": "anonnine", **ALIASES}
    assert result.mapping["hand"]["1"] == "100"


@pytest.mark.usefixtures("stages")
@pytest.mark.parametrize("damaged", ["{", "[]", '{"names": {"a": 1}}', '{"names": {}, "tokens": {}}'])
def test_a_damaged_mapping_blocks_and_is_left_alone(tmp_path: Path, damaged: str) -> None:
    write(tmp_path / "in" / "a.txt")
    mapping = write(tmp_path / "map.json", damaged)

    result = preview(tmp_path, options=BatchOptions(mapping_path=mapping))

    assert [f.code for f in result.report.findings] == ["identity.mapping_unreadable"]
    assert not result.report.ready
    assert outputs(result) == []
    assert mapping.read_text() == damaged


# Developer fixture profile


def test_the_fixture_profile_writes_what_the_command_line_writes(tmp_path: Path, stages) -> None:
    content = b"\xef\xbb\xbf" + HORSE_TRANSCRIPT.replace("\n", "\r\n").encode()
    source = write(tmp_path / "in" / "Charlie hands.txt", content)
    anonymize_hh.run("PokerStars", [source], tmp_path / "cli", tmp_path / "cli.json")
    checked = {}

    def verify(before, after, context, *, before_text, after_text, file_ordinal):
        del after_text, before_text, file_ordinal
        tables = context.ids.tables
        checked.update(hands=(len(before), len(after)), hero=context.identities.hero, ids=tables["hand"])
        return []

    stages.integrity.verify_file = verify

    result = preview(tmp_path, options=FIXTURE)

    assert result.report.ready
    assert outputs(result) == ["Hero hands.txt"]
    written = (result.staging_dir / "out" / "Hero hands.txt").read_bytes()
    assert written == (tmp_path / "cli" / "Hero hands.txt").read_bytes()
    stored = json.loads((tmp_path / "cli.json").read_text())
    assert (result.mapping["names"], result.mapping["tokens"]) == (stored["names"], stored["tokens"])
    assert checked == {"hands": (3, 3), "hero": "Charlie", "ids": {value: value for value in HAND_IDS}}
    assert result.hero == "Charlie"
    assert result.time_shift == timedelta(0)
    assert "privacy.developer_fixture_identifiers_retained" in codes(result)
    assert "hand_ids" in result.report.retained
    assert source.read_bytes() == content
    assert not (tmp_path / "staging" / "work").exists()


@pytest.mark.usefixtures("stages")
def test_the_fixture_profile_needs_a_known_room(tmp_path: Path) -> None:
    write(tmp_path / "in" / "a.txt")

    missing = preview(tmp_path, options=BatchOptions(profile=Profile.DEVELOPER_FIXTURE))
    unknown = preview(tmp_path, options=BatchOptions(profile=Profile.DEVELOPER_FIXTURE, room="Nowhere"), staging="x")

    assert "inventory.room_required" in codes(missing)
    assert "inventory.room_unknown" in codes(unknown)
    assert not missing.report.ready
    assert not unknown.report.ready


@pytest.mark.usefixtures("stages")
@pytest.mark.parametrize(
    "other",
    [
        # A hero nobody has met, and one who was an opponent in the first file.
        HORSE_TRANSCRIPT.replace("Charlie", "Zed"),
        HORSE_TRANSCRIPT.replace("Charlie", "Temp").replace("Alice", "Charlie").replace("Temp", "Alice"),
    ],
    ids=["new", "former_opponent"],
)
def test_two_heroes_block_the_fixture_profile(tmp_path: Path, other: str) -> None:
    write(tmp_path / "in" / "a.txt")
    write(tmp_path / "in" / "b.txt", other)

    result = preview(tmp_path, options=FIXTURE)

    assert "identity.multiple_heroes" in codes(result)
    assert not result.report.ready
    assert outputs(result) == []


def test_identity_blockers_also_stop_the_fixture_profile(tmp_path: Path, stages) -> None:
    write(tmp_path / "in" / "a.txt")
    seen = {}

    def refuse(facts, converted, **kwargs):
        del kwargs
        seen.update(facts=facts[0], hands=len(converted[0]))
        return IdentityPlan(findings=(Finding("identity.duplicate_identity", Severity.BLOCKER, 1),))

    stages.identity.resolve_identities = refuse

    result = preview(tmp_path, options=FIXTURE)

    # No policy read the raw text, and identity must not believe one did.
    assert (seen["facts"].seats, dict(seen["facts"].ids), seen["hands"]) == ((), {}, 3)
    assert set(seen["facts"].names) == set(PLAYERS)
    assert not result.report.ready
    assert outputs(result) == []


@pytest.mark.usefixtures("stages")
def test_fixture_files_that_would_share_a_name_or_cannot_be_read_are_refused(tmp_path: Path) -> None:
    write(tmp_path / "in" / "one" / "a.txt")
    write(tmp_path / "in" / "two" / "A.TXT", SECOND_TRANSCRIPT)
    write(tmp_path / "in" / "bad.txt", "PokerStars Hand #1: nonsense that is long enough to count as one\n")
    write(tmp_path / "in" / "notes.log", "not a history\n")

    result = preview(tmp_path, options=FIXTURE)

    found = {item.path.name: file.state for item, file in zip(result.items, result.report.files, strict=True)}
    assert found == {
        "a.txt": FileState.VALIDATED,
        "A.TXT": FileState.REJECTED,
        "bad.txt": FileState.REJECTED,
        "notes.log": FileState.SKIPPED,
    }
    assert {"privacy.duplicate_output_name", "integrity.converter_rejected"} <= codes(result)
    assert not result.report.ready
    assert outputs(result) == ["a.txt"]


@pytest.mark.usefixtures("stages")
def test_a_history_is_not_lost_to_its_copy_with_an_ineligible_extension(tmp_path: Path) -> None:
    write(tmp_path / "in" / "a.bak")
    write(tmp_path / "in" / "b.txt")

    result = preview(tmp_path, options=FIXTURE)

    assert outputs(result) == ["b.txt"]


@pytest.mark.usefixtures("stages")
@pytest.mark.parametrize("name", ["aux.txt", "what?.txt", "a:b.txt"])
def test_a_name_some_platform_cannot_create_is_refused_for_its_file_only(tmp_path: Path, name: str) -> None:
    if os.name == "nt":
        pytest.skip("Windows cannot create the source file")
    write(tmp_path / "in" / name)

    result = preview(tmp_path, options=FIXTURE)

    assert "privacy.unsafe_output_name" in codes(result)
    assert outputs(result) == []


def test_a_proposed_name_some_platform_cannot_create_is_refused(tmp_path: Path, stages) -> None:
    write(tmp_path / "in" / "a.txt")
    stages.policy.proposed_name = "aux.txt"

    result = preview(tmp_path)

    assert not result.report.ready
    assert "privacy.unsafe_output_name" in codes(result)


def test_a_partial_folder_that_cannot_be_journaled_is_removed(tmp_path: Path, monkeypatch) -> None:
    def fail(*_args) -> None:
        raise OSError

    monkeypatch.setattr(staging, "journal", fail)

    with pytest.raises(OSError):
        staging.make_partial_dir(tmp_path, tmp_path / "out")

    assert list(tmp_path.iterdir()) == []


def test_the_template_is_found_where_a_bundle_keeps_it_outside_the_package(tmp_path: Path, monkeypatch) -> None:
    # PyOxidizer and build_fpdb.sh ship the template outside the package.
    (tmp_path / "package").mkdir()
    (tmp_path / "HUD_config.xml.example").write_text("<FreePokerToolsConfig/>", encoding="utf-8")
    module = types.SimpleNamespace(__file__=str(tmp_path / "package" / "__init__.py"))
    monkeypatch.setattr(inventory, "fpdb_3_legacy", module)
    template = str(tmp_path / "HUD_config.xml.example")
    monkeypatch.setattr(Configuration, "_find_example_config", lambda _name: template)

    assert inventory.config_template() == Path(template)


def test_creating_a_folder_another_process_has_just_made_is_not_an_error(tmp_path: Path, monkeypatch) -> None:
    folder = tmp_path / "log"
    folder.mkdir()
    monkeypatch.setattr(Configuration.os.path, "exists", lambda _path: False)

    Configuration.check_dir(str(folder))

    assert folder.is_dir()
