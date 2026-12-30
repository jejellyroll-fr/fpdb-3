# Reconstruction des bounties par siège · #1618

Sur la base `830cb65bbe5ad9fa8c885b39713ac1349792e2dd`, une valeur de début
de 1250 centimes avec une fin SQL `NULL` devenait une fin de 1250 lors du
recalcul. Le chargement conserve désormais cette absence par joueur. Les
mains issues du parseur conservent leur comportement existant.

## Vérification

`python -m pytest -q tests/test_bounty_seat_reconstruction_1618.py tests/test_wave10_replay_bounty.py tests/test_replay_hud_hand.py tests/test_knockout_hud_stats.py`

28 tests réussis, 3 tests de serveurs optionnels ignorés lors de cette commande.
Sur macOS arm64, les trois tests optionnels ont aussi réussi avec PostgreSQL
16.16, MariaDB 13.1.2 et MySQL 8.4.13. Ils utilisent des serveurs jetables.

`FPDB_BOUNTY_ENGINES=postgresql,mariadb,mysql FPDB_BOUNTY_MYSQL_BINARY=/path/to/mysqld python -m pytest -q -m integration tests/test_bounty_seat_reconstruction_1618.py`

Les valeurs SQL injectées sur KingsClub et Merge couvrent `NULL`, zéro,
1 centime, 1250 → 1875, une fin absente et un début absent. Chaque rotation
vérifie l’attribution par joueur après réimport, reconnexion et recalcul.
Les exemples PokerStars KO et PKO de `tests/fixtures/hands/pokerstars/holdem`
ont des formats natifs synthétiques. Le test vérifie les valeurs importées
et le masquage de la valeur finale avant le rejeu.

Empreintes SHA-256 des fichiers contrôlés

| Fichier | SHA-256 |
| --- | --- |
| `tournament_ko.txt` | `2b228557f8eabc8860f4b0fb48a05dcddfd24ce94c0d965954bd547a45d24a67` |
| `tournament_pko.txt` | `db1bfc436e580771b22f86a9fd035c2ffffbdda01e0bfc1e665dc91ec382b2f0` |
| KingsClub A-5 | `4d273633337489bb4d243793509499bbcd0ca2918fb679eb33a8bbf2967fd77d` |
| Merge A-5 | `fbb2d1b34c9a67d544544785d001d7fc9133dc48d79bd1b8e4adc2c02ead92be` |

La couverture des KO natifs autorisés, des autres familles et des rapports de
primes reste à compléter. Les injections SQL ne prouvent pas le parsing KO.
