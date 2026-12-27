from collections import Counter
from pathlib import Path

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
    assert Counter(c["financial"]["status"] for c in report["cases"]) == {"pass": 78}
    assert Counter(c["financial"]["source_coverage"] for c in report["cases"]) == {"pokerstars_standard_lines": 78}


def test_reference_counters_survive_cache_rebuild_by_player_and_position(monkeypatch):
    from collections import defaultdict

    from tools.corpus.preflop_reference import reference

    path = "regression-test-files/cash/Stars/Flop/NLHE-6max-USD-0.05-0.10-200911.txt"
    root = Path(__file__).resolve().parents[1]
    source = (root / path).read_text(encoding="utf-8")
    expected = {}
    for part in source.split("PokerStars Game #")[1:]:
        hand_id = part.split(":", 1)[0]
        rows = reference("PokerStars Game #" + part)["rows"]
        for name, row in rows.items():
            expected[(hand_id, name)] = (
                int(row["vpip_done"]),
                int(row["pfr_done"]),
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
            totals = defaultdict(lambda: [0] * 7)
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

            def cached():
                cursor.execute(
                    "SELECT p.name, hc.position, SUM(hc.street0VPI), SUM(hc.street0Aggr), "
                    "SUM(hc.raiseFirstInChance), SUM(hc.raisedFirstIn), SUM(hc.street0OpenLimpChance), "
                    "SUM(hc.street0OpenLimp), SUM(hc.cnt_gp_limp) "
                    "FROM HudCache hc JOIN Players p ON p.id=hc.playerId GROUP BY p.name, hc.position"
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
