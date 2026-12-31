"""Native room controls must agree with the importer and origin preview."""

from types import SimpleNamespace

import pytest

from fpdb_3_legacy.GuiBulkImport import _queue_cli_import, _validate_cli_args
from fpdb_3_legacy.hand_provenance import SourceDeclaration, SourceKind, load_hand_provenance
from fpdb_3_legacy.import_origin_preview import PreviewStatus, preview_stars_origins
from tests.test_stars_room_boundaries_2163 import history


@pytest.mark.parametrize("room", ["GGPoker", "BetPlay", "PokerStars.FR"])
def test_native_room_cli_and_preview_match_import(tmp_path, importer, fresh_db, legacy_config, room):
    source = tmp_path / "synthetic.txt"
    text = history("PokerStars" if room == "PokerStars.FR" else "Poker", 9001)
    if room == "BetPlay":
        from tests.test_evenbet_2216 import export

        text = export("Poker", 9001)
    source.write_text(text, encoding="utf-8")
    args = SimpleNamespace(
        xtables=True, filename=str(source), site="auto", declare_native_room=room,
        overwrite_regression_sidecars=False, write_regression_sidecars=False,
        accept_current_output_as_expected=False,
    )
    assert _validate_cli_args(args, None) is None
    declaration = SourceDeclaration(room, SourceKind.NATIVE)
    preview = preview_stars_origins(text, legacy_config, declaration)
    assert preview.hands[0].status == PreviewStatus.DECLARED
    assert _queue_cli_import(importer, args)
    assert importer.runImport()[0] == 1
    cursor = fresh_db.get_cursor()
    cursor.execute("SELECT id FROM Hands")
    hand_id = cursor.fetchone()[0]
    cursor.close()
    assert load_hand_provenance(fresh_db, hand_id).room == room
