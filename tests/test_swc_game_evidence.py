"""Evidence reports must keep unknown games unclassified and omit identities."""

import json
from datetime import UTC, datetime

from fpdb_3_legacy import swc_native_capture as native
from tests.helpers.swc_native_payloads import native_seat_block


def test_unannounced_evidence_requires_a_show_and_nonoverlapping_board(monkeypatch):
    def player(seat, cards):
        return native.NativePlayerIdentity(
            player_id=seat + 1,
            name=f"Player{seat}",
            seat_idx=seat,
            state_block=native_seat_block(cards=bytes([len(cards), *cards])),
        )

    board = tuple(native.card_id_to_str(i) for i in range(5))
    snapshot = native.NativeGameStateSnapshot(
        captured_at=datetime.now(UTC),
        table_id=1,
        hand_id=2,
        round_number=5,
        players=(player(0, range(10, 16)), player(1, range(5, 11)), player(2, range(20, 24))),
        raw_payload=b"",
    )
    monkeypatch.setattr(native, "extract_native_boards", lambda *_: (board,))
    steps = [
        {
            "native_events": [
                {"type_code": 9, "action_code": 10, "native_index": 0},
                {"type_code": 9, "action_code": 10, "native_index": 1},
            ]
        }
    ]
    assert native._native_unannounced_game_evidence([snapshot], steps) == {
        "board_candidate_sizes": [5],
        "shown_card_counts": [6],
    }


def test_aggregate_report_omits_identity_fields():
    hand = {
        "game": {"category": "unknown", "base": "unknown"},
        "metadata": {
            "importability": {},
            "unannounced_game_evidence": {
                "board_candidate_sizes": [5],
                "shown_card_counts": [6],
            },
        },
        "hand_id": 987654,
        "table_name": "PrivateTable",
        "collections": [{"player": "PrivatePlayer"}],
    }
    report = native.summarize_native_game_evidence([hand])
    assert report["unknown"]["shown_6_card_hands"] == 1
    assert report["unknown"]["importable"] == 0
    serialized = json.dumps(report)
    assert all(value not in serialized for value in ("987654", "PrivateTable", "PrivatePlayer"))


def test_report_tolerates_a_partially_written_live_archive(tmp_path, capsys):
    archive = tmp_path / "live.raw"
    archive.write_bytes(
        native._HEADER.pack(native._MAGIC, native._VERSION, 0, 0, 20013, 0, 4, 0) + b"\x02\0hi" + b"partial"
    )
    assert native.print_native_game_evidence(archive) == 0
    assert json.loads(capsys.readouterr().out) == {}
