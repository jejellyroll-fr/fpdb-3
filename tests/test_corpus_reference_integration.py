from collections import Counter
from pathlib import Path

import pytest

from tests.helpers.financial_corpus_sources import declare_native_stars_fixture
from tools.corpus import fetch, run


def test_public_fixture_reference_reaches_corpus_and_keeps_78_hands_417_players():
    path = "regression-test-files/cash/Stars/Flop/NLHE-6max-USD-0.05-0.10-200911.txt"
    report = run.run(
        [run.Selection("fpdb-native-fixtures", path)],
        registry=fetch.load_registry(),
        repository=Path(__file__).resolve().parents[1],
        stats=True,
    )
    assert len(report["cases"]) == 78
    assert Counter(c["decisions"]["status"] for c in report["cases"]) == {"pass": 78}
    assert sum(c["decisions"]["checked_players"] for c in report["cases"]) == 417
    assert Counter(c["decisions"]["opportunities"]["status"] for c in report["cases"]) == {"pass": 78}
    assert Counter(c["financial"]["status"] for c in report["cases"]) == {"pass": 78}
    assert Counter(c["financial"]["source_coverage"] for c in report["cases"]) == {"pokerstars_standard_lines": 78}


def test_reference_counters_survive_cache_rebuild_by_player_and_position(monkeypatch):
    from collections import defaultdict

    from tools.corpus.decision_reference import COLUMNS, decisions
    from tools.corpus.preflop_reference import reference

    path = "regression-test-files/cash/Stars/Flop/NLHE-6max-USD-0.05-0.10-200911.txt"
    root = Path(__file__).resolve().parents[1]
    declare_native_stars_fixture(monkeypatch, root)
    source = (root / path).read_text(encoding="utf-8")
    expected = {}
    for part in source.split("PokerStars Game #")[1:]:
        hand_id = part.split(":", 1)[0]
        source_hand = "PokerStars Game #" + part
        rows = reference(source_hand)["rows"]
        opportunity = decisions(source_hand)
        assert opportunity["status"] == "available"
        for name, row in rows.items():
            expected[(hand_id, name)] = (
                *(int(value) for metric in COLUMNS for value in opportunity["flags"][name][metric]),
                *row["rfi"],
                *row["open_limp"],
                row["open_limp"][1],
            )
    original = run._stats_battery
    checked = []

    def capture(db, scrub):
        cursor = db.get_cursor()
        try:
            cursor.execute(
                "SELECT h.siteHandNo, p.name, hp.position FROM HandsPlayers hp "
                "JOIN Hands h ON h.id=hp.handId JOIN Players p ON p.id=hp.playerId"
            )
            positions = {(str(hand), name): str(position) for hand, name, position in cursor.fetchall()}
            assert positions.keys() == expected.keys()
            totals = defaultdict(lambda: [0] * (len(COLUMNS) * 2 + 5))
            for identity, counters in expected.items():
                position = positions[identity]
                bucket = (
                    "D"
                    if position == "0"
                    else "C"
                    if position == "1"
                    else "M"
                    if position in {"2", "3", "4"}
                    else "E"
                    if position.isdigit()
                    else position
                )
                target = totals[(identity[1], bucket)]
                for index, value in enumerate(counters):
                    target[index] += value

            def cached(duplicate=False):
                cursor.execute(
                    "SELECT p.name, hc.position, "
                    "SUM(hc.street0VPIChance), SUM(hc.street0VPI), "
                    "SUM(hc.street0AggrChance), SUM(hc.street0Aggr), "
                    "SUM(hc.stealChance), SUM(hc.stealDone), "
                    "SUM(hc.street0_3BChance), SUM(hc.street0_3BDone), "
                    "SUM(hc.street0_4BChance), SUM(hc.street0_4BDone), "
                    "SUM(hc.street0_SqueezeChance), SUM(hc.street0_SqueezeDone), "
                    "SUM(hc.raiseFirstInChance), SUM(hc.raisedFirstIn), "
                    "SUM(hc.street0OpenLimpChance), SUM(hc.street0OpenLimp), SUM(hc.cnt_gp_limp) "
                    "FROM HudCache hc JOIN Players p ON p.id=hc.playerId "
                    + ("CROSS JOIN (SELECT 1 AS n UNION ALL SELECT 2 AS n) copies " if duplicate else "")
                    + "GROUP BY p.name, hc.position"
                )
                return {(name, str(pos)): list(values) for name, pos, *values in cursor.fetchall()}

            actual = cached()
            assert actual == dict(totals), (
                len(actual),
                len(totals),
                sorted({p for _, p in actual}),
                sorted({p for _, p in totals}),
                len(actual.keys() - totals.keys()),
                len(totals.keys() - actual.keys()),
            )
            # A duplicate join must fail the same player/position comparison.
            doubled = cached(duplicate=True)
            assert doubled.keys() == actual.keys()
            assert doubled == {key: [2 * value for value in values] for key, values in actual.items()}
            with pytest.raises(AssertionError, match="cache_player_position_mismatch"):
                assert doubled == dict(totals), "cache_player_position_mismatch"
            db.rebuild_cache(None, None, "HudCache")
            assert cached() == dict(totals)
            checked.append(len(positions))
        finally:
            cursor.close()
        return original(db, scrub)

    monkeypatch.setattr(run, "_stats_battery", capture)
    report = run.run(
        [run.Selection("fpdb-native-fixtures", path)], registry=fetch.load_registry(), repository=root, stats=True
    )
    assert len(report["cases"]) == 78
    assert "error" not in report["stats"], report["stats"].get("error")
    assert checked == [417]


def test_source_reference_separates_standard_and_additional_big_blinds():
    from tools.corpus.preflop_reference import POST, reference

    path = (
        Path(__file__).resolve().parents[1] / "regression-test-files/cash/Stars/Flop/NLHE-6max-USD-0.05-0.10-200911.txt"
    )
    totals = Counter()
    for part in path.read_text(encoding="utf-8").split("PokerStars Game #")[1:]:
        source = "PokerStars Game #" + part
        before = source.partition("*** HOLE CARDS ***")[0]
        big_posts = sum(bool((match := POST.match(line)) and match[2] == "big") for line in before.splitlines())
        group = "additional" if big_posts > 1 else "standard"
        totals[(group, "hands")] += 1
        for row in reference(source)["rows"].values():
            totals[(group, "limps")] += row["open_limp"][1]
            totals[(group, "opportunities")] += row["open_limp"][0]
            totals[("all", "rfi")] += row["rfi"][0]
    assert (totals[("standard", "hands")], totals[("standard", "limps")], totals[("standard", "opportunities")]) == (
        72,
        28,
        216,
    )
    assert (
        totals[("additional", "hands")],
        totals[("additional", "limps")],
        totals[("additional", "opportunities")],
    ) == (6, 4, 14)
    assert totals[("all", "rfi")] == 236
