"""Export a disposable SQLite snapshot for the PokerStars tournament fixture review.

Run from the checkout being measured with PYTHONPATH set to its root.
The JSON includes fixture identities and is intended for local comparison.
"""

import contextlib
import hashlib
import json
import re
import sys
import tempfile
from collections import Counter
from pathlib import Path

from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.Importer import Importer
from fpdb_3_legacy.native_stars_tournament import capture_stars_tournament_chips
from tests.helpers.analytics_golden import build_config


def main():
    root = Path.cwd()
    source = root / "regression-test-files/tour/Stars/Flop"
    chunks = []
    digest = hashlib.sha256()
    for path in sorted(source.glob("*.txt")):
        raw = path.read_bytes()
        digest.update(path.name.encode() + b"\0" + raw)
        text = raw.decode("utf-8-sig", errors="replace")
        for hand in re.split(r"(?=^PokerStars (?:Hand|Game) #)", text, flags=re.M):
            if re.match(r"PokerStars (?:Hand|Game) #\d+: Tournament #\d+, .*\bHold\x27em No Limit\b", hand):
                chunks.append(hand.strip())
    counts = Counter(capture_stars_tournament_chips(hand).status for hand in chunks)
    with tempfile.TemporaryDirectory(prefix="fpdb-pot-report-") as tmp:
        folder = Path(tmp)
        config = build_config(folder, config_file="HUD_config.xml.example")
        db = Database(config)
        db.recreate_tables()
        db.close_connection()
        first = folder / "first.txt"
        second = folder / "duplicate.txt"
        first.write_text("\n\n".join(chunks) + "\n", encoding="utf-8")
        second.write_bytes(first.read_bytes())
        def ingest(path):
            importer = Importer(None, {"testData": False, "threads": 1}, config)
            try:
                importer.addImportFile(str(path), "PokerStars")
                with contextlib.redirect_stdout(sys.stderr):
                    return importer.runImport()[:5]
            finally:
                importer.close()
        def snapshot():
            db = Database(config)
            try:
                cur = db.connection.cursor()
                cur.execute("SELECT siteHandNo,finalPot FROM Hands ORDER BY siteHandNo")
                hands = cur.fetchall()
                cur.execute("SELECT h.siteHandNo,p.name,hp.totalProfit,hp.winnings,hp.rake FROM HandsPlayers hp "
                            "JOIN Hands h ON h.id=hp.handId JOIN Players p ON p.id=hp.playerId ORDER BY h.siteHandNo,p.name")
                players = cur.fetchall()
                cur.execute("SELECT h.siteHandNo,hp.potId,p.name,hp.pot,hp.collected,hp.rake FROM HandsPots hp "
                            "JOIN Hands h ON h.id=hp.handId JOIN Players p ON p.id=hp.playerId "
                            "ORDER BY h.siteHandNo,hp.potId,p.name")
                pots = cur.fetchall()
                return {"hands": hands, "players": players, "pots": pots}
            finally:
                db.disconnect()
        initial = ingest(first)
        before_duplicate = snapshot()
        duplicate = ingest(second)
        after_duplicate = snapshot()
        print(json.dumps({"input_sha256": digest.hexdigest(), "input_hands": len(chunks), "evidence": counts,
                          "initial": initial, "duplicate": duplicate,
                          "duplicate_unchanged": before_duplicate == after_duplicate, "snapshot": after_duplicate},
                         default=str))


if __name__ == "__main__":
    main()
