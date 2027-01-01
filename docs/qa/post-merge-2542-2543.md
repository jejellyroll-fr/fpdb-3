# Contrôle après fusion de #2542 et #2543

## Périmètre

La base contrôlée est [032c7e3d2](https://github.com/jejellyroll-fr/fpdb-3/commit/032c7e3d2468d05c5b2b40cef3e4f64aa74d180e).
Les fusions [#2542](https://github.com/jejellyroll-fr/fpdb-3/pull/2542) et
[#2543](https://github.com/jejellyroll-fr/fpdb-3/pull/2543) sont ses ancêtres.
Depuis le premier point de contrôle f13a10aab, les seuls ajouts intégrés
concernent les tests SQL Phenom et Poker Mavens. Aucun code produit ne change ici.
Les contributions de Varun Bandi via [vroomster #4](https://github.com/vroomster/fpdb-3/pull/4)
restent créditées.

Le kit mentionné dans la demande n’était pas fourni. Les contrats et mutations
ci-dessous ont été implémentés à partir des critères transmis. Aucun patch du kit
n’a été appliqué. Les preuves brutes restent hors Git.

## Contrats

| ID | Identifiant pytest | Fichier | Résultat local |
| --- | --- | --- | --- |
| T01 | `test_t01_local_days_match_zoneinfo` | `tests/test_post_merge_calendar_hud.py` | Réussi |
| T02 | `test_t02_local_year_and_opportunity_rates` | `tests/test_post_merge_calendar_hud.py` | Réussi |
| T03 | `test_t03_session_guard_strict_boundary` | `tests/test_post_merge_calendar_hud.py` | Réussi |
| T04 | `test_rate_scenario_uses_new_york_and_noon_rows` | `tests/test_period_results.py` | Réussi |
| T05 | `test_session_scenario_consumes_explicit_utc_instants` | `tests/test_replay_hud_reader.py` | Réussi |
| T06 | `test_t06_fractional_day_start_boundaries` | `tests/test_post_merge_calendar_hud.py` | Réussi |

T04 et T05 observent les appels des scénarios existants à partir de leurs
fixtures partagées. Le contrôle de l’année reste séparé. Les sondes de fuseau
s’exécutent dans des processus enfants. Sur POSIX elles vérifient les décalages
effectifs du système. Sur Windows, l’adaptateur de test utilise les données
IANA de zoneinfo, avec les fichiers TZif de pytz si nécessaire.

## Mutations

Le vérificateur `python tools/verify_post_merge_2542_2543.py` lance un témoin
avant et après, dans un environnement de test POSIX avec Qt hors écran.
L’option `--output` accepte un nouveau fichier hors du dépôt. Les copies
fautives sont temporaires. Le JSON conserve la collecte, les états, les codes
de retour et les détails des échecs. Les mutations A contrôlent la structure
et la sélection. Les mutations B et P exigent une assertion pertinente et une
collecte identique au témoin.

| ID | Contrôle attendu | Résultat local |
| --- | --- | --- |
| A01 | Trois erreurs de fixture qtbot hors Qt | Détecté |
| A02 | Erreur de fixture qapp hors Qt | Détecté |
| A03 | Cas multitable absent des deux sélections | Détecté |
| A04 | Annulation et reprise ignorées | Détecté |
| A05 | Déplacement indu des tests sans interface vers Qt | Détecté |
| A06 | Identité du cas annulation et reprise modifiée | Détecté |
| B01 | T04, fixation de New York retirée | Détecté |
| B02 | T04, première ligne déplacée à minuit | Détecté |
| B03 | T05, expiration sans fuseau | Détecté |
| B04 | T05, heure de session à 14 h 15 | Détecté |
| B05 | T05, heure de session sans fuseau | Détecté |
| B06 | T05, heure de session à 12 h 10 | Détecté |
| P01 | T02, mauvais dénominateur PFR | Détecté |
| P02 | T02, VPIP sans opportunité renvoie zéro | Détecté |
| P03 | T06, début de journée ignoré | Détecté |
| P04 | T03, comparaison inclusive du délai | Détecté |
| P05 | T03, lecture en erreur autorisant le replay | Détecté |
| P06 | T03, délai de 3 600 secondes | Détecté |
| P07 | T02, PFR sans opportunité renvoie zéro | Détecté |
| P08 | T06, troncature des heures fractionnaires | Détecté |

Les six contrôles A, les six scénarios B et les huit mutations P sont détectés
sur macOS, Python 3.12.14, SQLite et PySide6 6.11.1 hors écran. Les mutations B
et P sont exécutées avec America/Los_Angeles. Les erreurs de fixture de A01 et
A02 sont les erreurs attendues de sélection.

## Sélections locales

| Sélection | Résultat |
| --- | --- |
| Six modules #2055, #2056 et FX | 24 hors Qt, 8 Qt, 32 identifiants |
| Quatre modules #2059 | 24 hors Qt, 5 Qt |
| Calendrier et HUD | 37 cas existants et 6 contrats, 43 par fuseau |
| Matrice des huit fuseaux | 344 exécutions réussies |
| Union dédupliquée | 81 identifiants avant, 87 après |

Les fuseaux sont UTC, America/New_York, America/Los_Angeles, Europe/Paris,
Asia/Tokyo, Pacific/Kiritimati, Asia/Kathmandu et Pacific/Pago_Pago.
Les assertions multitable conservent deux tables, quatre mains distinctes,
deux échecs d’envoi simulés et l’absence de doublon après relecture.
Les avertissements de dépréciation SQLite et datetime restent présents.
Les tests voisins de hud_day, session_analytics, session_guard et replay_hud_stats
ajoutent 66 réussites locales.

## Limites de certification

Les [runs de fusion #2542](https://github.com/jejellyroll-fr/fpdb-3/actions/runs/53148798924)
et [#2543](https://github.com/jejellyroll-fr/fpdb-3/actions/runs/53148814105)
ont été annulés, comme les [points f13a10aab](https://github.com/jejellyroll-fr/fpdb-3/actions/runs/53148828990)
et [f2dbe05c3](https://github.com/jejellyroll-fr/fpdb-3/actions/runs/53149082575).
Le [run du dernier SHA](https://github.com/jejellyroll-fr/fpdb-3/actions/runs/53149640203)
était en file au relevé du 1 janvier 2027. Aucun résultat positif n’en est déduit.

Au relevé initial, GNU gettext et `python tools/update_pot.py --check` signalaient
les chaînes Time shift in weeks et Processing progress. La correction du
catalogue a été intégrée par #2564. Le contrôle gettext local passe sur la
base intégrée. Le suivi initial figure dans
[#2059](https://github.com/jejellyroll-fr/fpdb-3/issues/2059#issuecomment-8282954263).

Le lint global local avec Ruff 0.16.0 relève 18 erreurs identiques sur la base
propre. Mypy 2.5.0 relève également des erreurs identiques à la base propre
(290 pour la configuration générale, 305 et 107 pour les points d’entrée).
Le lint des fichiers modifiés passe. La vérification des liens et l’inventaire
technique passent. Ces résultats locaux ne remplacent pas la CI.

La certification cumulative reste ouverte jusqu’à une CI réussie sur la cible
intégrée, incluant les plateformes et serveurs SQL requis. Les parcours natifs
complets et les campagnes de Beezus restent hors de cette preuve.
