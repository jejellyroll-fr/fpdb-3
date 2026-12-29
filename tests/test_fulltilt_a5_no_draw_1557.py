"""D18 is a no-exchange control, never a successful draw observation."""

import hashlib
import json
import shutil
from contextlib import closing
from pathlib import Path

from fpdb_3_legacy.FulltiltToFpdb import Fulltilt
from fpdb_3_legacy.GuiReplayer import GuiReplayer
from fpdb_3_legacy.Hand import hand_factory
from fpdb_3_legacy.replay_context import ReplayContexts, replay_handsplayers
from fpdb_3_legacy.research_draw_advantage import analyze_draw_advantage_hands, run_draw_advantage_research
from tools.corpus.run import _replay

SOURCE = Path(__file__).resolve().parents[1] / (
    "regression-test-files/cash/FTP/Draw/A5-3-Draw-Limit-USD-0.05-0.10-201104.Sample.txt"
)
SHA256 = "00e6562bc7dd9c9c54fd199d0e8eaa446ec5ed108547785f25ce3a29e2ee0346"


def test_fulltilt_no_draw_control_survives_import_and_rebuild(importer, fresh_db, legacy_config, tmp_path):
    raw = SOURCE.read_bytes()
    assert hashlib.sha256(raw).hexdigest() == SHA256
    # The archived UTF-16 file has a trailing incomplete newline byte.
    text = raw.decode("utf-16", errors="replace")
    assert text.startswith("Full Tilt Poker Game #29885220000:")
    assert "Hero raises to $0.10" in text and "Villain folds" in text
    assert "*** DRAW" not in text and "discards" not in text and "stands pat" not in text
    path = tmp_path / SOURCE.name
    shutil.copyfile(SOURCE, path)
    (parsed,) = Fulltilt(config=legacy_config, in_path=str(path), autostart=True).getProcessedHands()
    assert str(parsed.handid) == "29885220000"
    assert parsed.gametype["category"] == "a5_3draw"
    assert parsed.gametype["limitType"] == "fl"
    assert not any(parsed.actions.get(street) for street in ("DRAWONE", "DRAWTWO", "DRAWTHREE"))
    direct = analyze_draw_advantage_hands({1: parsed})
    assert not any(row["state"] == "eligible" for row in direct.decision_ledger)
    importer.addImportFile(str(path), "Fulltilt")
    assert importer.runImport()[0] == 1
    with closing(fresh_db.get_cursor()) as cursor:
        cursor.execute("SELECT id, siteHandNo FROM Hands")
        ((hand_id, external_id),) = cursor.fetchall()
    assert str(external_id) == "29885220000" and hand_id != int(external_id)

    def report():
        return run_draw_advantage_research(fresh_db, {}, load_hand=lambda hid: hand_factory(hid, legacy_config, fresh_db))

    initial = report()
    assert not any(row["state"] == "eligible" for row in initial.decision_ledger)
    restored = hand_factory(hand_id, legacy_config, fresh_db)
    status, details = _replay(restored, lambda text: text)
    assert status == "ok"
    assert not json.loads(details)["diagnostics"].get("draw_action_not_modelled", 0)
    replayer = GuiReplayer.__new__(GuiReplayer)
    replayer._format_hand_info = lambda hand: ""
    model = replayer._build_replay_model(restored)
    frames = ReplayContexts(restored, model.states, model.steps, replay_handsplayers(restored), None).all()
    assert not any(frame.last_action and frame.last_action.street in {"DRAWONE", "DRAWTWO", "DRAWTHREE"}
                   for frame in frames)
    importer.addImportFile(str(path), "Fulltilt")
    assert importer.runImport()[0] == 0
    fresh_db.rebuild_cache(None, None, "HudCache")
    assert report() == initial
