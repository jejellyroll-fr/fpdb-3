"""Independent source-ledger checks for #1497 (S10, S11 and S20).

These are pinned repository histories. Shared-seventh and split/short-stack
synthetic cases are tested separately from the native evidence.
"""

from pathlib import Path

import pytest

from fpdb_3_legacy import analytics_definitions, hud_analytics_stats
from fpdb_3_legacy.analytics_rebuild import AnalyticsRebuilder
from fpdb_3_legacy.Configuration import Config
from fpdb_3_legacy.FulltiltToFpdb import Fulltilt
from fpdb_3_legacy.iPokerToFpdb import iPoker
from fpdb_3_legacy.phh_import import import_file
from fpdb_3_legacy.WinamaxToFpdb import Winamax
from tests.helpers.declared_history import add_declared_fixture
from tests.test_stud_high_wave1 import _showdown_phh

ROOT = Path(__file__).resolve().parents[1]
WINAMAX = ROOT / "regression-test-files/cash/Winamax/Stud"
IPOKER = ROOT / "regression-test-files/cash/iPoker/Stud"
FTP = ROOT / "regression-test-files/tour/FTP/Stud"
WIN7 = "stud7_final_street_call_win_frequency_v1"
WIN5 = "stud5_final_street_call_win_frequency_v1"

CASES = [
    (
        Winamax,
        "Winamax",
        WINAMAX / "7-Stud-6max-EUR-25-50-201611._8games_.txt",
        "9250793470",
        "SEVENTH",
        [("Player0", "bets"), ("Hero", "raises"), ("Player0", "calls")],
        {"Player0": (1, 0)},
        {},
    ),
    (
        Winamax,
        "Winamax",
        WINAMAX / "7-Stud-6max-EUR-25-50-201611._8games_.negative.bet.txt",
        "92507931578",
        "SEVENTH",
        [],
        {},
        {},
    ),
    (
        Fulltilt,
        "Fulltilt",
        FTP / "5-Stud-USD-MTT-100-201303.txt",
        "32412111030",
        "FIFTH",
        [("Player1", "bets"), ("Player0", "calls")],
        {},
        {"Player0": (1, 0)},
    ),
    (
        iPoker,
        "iPoker",
        IPOKER / "5-StudL-USD-0.05-0.10-201111.Sample.with.showdown.xml",
        "3013529647",
        "FIFTH",
        [("Player1", "checks"), ("Hero", "checks")],
        {},
        {},
    ),
]


def metric(db, name):
    definition = analytics_definitions.load_default_registry().resolve(name)
    return {
        row.group["player"]: (row.opportunities, row.actions)
        for row in analytics_definitions.run_definition(db, definition).rows
    }


@pytest.mark.parametrize("parser,site,path,hand_id,street,actions,seven,five", CASES)
def test_native_final_call_attribution(importer, fresh_db, parser, site, path, hand_id, street, actions, seven, five):
    hands = parser(config=Config(), in_path=str(path), autostart=True).getProcessedHands()
    assert len(hands) == 1 and str(hands[0].handid) == hand_id
    hand = hands[0]
    if hand_id == "32412111030":
        hand.totalPot()
        assert hand.actions["FIFTH"][1][3] is True  # short call is all-in
        assert hand.pot.returned == {"Player1": 1345}  # unmatched wager
    assert [
        (a[0], a[1]) for a in hand.actions.get(street, []) if a[1] in {"bets", "raises", "calls", "checks", "folds"}
    ] == actions
    importer.addImportFile(str(path), site)
    stored, *_ = importer.runImport()
    assert stored == 1
    assert metric(fresh_db, WIN7) == seven
    assert metric(fresh_db, WIN5) == five
    if seven or five:
        player = next(iter(seven or five))
        definition = WIN7 if seven else WIN5
        cursor = fresh_db.get_cursor()
        cursor.execute("SELECT S.name FROM Sites S JOIN Gametypes G ON G.siteId=S.id JOIN Hands H ON H.gametypeId=G.id")
        site_name = cursor.fetchone()[0]
        binding = hud_analytics_stats.AnalyticsStatBinding.from_attributes(
            {
                "_stat_name": "stud_call_win",
                "data_source": "analytics",
                "data_definition": definition,
            }
        )
        provider = hud_analytics_stats.AnalyticsStatProvider()
        scope = hud_analytics_stats.PlayerScope(alias=player, site=site_name)
        context = {"game": [hand.gametype["category"]]}
        value = provider.compute(fresh_db, binding, scope, context=context)
        report = provider.report_entry(fresh_db, binding, scope, context=context)
        assert (value.numerator, value.sample, value.rendered) == (0, 1, "0%")
        assert (report["actions"], report["opportunities"], report["value"]) == (0, 1, "0%")
    rebuilt = AnalyticsRebuilder(fresh_db, None).run(["action_events"])
    assert rebuilt.rebuilt == 1 and rebuilt.failed == 0
    assert metric(fresh_db, WIN7) == seven
    assert metric(fresh_db, WIN5) == five

    cursor = fresh_db.get_cursor()
    cursor.execute(
        "SELECT P.name, A.street FROM HandsActions A JOIN Players P ON P.id=A.playerId "
        "WHERE A.actionType='calls' AND A.street IN (2,3,4) ORDER BY A.actionNo"
    )
    calls = cursor.fetchall()
    if street == "SEVENTH":
        assert [(p, s) for p, s in calls if s == 4] == ([("Player0", 4)] if seven else [])
    else:
        assert not [s for _, s in calls if s == 4]
        assert [(p, s) for p, s in calls if s == 3] == ([("Player0", 3)] if five else [])
        if site == "iPoker":
            assert [(p, s) for p, s in calls if s == 2] == [("Hero", 2)]


@pytest.mark.parametrize("hilo", [False, True])
def test_shared_seventh_split_call_is_attributed_only_to_caller(fresh_db, legacy_config, tmp_path, hilo):
    # Independently constructed Stud high tie. Both players hold aces and
    # kings, and the shared seventh card is their common fifth best card.
    raw = (
        _showdown_phh(shared=True)
        .replace("QsQh9c", "AdAcKs")
        .replace("d dh p2 2h", "d dh p2 Kh")
        .replace("winnings = [92, 0]", "winnings = [46, 46]")
    )
    if hilo:
        # p1 wins the low (A,2,3,5,7); p2 wins the high pair of kings
        # on the independently constructed Stud8 version.
        raw = (
            _showdown_phh(shared=True)
            .replace("F7S", "F7S/8")
            .replace("AsAhKc", "As2hKc")
            .replace("QsQh9c", "Ad3hKs")
            .replace("d dh p2 2h", "d dh p2 Kh")
            .replace("winnings = [92, 0]", "winnings = [46, 46]")
        )
    game = "studhilo" if hilo else "studhi"
    path = tmp_path / "synthetic-shared-split.phh"
    path.write_text(raw, encoding="utf-8")
    result = import_file(fresh_db, legacy_config, path)
    assert result.imported == 1, result
    cursor = fresh_db.get_cursor()
    cursor.execute("SELECT P.name, HP.wonAtSD FROM HandsPlayers HP JOIN Players P ON P.id=HP.playerId ORDER BY P.name")
    assert cursor.fetchall() == [("p1", 1), ("p2", 1)]
    cursor.execute(
        "SELECT P.name, A.actionType FROM HandsActions A JOIN Players P ON P.id=A.playerId "
        "WHERE A.street=4 ORDER BY A.actionNo"
    )
    assert cursor.fetchall() == [("p1", "bets"), ("p2", "raises"), ("p1", "calls")]
    assert metric(fresh_db, WIN7) == {"p1": (1, 1)}
    assert metric(fresh_db, WIN5) == {}
    binding = hud_analytics_stats.AnalyticsStatBinding.from_attributes(
        {
            "_stat_name": "stud_call_win",
            "data_source": "analytics",
            "data_definition": WIN7,
        }
    )
    provider = hud_analytics_stats.AnalyticsStatProvider()
    cursor.execute("SELECT S.name FROM Sites S JOIN Gametypes G ON G.siteId=S.id JOIN Hands H ON H.gametypeId=G.id")
    site = cursor.fetchone()[0]
    scope = hud_analytics_stats.PlayerScope(alias="p1", site=site)
    value = provider.compute(fresh_db, binding, scope, context={"game": [game]})
    report = provider.report_entry(fresh_db, binding, scope, context={"game": [game]})
    assert (value.numerator, value.sample, value.rendered) == (1, 1, "100%")
    assert (report["actions"], report["opportunities"], report["value"]) == (1, 1, "100%")
    rebuilt = AnalyticsRebuilder(fresh_db, None).run(["action_events"])
    assert rebuilt.rebuilt == 1 and rebuilt.failed == 0
    assert metric(fresh_db, WIN7) == {"p1": (1, 1)}
    assert provider.report_entry(fresh_db, binding, scope, context={"game": [game]})["value"] == "100%"


def test_unmatched_player_hand_cannot_receive_a_final_call(importer, fresh_db):
    stud = ROOT / "tests/fixtures/hands/pokerstars/stud/7stud.txt"
    holdem = ROOT / "tests/fixtures/hands/pokerstars/holdem/check_raise_after_check.txt"
    assert add_declared_fixture(importer, stud, "PokerStars", "PokerStars.COM")
    assert add_declared_fixture(importer, holdem, "PokerStars", "PokerStars.COM")
    stored, *_ = importer.runImport()
    assert stored == 2
    assert metric(fresh_db, WIN7) == {"Player3": (1, 0)}
    cursor = fresh_db.get_cursor()
    # Corrupt only the source attribution: Hero exists at the site, but has no
    # HandsPlayers row for the Stud hand. A name match must not create a call.
    cursor.execute(
        "UPDATE HandsActions SET playerId=(SELECT id FROM Players WHERE name='Hero') "
        "WHERE handId=(SELECT id FROM Hands WHERE siteHandNo=3234567890) "
        "AND street=4 AND actionType='calls'"
    )
    assert cursor.rowcount == 1
    assert metric(fresh_db, WIN7) == {}


def test_five_card_missing_outcome_is_coverage_only(importer, fresh_db):
    path = FTP / "5-Stud-USD-MTT-100-201303.txt"
    importer.addImportFile(str(path), "Fulltilt")
    stored, *_ = importer.runImport()
    assert stored == 1
    assert metric(fresh_db, WIN5) == {"Player0": (1, 0)}
    cursor = fresh_db.get_cursor()
    cursor.execute("UPDATE HandsPlayers SET sawShowdown=0 WHERE playerId=(SELECT id FROM Players WHERE name='Player0')")
    assert metric(fresh_db, WIN5) == {}
    assert metric(fresh_db, "stud5_final_street_call_showdown_coverage_v1") == {"Player0": (1, 0)}
    assert metric(fresh_db, WIN7) == {}


def test_omaha_and_draw_final_calls_do_not_enter_stud_metrics(importer, fresh_db):
    fixtures = ROOT / "tests/fixtures/hands/pokerstars"
    for path in (fixtures / "holdem/5card_omaha.txt", fixtures / "draw/5card_draw.txt"):
        importer.addImportFile(str(path), "PokerStars")
    stored, *_ = importer.runImport()
    assert stored == 2
    assert metric(fresh_db, WIN7) == {}
    assert metric(fresh_db, WIN5) == {}
