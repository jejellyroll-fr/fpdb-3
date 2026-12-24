"""A-5 observations are distinct from unproven room betting rights."""

from pathlib import Path
from shutil import copyfile
from types import SimpleNamespace

import pytest

from fpdb_3_legacy.draw_advantage import summarize_heads_up_draw_decisions
from fpdb_3_legacy.draw_response_advantage import classify_raise_pat_vs_draw
from fpdb_3_legacy.fixed_limit_profiles import resolve_fixed_limit_profile

ROOT = Path(__file__).resolve().parents[1]


def test_a5_never_inherits_pokerstars_27_rules():
    game = {"type": "ring", "base": "draw", "category": "27_3draw", "limitType": "fl", "bb": "0.10"}
    control = resolve_fixed_limit_profile(SimpleNamespace(sitename="PokerStars.COM", gametype=game))
    assert control is not None and control.variant == "27_3draw"
    a5 = SimpleNamespace(sitename="PokerStars.COM", gametype={**game, "category": "a5_3draw"})
    assert resolve_fixed_limit_profile(a5) is None


@pytest.mark.parametrize(
    ("room", "path"),
    [
        ("KingsClub", "regression-test-files/cash/KingsClub/Draw/A5-3-Draw-Limit-USD-44-88-202010.txt"),
        ("Fulltilt", "regression-test-files/cash/FTP/Draw/A5-3-Draw-Limit-USD-0.05-0.10-201104.Sample.txt"),
        ("Merge", "regression-test-files/cash/Merge/Draw/A5-3-Draw-Limit-USD-0.50-1-201105.Sample.txt"),
    ],
)
def test_native_a5_history_does_not_establish_a_room_rule_profile(tmp_path, room, path):
    from fpdb_3_legacy.Configuration import Config
    from fpdb_3_legacy.FulltiltToFpdb import Fulltilt
    from fpdb_3_legacy.KingsClubToFpdb import KingsClub
    from fpdb_3_legacy.MergeToFpdb import Merge

    config_path = tmp_path / "HUD_config.xml"
    copyfile(ROOT / "HUD_config.xml.example", config_path)
    config = Config(file=str(config_path))
    parser = {"KingsClub": KingsClub, "Fulltilt": Fulltilt, "Merge": Merge}[room]
    hands = parser(config=config, in_path=str(ROOT / path), autostart=True).getProcessedHands()
    assert hands
    assert all(hand.gametype["category"] == "a5_3draw" for hand in hands)
    assert all(resolve_fixed_limit_profile(hand) is None for hand in hands)


def test_a5_observed_folds_do_not_require_raise_rights():
    context = SimpleNamespace(
        player_id="Hero",
        variant="a5_td",
        draw_number=2,
        cards_drawn=1,
        opponent_cards_drawn=(("B", 0),),
        opponent_draw_rounds=(("B", 2),),
        active_opponents=("B",),
        opponents_able_to_respond=("B",),
        can_check=False,
        can_bet=False,
        can_raise=None,
        can_call=None,
        can_fold=None,
        to_call=1,
        facing_action="bets",
        facing_player="B",
        rule_version="UNKNOWN",
        action_no=4,
        prior_actions=(),
    )
    actions = [
        (context, action) for action, count in (("folds", 40), ("calls", 40), ("raises", 20)) for _ in range(count)
    ]
    counts = summarize_heads_up_draw_decisions(actions)["a5_td"]["fold_vs_pat"]
    assert counts == {"numerator": 40, "denominator": 100, "unknown": 0, "unsupported": 0}

    context.cards_drawn = 0
    context.opponent_cards_drawn = (("B", 2),)
    result = classify_raise_pat_vs_draw(context, "raises")
    assert not result.eligible
    assert result.reason == "unknown_raise_eligibility"


@pytest.mark.parametrize(
    ("site", "path"),
    [
        ("KingsClub", "regression-test-files/cash/KingsClub/Draw/A5-3-Draw-Limit-USD-44-88-202010.txt"),
        ("Fulltilt", "regression-test-files/cash/FTP/Draw/A5-3-Draw-Limit-USD-0.05-0.10-201104.Sample.txt"),
        ("Merge", "regression-test-files/cash/Merge/Draw/A5-3-Draw-Limit-USD-0.50-1-201105.Sample.txt"),
    ],
)
def test_native_a5_persistence_keeps_unproven_raise_rights_unknown(tmp_path, site, path):
    from fpdb_3_legacy.Configuration import Config
    from fpdb_3_legacy.Database import Database
    from fpdb_3_legacy.Importer import Importer
    from fpdb_3_legacy.research_draw_advantage import run_draw_advantage_research

    config_path = tmp_path / "HUD_config.xml"
    copyfile(ROOT / "HUD_config.xml.example", config_path)
    if site == "Fulltilt":
        # Register the existing historical parser explicitly in the isolated
        # config. The distributed example has no Fulltilt converter binding.
        xml = config_path.read_text(encoding="utf-8")
        assert "<hhcs>" in xml
        config_path.write_text(
            xml.replace("<hhcs>", '<hhcs>\n        <hhc site="Fulltilt" converter="FulltiltToFpdb"/>', 1),
            encoding="utf-8",
        )
    config = Config(file=str(config_path))
    db_file = str(tmp_path / "a5.sqlite3")
    params = config.get_db_parameters()
    params.update(
        {
            "db-host": "localhost",
            "db-server": "sqlite",
            "db-port": 5432,
            "db-name": db_file,
            "db-user": "test",
            "db-password": "test",
            "db-backend": 4,
            "db-databaseName": db_file,
            "db-path": "",
        }
    )
    config.get_db_parameters = lambda: params
    db = Database(config)
    try:
        db.recreate_tables()
        importer = Importer(caller=None, settings={"testData": False, "threads": 1}, config=config, sql=None)
        importer.database = db
        assert importer.addImportFile(str(ROOT / path), site)
        assert importer.runImport()[0] > 0
        report = run_draw_advantage_research(db, {})
        assert report.coverage["candidate_hands"] > 0
        if site == "Fulltilt":
            # This one-hand sample ends before the first draw.
            assert not report.rates
            assert not report.decision_ledger
        else:
            assert {rate.variant for rate in report.rates} == {"a5_3draw"}
            assert {"raise_pat_vs_draw", "check_raise_draw_disadvantage"} <= {rate.metric for rate in report.rates}
        for rate in report.rates:
            if rate.metric in {"raise_pat_vs_draw", "check_raise_draw_disadvantage"}:
                assert rate.denominator == 0
                assert rate.rate is None
        assert all(row["rule_version"] == "UNKNOWN" for row in report.decision_ledger)
    finally:
        db.disconnect()
