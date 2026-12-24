# Wave 10 — non-régression, bases et interface

## Périmètre et verdict

Comparaison locale de development initial `468d6683b1bcf8c81cd861b2ee5cef947df723b9` et de
l’intégration `522f7fcbeb1be53138c1160d55bcd9d00c14f02b`. Les corrections
d’interface et de filtrage décrites plus bas ont été testées séparément.
Les historiques PT4 et les bases utilisateur n’ont pas servi à ces essais.

## Sources externes

Le dépôt contient déjà des comparaisons avec
[PokerKit](https://github.com/uoftcprg/pokerkit), décrites dans
[la documentation PHH](phh-import.md). La documentation de référence de
[PokerKit sur les historiques](https://pokerkit.readthedocs.io/en/stable/notation.html)
décrit son format et ses conventions. Les mesures Wave 10 ci-dessous utilisent
les historiques du dépôt FPDB et les contrats de test cités. Elles ne prennent
pas PokerKit comme preuve des règles de mise propres aux rooms.

Le format Phenom étudié provient du [dépôt public PokeitCo/fpdb-chaz](https://github.com/PokeitCo/fpdb-chaz/tree/b26d859a0643281f64bc751b51f21138864df16a). Les [sources et limites de redistribution](mixed-games-wave10-phenom-import.md) sont documentées séparément.

Les empreintes des compteurs par joueur et main, des actions et des situations
sont identiques sur ce corpus. Cela vérifie la conservation des données
observées et des compteurs sélectionnés, sans constituer un oracle indépendant
de leur justesse métier. Les branches individuelles n’ont pas fait l’objet
d’un benchmark séparé.

## Corpus et méthode

Le script [wave10_nonregression.py](../tools/wave10_nonregression.py) importe
les fichiers de test du dépôt dans une nouvelle base SQLite temporaire à chaque
répétition. Dix répétitions, un seul thread d’import, aucune connexion externe.
Les 20 mains importées donnent 101 lignes joueur-main, 449 actions et
325 situations. Les catégories présentes couvrent Hold’em, Omaha, Omaha Hi/Lo,
5-card Omaha, Stud, Stud Hi/Lo, Razz, Five Card Draw, 2-7 Single et Triple Draw,
A-5 Triple Draw et Badugi. Le corpus comprend aussi des lignes HORSE.

Les compteurs incluent VPIP, PFR, 3-bet, 4-bet, fold to 3/4-bet, steal, squeeze,
c-bet et fold to c-bet, check-call, check-raise, agressivité, showdown,
won-when-seen et défausses. Les empreintes des actions et des situations
permettent une comparaison au niveau décisionnel des champs retenus.
Les statistiques dérivées restent limitées aux compteurs et dénominateurs
stockés disponibles. Un nouvel importeur relit les fichiers copiés sous de nouveaux noms, retrouve
les 20 doublons et ne stocke aucune main. La reconstruction
du cache conserve les empreintes.

Les résultats agrégés et empreintes sont disponibles dans
[baseline](wave10-qa/benchmark-baseline.json) et
[Wave 10](wave10-qa/benchmark-wave10.json). Ils ne contiennent ni historiques
bruts ni noms de joueurs.

## Performances

Mesures sur macOS ARM64, Python 3.12.14. Les durées incluent le comptage des
appels SQL. À froid signifie le premier appel Research sur une base fraîche,
sans purge des caches du système. À chaud, cinq appels suivent chaque premier
appel. Le p95 utilise le rang supérieur. Les durées de reconstruction portent
sur le cache HUD. Les mesures de rafraîchissement utilisent une requête HUD
agrégée pour les joueurs d’un type de jeu.

| Mesure | Baseline médiane / p95 | Wave 10 médiane / p95 | Delta médiane |
| --- | ---: | ---: | ---: |
| Import, ms | 143,889 / 212,065 | 144,204 / 194,111 | +0,2 % |
| Reconstruction cache, ms | 15,273 / 17,210 | 15,912 / 18,966 | +4,2 % |
| Research à froid, ms | 12,088 / 22,060 | 13,679 / 17,295 | +13,2 % |
| Research à chaud, ms | 11,502 / 13,166 | 12,463 / 13,777 | +8,4 % |
| HUD, ms | 0,489 / 1,576 | 0,514 / 1,523 | +5,1 % |

Débit d’import calculé sur la médiane, 139,0 contre 138,7 mains/s.
Mémoire maximale du processus, 159 105 024 contre 159 236 096 octets.
Fichier SQLite, 1 060 864 octets dans les deux cas. Cette taille par pages
ne mesure pas isolément le coût des données supplémentaires.

Les deux versions exécutent 285 appels SQL à l’import, 49 au premier
Research, 43 à chaud, 5 à la reconstruction et 1 par rafraîchissement HUD.
Le compteur mesure les appels execute/executemany, sans compter les
transactions ni les lignes internes d’un lot.

Le surcoût médian Research à chaud est d’environ 1,0 ms sur ce petit corpus.
Un profilage séparé attribue du travail supplémentaire à la validation des
preuves de tirage dans `draw_evidence.py`. Le p95 à froid est sensible aux
valeurs extrêmes avec dix observations. Une mesure sur un corpus plus large
est nécessaire avant de conclure sur les performances en production.

Pour reproduire, depuis chaque révision, utiliser son environnement de
dépendances et lancer le script de cette branche avec la racine de la
révision comme répertoire courant.

```sh
PYTHONPATH=. python /chemin/vers/tools/wave10_nonregression.py \
  --repeats 10 --output /chemin/temporaire/resultat.json
```

Le script utilise `resource` et vise macOS et Linux.

## Bases de données

| Backend | Import initial et incrémental | Réimport / cache / migrations | Résultat |
| --- | --- | --- | --- |
| SQLite | 2 fichiers A-5 natifs | Réimport dédupliqué, cache reconstruit, migrations exécutées deux fois | 21 taux et registre de décisions conservés |
| PostgreSQL 16.16 | Idem, instance temporaire locale | Idem | Identique à SQLite |
| MariaDB 13.1.2 | Idem, instance temporaire locale | Idem | Identique à SQLite |
| MySQL | Instance dédiée indisponible | Non testé | Non certifié |

Le test [test_wave10_backend_parity.py](../tests/test_wave10_backend_parity.py)
compare les identifiants normalisés et les registres, vérifie les profils
appliqués par les résultats et contrôle les filtres de rounds et de preuves.
Sans configuration explicite, les deux serveurs externes sont ignorés.
Le test initialise une base vide et refuse les bases existantes. Réserver exclusivement une base temporaire dont
le nom commence par `fpdb_wave10_` avant de renseigner
`FPDB_TEST_DATABASES` et les paramètres `FPDB_POSTGRES_*` ou
`FPDB_MYSQL_*`. Le contrôle du préfixe ne garantit pas à lui seul que la
base est jetable. La base serveur doit être vide et reste à nettoyer après le test.

## Interface

Qt réel en mode offscreen, fenêtres Research avec historique anonymisé,
thèmes sombre et clair, anglais et français, largeurs 640 et 1280 px.
Le test contrôle aussi le passage de 1600 à 640 px, les filtres, le tri,
le registre et l’ouverture de la main dans le Replayer. Les tests de rendu
HUD sont passés. La présentation HUD sur une table de poker réelle et
l’affichage sur un écran physique restent à vérifier.

Les captures avant/après et les vues de matrice sont conservées dans un
dossier privé local. Elles ne sont pas publiées. Les scénarios et les limites
figurent dans [le rapport visuel](wave10-visual-qa.md).

Les corrections permettent au navigateur de passer sous son ancienne largeur
minimale de 936 px, et dimensionnent les colonnes de version de règle selon
leur contenu. Les filtres Research de round et de nombre de cartes portent
sur la décision de mise reconstituée et les preuves du strict préfixe.
Une preuve absente reste inconnue.

## Vérifications

Sur la révision stable `40fb616c1cc6f48e3b5e857dd892e3bab83a4331`, la suite hors PT4, Qt, performance et manuel a réussi 20 504 tests, avec 102 ignorés, un échec attendu et 3 835 désélectionnés. Les corrections suivantes du parseur Phenom et du formatage ont été vérifiées par 263 tests ciblés sur le cumul actualisé. La suite complète n’a pas été répétée après ces changements.

La suite non graphique de la révision stable `23ad3f766` a réussi 20 478 tests,
avec 102 ignorés et un résultat attendu en échec. Les tests PT4, Qt,
de performance et manuels étaient exclus. Le premier passage sur une branche
mobile avait échoué au contrôle de déterminisme de la provenance Git. Le
second passage utilisait un worktree détaché et un environnement isolé.

~~~sh
python -m pytest -q -p no:pytest-qt -m "not qt and not perf and not manual" \
  --ignore-glob="*pt4*" --timeout=120 --timeout-method=thread
~~~

- Suite Qt Research/HUD ciblée, 94 réussites avant la dernière correction des filtres.
- Test Qt des vues de tirage, 9 réussites après correction des rounds.
- Suites Research ciblées et test SQLite, 26 réussites et 2 backends ignorés
  avant l’ajout des tests complémentaires de preuves.
- Test de parité avec serveurs temporaires, 9 réussites après correction des
  filtres de cartes et de présence de preuve.
- Ruff et contrôle des espaces du diff réussis.
- Après corrections des annotations Codacy, 89 tests Qt et 10 tests SQLite
  réussis. Les deux backends externes restent ignorés sans configuration.
- Le script de mesure a été relancé avec un réimport réel de 20 doublons.
