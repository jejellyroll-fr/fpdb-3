"""Private comparison of legacy common statistics on the golden NLHE corpus."""

import json
import re
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

from fpdb_3_legacy import Stats
from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.Importer import Importer
from fpdb_3_legacy.sql_queries_hud_aggregated_stats import hud_aggregated_stats_queries
from tests.helpers import analytics_golden as golden

NAMES = (
    "vpip", "pfr", "three_B", "four_B", "fold_vs_preflop_3bet", "fold_vs_preflop_4bet",
    "rfi_total", "open_limp", "steal", "squeeze", "cbet", "f_cb1", "cr1", "wtsd", "wmsd",
    "a_freq1", "a_freq2", "a_freq3", "agg_fact_pct", "call_vs_flop_cbet",
    "check_raise_frequency",
)

with tempfile.TemporaryDirectory(prefix="fpdb-wave9-common-") as temporary:
    if len(sys.argv) > 2 and sys.argv[2] == "families":

        config = golden.build_config(Path(temporary))
        db = Database(config)
        db.recreate_tables()
        importer = Importer(caller=None, settings={"testData": False, "threads": 1}, config=config, sql=None)
        importer.database = db
        root = Path("tests/fixtures/hands/pokerstars")
        paths = ("holdem/5card_omaha.txt", "holdem/omaha_hilo.txt", "stud/7stud.txt", "stud/razz.txt",
                 "draw/5card_draw.txt", "draw/badugi.txt", "draw/triple_draw.txt")
        for path in paths:
            importer.addImportFile(str(root / path), "PokerStars")
        if importer.runImport()[0] != len(paths):
            raise AssertionError("Family fixture import was incomplete")
        cursor = db.get_cursor()
        hands = golden._read_hands(cursor)
        corpus = SimpleNamespace(hand_count=len(hands), hands=hands, players=golden._read_players(cursor, hands),
                                 hud_cache=golden._read_hud_cache(cursor))
    else:
        corpus = golden.import_golden_corpus(Path(temporary))
    expected = (7, 10, 21) if len(sys.argv) > 2 and sys.argv[2] == "families" else (31, 6, 186)
    observed = (corpus.hand_count, len(corpus.hud_cache), sum(len(rows) for rows in corpus.players.values()))
    if observed != expected:
        raise AssertionError(f"Incomplete fixture import {observed!r}, expected {expected!r}")
    output = {"hands": corpus.hand_count, "players": {}, "hand_flags": {}}
    concepts = (
        "vpip", "vpip_opportunity", "pfr", "pfr_opportunity", "rfi", "rfi_opportunity", "open_limp",
        "steal_opportunity", "steal_done", "three_bet_opportunity", "three_bet_done", "fold_to_three_bet_opportunity",
        "fold_to_three_bet_done", "four_bet_opportunity", "four_bet_done", "squeeze_opportunity", "squeeze_done",
        "cbet_flop_opportunity", "cbet_flop_done", "fold_to_cbet_flop_opportunity", "fold_to_cbet_flop_done",
        "check_raise_flop_opportunity", "check_raise_flop_done", "saw_flop", "saw_showdown", "won_at_showdown",
        "aggressor_flop", "bets_flop", "raises_flop",
    )
    columns = {name: golden.SEMANTIC_FIELDS[name].column for name in concepts}
    columns.update({"fold_to_four_bet_opportunity": "street0_FoldTo4BChance", "fold_to_four_bet_done": "street0_FoldTo4BDone"})
    columns.update({f"street{i}CheckCallDone": f"street{i}CheckCallDone" for i in (1, 2, 3)})
    for hand_id, players in corpus.players.items():
        site_id = str(corpus.hands[hand_id]["siteHandNo"])
        output["hand_flags"][site_id] = {
            player: {name: row.get(column) for name, column in columns.items()}
            for player, row in players.items()
        }
    for player, raw in sorted(corpus.hud_cache.items()):
        counters = {str(key).lower(): value for key, value in raw.items()}
        # Match the aliases used by the application's HUD aggregation SQL.
        query = hud_aggregated_stats_queries()["get_stats_from_hand_aggregated"]
        for column, alias in re.findall(r"sum\(hc\.(\w+)\)\s+AS\s+(\w+)", query, re.I):
            counters[alias.lower()] = counters.get(column.lower(), 0)
        stats = {name: Stats.do_stat({1: counters}, 1, name) for name in NAMES}
        output["players"][player] = stats
    Path(sys.argv[1]).write_text(json.dumps(output, sort_keys=True, indent=2, default=str) + "\n")
