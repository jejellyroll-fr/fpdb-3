"""Independent synthetic SQLite decision oracle for Study Explorer."""

import sqlite3
from collections import Counter
from dataclasses import replace

import pytest

from fpdb_3_legacy.analytics_query import compile_decision_ids, compile_query
from fpdb_3_legacy.decision_identity import SourceDecisionId
from fpdb_3_legacy.research_study_dashboard import StudyDashboardModel
from fpdb_3_legacy.research_study_explorer import StudyExplorerModel
from fpdb_3_legacy.study_navigation import (
    Destination,
    NavigationUnavailable,
    RouteTarget,
    Side,
    StudyRoute,
    resolve_route,
)

# Synthetic records: internal hand, room, external hand, game, seat, action,
# hero, in position, preflop aggressor, response. No imported hands.
ROWS = [
    (101, "A", "42", "holdem", 2, 0, 1, 1, 1, "bet"),
    (101, "A", "42", "holdem", 2, 1, 1, 1, 1, "check"),
    (102, "B", "42", "holdem", 2, 0, 1, 1, 1, "check"),
    (103, "A", "43", "holdem", 3, 0, 0, 1, 1, "bet"),
    (104, "A", "44", "holdem", 1, 0, 0, 0, 1, "bet"),
    (105, "A", "45", "omahahi", 4, 0, 1, 1, 1, "bet"),
    (105, "A", "45", "omahahi", 4, 1, 1, 1, 1, "check"),
    (106, "B", "45", "omahahi", 4, 0, 0, 1, 1, "check"),
    (107, "B", "46", "omahahi", 5, 0, 0, 1, 0, "bet"),
    (108, "B", "47", "holdem", 5, 0, 0, 1, 1, "bet"),
    (109, "B", "48", "omahahi", 5, 0, 0, 1, 1, "bet"),
    (110, "B", "49", "holdem", 5, 0, None, 1, 1, "bet"),
]


@pytest.fixture
def decision_fixture():
    db = sqlite3.connect(":memory:")
    db.executescript("""
    CREATE TABLE Sites(id INTEGER PRIMARY KEY, name TEXT);
    CREATE TABLE Gametypes(id INTEGER PRIMARY KEY, category TEXT, siteId INTEGER, maxSeats INTEGER);
    CREATE TABLE Hands(id INTEGER PRIMARY KEY, gametypeId INTEGER, siteHandNo TEXT, tourneyId INTEGER,
      sourceResolved INTEGER DEFAULT 1, sourceProvenance TEXT);
    CREATE TABLE Players(id INTEGER PRIMARY KEY, name TEXT);
    CREATE TABLE HandsActions(handId INTEGER, playerId INTEGER, actionNo INTEGER, inPosition INTEGER);
    CREATE TABLE HandsSituations(handId INTEGER, actionNo INTEGER, streetName TEXT,
      isHero INTEGER, isPreflopAggressor INTEGER, response TEXT, potType TEXT, labels TEXT);
    INSERT INTO Sites VALUES (1,'A'),(2,'B');
    INSERT INTO Gametypes VALUES (1,'holdem',1,6),(2,'holdem',2,6),(3,'omahahi',1,6),(4,'omahahi',2,6);
    """)
    names = {2: "seat2", 3: "seat3", 1: "seat1", 4: "seat4", 5: "seat5"}
    db.executemany("INSERT INTO Players VALUES (?,?)", names.items())
    hands = {}
    identities = {}
    for hand, room, ext, game, seat, action, hero, ip, pfr, response in ROWS:
        gid = {("holdem", "A"): 1, ("holdem", "B"): 2, ("omahahi", "A"): 3, ("omahahi", "B"): 4}[game, room]
        hands[hand] = (hand, gid, ext, None)
        db.execute("INSERT INTO HandsActions VALUES (?,?,?,?)", (hand, seat, action, ip))
        db.execute(
            "INSERT INTO HandsSituations VALUES (?,?,?,?,?,?,?,?)",
            (
                hand,
                action,
                "flop",
                hero,
                pfr,
                response,
                "three_bet" if hand == 108 else "single_raised",
                "[]" if hand == 109 else '["cbet_spot"]',
            ),
        )
        identities[hand, names[seat], action] = SourceDecisionId(
            room,
            ext,
            "NLHE" if game == "holdem" else "PLO4",
            seat,
            "flop",
            action,
        )
    db.executemany("INSERT INTO Hands (id, gametypeId, siteHandNo, tourneyId) VALUES (?,?,?,?)", hands.values())
    db.execute("ALTER TABLE HandsActions ADD COLUMN effectiveStackBB INTEGER")
    for hand, hero, response, stack in ((201, 1, "raise", 1200), (202, 0, "fold", 3200)):
        db.execute("INSERT INTO Hands (id, gametypeId, siteHandNo, tourneyId) VALUES (?,?,?,?)", (hand, 1, str(hand), 1))
        db.execute("INSERT INTO HandsActions VALUES (?,?,?,?,?)", (hand, 2, 0, 0, stack))
        db.execute("INSERT INTO HandsSituations VALUES (?,?,?,?,?,?,?,?)",
                   (hand, 0, "preflop", hero, 0, response, "unopened", "[]"))
        identities[hand, "seat2", 0] = SourceDecisionId("A", str(hand), "NLHE", 2, "preflop", 0)
    db.executescript("""
        CREATE TABLE HandBookmarks(id INTEGER PRIMARY KEY, handId INTEGER, siteId INTEGER, siteHandNo TEXT);
        CREATE TABLE HandBookmarkTags(bookmarkId INTEGER, tagId INTEGER);
        INSERT INTO HandBookmarks VALUES (1,101,1,'42'),(2,105,1,'45'),(3,102,1,'42');
        INSERT INTO HandBookmarkTags VALUES (1,7),(2,7),(3,7);
    """)
    db.execute("PRAGMA query_only=ON")
    yield db, identities
    db.close()


@pytest.mark.parametrize("study,expected_hand", [("srp_pfr_ip_flop", 101), ("plo_srp_pfr_ip_flop", 105)])
def test_manual_review_fork_keeps_exact_source_actions(decision_fixture, study, expected_hand):
    from types import SimpleNamespace

    from fpdb_3_legacy.study_review_provider import ManualTagProvider, review_dashboard

    db, identities = decision_fixture
    selection = StudyExplorerModel().open_study(study, context_filters={"hero": True}, remember=False)
    original = StudyDashboardModel(selection)
    panel = original.state.active_panel
    repo = SimpleNamespace(list_tags=lambda: [SimpleNamespace(id=7, name="Study")])
    provider = ManualTagProvider(repo, "profile")
    choice = provider.choices()[0]
    route = StudyRoute(Destination.MANUAL_COHORT, study, panel, Side.HERO,
                       original.panel(panel).query.filters, "profile", 0, choice.id, choice.version)
    target = resolve_route(route, {Destination.MANUAL_COHORT: provider}, profile="profile", generation=0)
    fork = review_dashboard(original, route, target, choice.name)

    def keys(model):
        compiled = compile_decision_ids(model.side_query(panel, True), "?", "sqlite")
        return [identities[tuple(row)] for row in db.execute(compiled.sql, compiled.params)]

    expected_keys = {identity for (hand, _player, _action), identity in identities.items() if hand == expected_hand}
    expected = [key for key in keys(original) if key in expected_keys]
    assert expected and keys(fork) == expected
    assert any(key.source_action == 0 for key in expected)


@pytest.mark.parametrize("question,study,panel", [
    ("cbet", "srp_pfr_ip_flop", "overview"),
    ("first-in", "mtt_preflop_rfi", "stack"),
])
def test_guided_and_browse_resolve_same_source_decisions(decision_fixture, question, study, panel):
    db, identities = decision_fixture
    explorer = StudyExplorerModel()
    guided_ids = {row.study_id for row in explorer.browse_rows(game="holdem", question_id=question)}
    browse_ids = {row.study_id for row in explorer.browse_rows(game="holdem")}
    assert study in guided_ids & browse_ids
    selections = [explorer.open_study(study, context_filters={"game": "holdem"}, remember=False) for _ in range(2)]
    models = [StudyDashboardModel(selection, initial_panel_id=panel) for selection in selections]
    assert models[0].state == models[1].state
    assert models[0].panel(panel) == models[1].panel(panel)
    for hero in (True, False):
        results = []
        for model in models:
            query = model.side_query(panel, hero)
            compiled = compile_decision_ids(query, "?", "sqlite")
            ids = [identities[tuple(row)] for row in db.execute(compiled.sql, compiled.params)]
            metric = compile_query(query, "?", "sqlite")
            results.append((query, ids, db.execute(metric.sql, metric.params).fetchall()))
        assert results[0] == results[1]
        if hero:
            assert results[0][1]


@pytest.mark.parametrize("game", ["holdem", "omahahi"])
@pytest.mark.parametrize("hero", [True, False])
def test_study_navigation_preserves_exact_decisions_and_counts(decision_fixture, game, hero):
    db, identities = decision_fixture
    # Independent SQL over the fixture, using explicit joins and predicates.
    raw = db.execute(
        """
        SELECT S.name,H.siteHandNo,G.category,A.playerId,SI.streetName,A.actionNo,SI.response
        FROM HandsActions A JOIN Hands H ON H.id=A.handId
        JOIN Gametypes G ON G.id=H.gametypeId JOIN Sites S ON S.id=G.siteId
        JOIN HandsSituations SI ON SI.handId=A.handId AND SI.actionNo=A.actionNo
        WHERE G.category=? AND SI.streetName='flop' AND A.inPosition=1
          AND SI.isPreflopAggressor=1
          AND ((?=1 AND SI.isHero=1) OR (?=0 AND (SI.isHero=0 OR SI.isHero IS NULL)))
          AND H.tourneyId IS NULL
          AND G.maxSeats=6 AND SI.potType='single_raised' AND SI.labels LIKE '%"cbet_spot"%'
    """,
        (game, int(hero), int(hero)),
    ).fetchall()
    expected = Counter(
        SourceDecisionId(room, ext, "NLHE" if cat == "holdem" else "PLO4", seat, street, action)
        for room, ext, cat, seat, street, action, _ in raw
    )
    numerator = Counter(
        SourceDecisionId(room, ext, "NLHE" if cat == "holdem" else "PLO4", seat, street, action)
        for room, ext, cat, seat, street, action, response in raw
        if response == "bet"
    )
    study = "srp_pfr_ip_flop" if game == "holdem" else "plo_srp_pfr_ip_flop"
    side = "hero" if hero else "field"
    dashboard = StudyDashboardModel(StudyExplorerModel().open_study(study, remember=False))
    query = dashboard.drill_context("overview").side_query(side)
    # PLO is shared across variants. Explicitly select PLO4 for this oracle.
    query = replace(query, filters={**query.filters, "game": game})

    def decisions(q):
        c = compile_decision_ids(q, "?", "sqlite")
        return Counter(identities[tuple(row)] for row in db.execute(c.sql, c.params))

    got = decisions(query)
    assert got == expected, (game, hero, "denominator", got, expected)
    numerator_query = replace(query, filters={**query.filters, "response": "bet"}, numerator={})
    assert decisions(numerator_query) == numerator, (game, hero, "numerator")
    c = compile_query(query, "?", "sqlite")
    opportunities, actions = db.execute(c.sql, c.params).fetchone()
    assert (opportunities, actions) == (sum(expected.values()), sum(numerator.values()))
    # Equal counts must not conceal a replacement from another site.
    if expected:
        item = next(iter(expected))
        swapped = expected.copy()
        swapped[item] -= 1
        swapped[replace(item, room="other-site")] += 1
        assert sum(swapped.values()) == sum(expected.values()) and swapped != expected


def test_route_rejects_different_decisions_with_equal_hand_numbers(decision_fixture):
    _, identities = decision_fixture
    first = identities[101, "seat2", 0]
    other_action = identities[101, "seat2", 1]
    other_site = identities[102, "seat2", 0]
    assert first not in (other_action, other_site)
    route = StudyRoute(
        Destination.EXPLANATION,
        "study",
        "overview",
        Side.HERO,
        {"street": "flop"},
        "synthetic",
        1,
        "decision",
        "v1",
        decision=first,
    )
    target = RouteTarget("decision", "v1", "synthetic", frozenset({"street"}), frozenset({Side.HERO}), decision=first)

    def resolve(t):
        return resolve_route(route, {Destination.EXPLANATION: lambda _: (t,)}, profile="synthetic", generation=1)

    assert resolve(target).decision == first
    for wrong in (other_action, other_site, None):
        try:
            resolve(replace(target, decision=wrong))
        except NavigationUnavailable:
            pass
        else:
            raise AssertionError("wrong decision accepted")


def test_unknown_guided_question_is_rejected():
    from fpdb_3_legacy.research_studies import StudyValidationError, builtin_studies

    model = StudyExplorerModel(builtin_studies())
    with pytest.raises(StudyValidationError, match="unknown question"):
        model.browse_rows(question_id="missing-question")
