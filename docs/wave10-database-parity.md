# Parité des bases Wave 10

Deux mains historiques A-5 cash de KingsClub et Merge ont été importées dans
des bases isolées. Les tests comparent les taux et registres normalisés, les
filtres, le réimport, la reconstruction du cache et les migrations répétées.

| Backend | Environnement | Résultat |
|---|---|---|
| SQLite | Fichier temporaire | Identique |
| PostgreSQL | Instance dédiée 16.16 | Identique à SQLite |
| MariaDB | Instance dédiée 13.1.2, pilote MySQL | Identique à SQLite |
| MySQL Oracle | Aucune instance dédiée | Non vérifié |

Le test [test_wave10_backend_parity.py](../tests/test_wave10_backend_parity.py)
refuse les fichiers SQLite existants et les bases serveur non vides. Les
serveurs doivent être dédiés et les bases jetables. Une base serveur vide
reste à nettoyer après le test. Le préfixe demandé ne prouve pas à lui seul
que la base est jetable. Les variables de configuration sont décrites dans
[la non-régression](wave10-nonregression.md).

Les tests [Phenom](../tests/test_phenom_research_navigation.py) vérifient
séparément une main synthétique, son réimport, la reconstruction et la
navigation Research vers le Replayer sur les trois backends disponibles.
Le test crée sa base dédiée et refuse de remplacer une base existante.
Il ne certifie pas les historiques natifs Phenom.

La tâche CI crée désormais des bases de test séparées sur ses services
PostgreSQL et MySQL. Le passage sur MySQL 8.4 reste à confirmer par la CI de
la PR. Le test vérifie que les bases sont vides avant de créer les tables.
