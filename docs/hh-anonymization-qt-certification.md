# Isolation Qt des lots · #1626

## Paquet macOS et mapping privé · 31 décembre 2026

Le paquet PyInstaller macOS arm64 a été reconstruit depuis
`ce1f744bdc42f0aa652917c945b455ea40dd0801` avec Python 3.11.16,
PySide6 6.12.1 et PyInstaller 6.22.3. La configuration embarquée provenait
de `HUD_config.xml.example`. Le smoke exécuté hors du dépôt a validé le
parseur, la publication, l’annulation, le nettoyage et les lots indépendants.
Le smoke étendu a également créé puis réutilisé un mapping privé avec deux
workers empaquetés. Les incidents de remplacement et de reprise restent
couverts par les tests source de `test_hh_batch_worker_save.py`.

```sh
python tools/hh_wave3_frozen_smoke.py --bundle /path/to/dist/fpdb.app
```

Le paquet Windows n’a pas été reconstruit lors de cette vérification.

## Vérification des sources au 31 décembre 2026

Révision de départ `bcb705616997b3ec7bad477e665a3e702a00165c`,
macOS, Python 3.11.16 et PySide6 6.12.1. Les 243 tests de publication,
isolation Qt, confidentialité, moteur et CLI ont réussi. Deux avertissements
pytest concernent une expression de correspondance vide dans les tests existants.
La nouvelle vérification injecte une création concurrente du mapping après
publication et juste avant sa création. Le fichier tiers reste intact et la
publication est retirée si son contenu est inchangé.

Commande exécutée depuis la racine

```sh
QT_QPA_PLATFORM=offscreen python -m pytest -o addopts= -q \
  tests/test_hh_batch_worker_save.py tests/test_hh_batch_qt.py \
  tests/test_hh_batch_qt_privacy.py tests/test_hh_batch_isolation.py \
  tests/test_anonymize_hh.py tests/test_subprocess_launch.py tests/test_hh_batch_engine.py
```

Cette exécution ne renouvelle pas la certification des paquets Windows ou macOS.

## Remplacement du mapping privé

Le remplacement déplace d’abord le fichier précédent vers un emplacement
privé inscrit dans le journal. Son empreinte est vérifiée après déplacement.
La nouvelle entrée est créée sans écraser un nom apparu entre-temps. En cas
d’interruption, la reprise restaure le fichier déplacé uniquement si le nom
est libre. Si un autre fichier occupe ce nom, les deux sont conservés et la
reprise signale un échec nécessitant une intervention locale.
Sur macOS, 247 tests ont réussi avec la commande ci-dessus après ce changement.
Les tests couvrent aussi l’arrêt du processus après déplacement, le refus des
liens physiques et l’apparition d’un fichier tiers pendant la restauration.

## Exécution depuis les sources

Révision `f6bf8438d061f65c9982996632d996f77f790d6b`, macOS,
Python 3.13.13, PySide6 6.12.1. Les 26 tests Qt ont réussi avec
`python -m pytest -q -m qt tests/test_hh_batch_qt.py tests/test_hh_batch_qt_privacy.py`.
Les 183 tests de lancement, CLI, moteur et isolation ont réussi avec
`python -m pytest -q tests/test_subprocess_launch.py tests/test_anonymize_hh.py tests/test_hh_batch_engine.py tests/test_hh_batch_isolation.py`.

Les tests Qt utilisent de vrais processus et signaux. Les modes `double-*`
injectent des incidents déterministes dans un moteur de test. Les modes
`real-*` exécutent aussi les étapes métier sur des mains synthétiques.

| Cas | Test dans `tests/test_hh_batch_qt.py` | Portée observée |
| --- | --- | --- |
| C01 | `test_c01_live_import_while_worker_collects` | Import réel concurrent, collecte suspendue |
| C02 | `test_c02_two_batches_finish_in_either_order` | Deux workers, deux ordres, moteur simulé |
| C03 | `test_c03_exception_after_collection_is_redacted` | Exception injectée, erreur expurgée |
| C04 | `test_c04_cancel_at_each_phase` | Annulation à cinq phases, sources et mapping préservés |
| C05 | `test_c05_kill_worker_during_partial_write` | Arrêt du processus pendant l’écriture |
| C06 | `test_c06_inactive_cash_seat_is_masked` | Parseur réel, transformation simulée |
| C07 | `test_c07_live_error_history_is_unchanged` | Historique et décisions de reprise du parent |
| C08 | `test_c08_no_marker_in_status_or_failure` | Marqueurs absents des statuts et fichiers inspectés |
| C09 | `test_c09_real_source_worker_dispatch_fails_closed_or_validates` | Lancement réel depuis les sources |
| C10 | `test_c10_repeated_success_failure_cancel_and_retry` | Succès, erreur, annulation et arrêt répétés |
| C11 | `test_c11_collision_does_not_affect_another_job` | Collision injectée dans un worker isolé |
| C12 | `test_c12_parent_method_identity_across_lifecycle` | Identité de `Hand.addPlayer` aux points contrôlés |

`test_real_engine_qprocess_overlap_and_save`,
`test_real_engine_cancel_at_each_phase` et
`test_real_engine_failure_during_parse_is_private_and_does_not_change_live_retry`
complètent la matrice avec le moteur réel. `tests/test_hh_batch_qt_privacy.py`
vérifie les marqueurs sur les surfaces publiques du worker réel.

## Paquets

Le paquet PyInstaller macOS arm64 a été construit et testé à la révision
`0961e1a2d7f4636f3c0e513132f0fc4ab0935660`, avec Python 3.13.13,
PySide6 6.12.1 et PyInstaller 6.22.3. Le smoke C09 a exécuté le convertisseur
empaqueté, validé et enregistré une copie masquée, puis annulé un second travail.
Le nettoyage et la préservation du fichier source ont également réussi.
Le lanceur s’exécute dans un répertoire temporaire avec une configuration privée,
sans `PYTHONPATH` ni `PYTHONHOME`.

Commande de vérification sur un bundle neuf

```sh
python tools/hh_wave3_frozen_smoke.py --bundle /path/to/dist/fpdb
```

Construction depuis la racine du dépôt, avec les dépendances de l’application
et PyInstaller installés dans l’environnement Python

```sh
build_root=$(mktemp -d)
python -m PyInstaller --noconfirm --onedir --windowed \
  --distpath "$build_root/dist" --workpath "$build_root/work" --specpath "$build_root" \
  --paths=fpdb_3_legacy --paths=. --additional-hooks-dir=tools/pyinstaller_hooks \
  --copy-metadata pypoker-eval --hidden-import numpy --hidden-import pokereval \
  --hidden-import fpdb_3_legacy.equity_smoke --hidden-import fpdb_3_legacy.Aux_Hud \
  --hidden-import fpdb_3_legacy.Aux_Classic_Hud --hidden-import fpdb_3_legacy.Mucked \
  --hidden-import fpdb_3_legacy.help_manifest \
  --add-data "$PWD/fpdb_3_legacy:fpdb_3_legacy" --add-data "$PWD/gfx:gfx" \
  --add-data "$PWD/icons:icons" --add-data "$PWD/fonts:fonts" \
  --add-data "$PWD/locale:locale" --add-data "$PWD/HUD_config.xml:." fpdb_3_legacy/fpdb.pyw
python tools/hh_wave3_frozen_smoke.py --bundle "$build_root/dist/fpdb"
```

Résultat observé

```json
{"cancel": "passed", "cleanup": "passed", "parser_probe": "passed", "preview": "validated_and_saved", "status": "passed"}
```

La construction utilise `--onedir --windowed` et les ressources et imports
du lanceur PyInstaller de `.github/workflows/ci.yml`. Le test porte sur le
répertoire `fpdb` produit, pas sur l’application `.app` signée ou distribuée.
Cette exécution ne certifie aucun paquet Windows ou Linux. Le smoke empaqueté
est aussi exécuté par la construction PyInstaller dans la CI. La reprise Windows
est suivie dans #1751. Vérifier les résultats des builds concernés avant de
conclure sur ces plateformes.

## Nouvelle vérification macOS · révision e8b04e8c2

Le 30 décembre 2026, le paquet PyInstaller macOS arm64 a été reconstruit
depuis `e8b04e8c2dfe8d295eb38092431a78a9a9300c6e` avec Python 3.13.13,
PySide6 6.12.1 et PyInstaller 6.22.3. Le smoke a été exécuté sur le véritable
`fpdb.app` produit, depuis un répertoire temporaire, sans `PYTHONPATH` ni
`PYTHONHOME`. Le convertisseur, la publication, l’annulation et le nettoyage
ont réussi. Le paquet n’a pas été distribué ni signé pour publication.

Avec les dépendances de l’application et PyInstaller installés, depuis la
racine du dépôt

```sh
root="$PWD"
build_root=$(mktemp -d)
python -m PyInstaller --noconfirm --onedir --windowed --name fpdb \
  --distpath "$build_root/dist" --workpath "$build_root/build" --specpath "$build_root" \
  --paths="$root/fpdb_3_legacy" --paths="$root" \
  --additional-hooks-dir="$root/tools/pyinstaller_hooks" \
  --copy-metadata pypoker-eval --hidden-import numpy --hidden-import pokereval \
  --hidden-import fpdb_3_legacy.equity_smoke --hidden-import fpdb_3_legacy.Aux_Hud \
  --hidden-import fpdb_3_legacy.Aux_Classic_Hud --hidden-import fpdb_3_legacy.Mucked \
  --hidden-import fpdb_3_legacy.help_manifest --icon="$root/gfx/fpdb-mac-icon.icns" \
  --add-data "$root/fpdb_3_legacy:fpdb_3_legacy" --add-data "$root/gfx:gfx" \
  --add-data "$root/icons:icons" --add-data "$root/fonts:fonts" \
  --add-data "$root/locale:locale" --add-data "$root/HUD_config.xml:." \
  "$root/fpdb_3_legacy/fpdb.pyw"
python tools/hh_wave3_frozen_smoke.py --bundle "$build_root/dist/fpdb.app"
```

Résultat observé

```json
{"cancel": "passed", "cleanup": "passed", "parser_probe": "passed", "preview": "validated_and_saved", "status": "passed"}
```

Les 38 tests Qt de la matrice et des parcours de dialogue ont réussi avec
`QT_QPA_PLATFORM=offscreen python -m pytest -q -m qt tests/test_hh_batch_qt.py tests/test_hh_batch_qt_privacy.py tests/qt/test_hh_batch_roundtrip_1626.py tests/qt/test_hh_batch_dialog.py`.
Les 38 tests de lancement, CLI et smoke source ont également réussi avec
`python -m pytest -q -m 'qt or not qt' tests/test_hh_batch_frozen_smoke.py tests/test_subprocess_launch.py tests/test_anonymize_hh.py`.
La suite `python -m pytest -q tests/test_hh_batch*.py tests/test_subprocess_launch.py tests/test_anonymize_hh.py`
a donné 310 réussites et 3 tests ignorés. Ces derniers exigent les règles
Windows de partage ou de verrouillage des fichiers et du répertoire courant.
Cette exécution locale ne certifie pas Windows ou Linux.

## Vérification Windows en CI

La matrice Windows exécute les tests de verrouillage natif, de fermeture des
processus et de transport Qt, y compris les parcours du dialogue. Le build
PyInstaller exécute aussi `hh_wave3_frozen_smoke.py` sur le paquet produit.
Le lancement hors écran couvre la validation, l’enregistrement, l’annulation,
le nettoyage et la préservation des sources synthétiques.

Les tests `test_w01_windows_orphan_reaper_waits_for_open_worker_handle`,
`test_w04_open_file_blocks_purge_until_handle_is_closed` et
`test_w03_windows_current_directory_lock_is_real` exigent Windows. Leur résultat
doit être lu dans la CI du SHA concerné avant de conclure sur cette plateforme.

## Aperçu pédagogique empaqueté · #1683

Sur macOS ARM64, le paquet PyInstaller construit depuis `f74eed994` avec
Python 3.11.16 et PySide6 6.12.1 a ouvert les exemples hors ligne, chargé
un fichier synthétique marqué, puis réinitialisé l’aperçu. Le smoke vérifie
le masquage, la préservation du fichier et l’absence des marqueurs dans les
autres fichiers du profil temporaire. Six tests du dialogue ont aussi réussi
avec Qt Cocoa natif. Le smoke empaqueté utilise Qt hors écran.

Sur un paquet de test jetable, après la construction décrite ci-dessus

```sh
python -m tools.hh_sample_frozen_smoke --bundle "$build_root/dist/fpdb.app"
```

Le lanceur ajoute temporairement un module de test au paquet, puis le retire.
Windows et Linux restent à vérifier avec leurs propres paquets.

## Revalidation de la publication · #1626

Sur macOS ARM64, la révision `436110f074230fea75b623e33ba4097364376a66`
a été empaquetée avec Python 3.11.16 et PySide6 6.12.1. Les 115 tests
ci-dessous ont réussi. Ils couvrent notamment les archives modifiées ou
remplacées pendant la vérification, les écritures interrompues, la reprise et
la conservation des fichiers existants.

```sh
QT_QPA_PLATFORM=offscreen python -m pytest -q -o addopts= \
  tests/test_hh_batch_package_1631.py tests/test_hh_batch_archive_recovery.py \
  tests/test_hh_batch_staging_creation.py tests/test_hh_batch_worker_save.py \
  tests/test_subprocess_launch.py tests/test_anonymize_hh.py
python -m tools.hh_wave3_frozen_smoke --bundle "$build_root/dist/fpdb.app"
```

Le smoke du paquet reconstruit a validé le parseur, les lots indépendants,
l’annulation, la création et la réutilisation du mapping privé, la reprise
après arrêt du propriétaire et la publication concurrente avec un seul
gagnant. Les sources synthétiques sont restées intactes. Les résultats
Windows et Linux exigent encore une exécution sur les paquets correspondants.

## Vérification native empaquetée · #1626

Le workflow `history-packaged-native.yml` construit un paquet PyInstaller jetable
sur Windows et Linux, puis exécute `tools.hh_wave3_frozen_smoke` depuis un
répertoire isolé. Il vérifie notamment les deux interruptions de publication,
la reprise, les publications concurrentes et la conservation des sources et du
mapping privé. Le résultat de chaque système doit être lu dans la CI du SHA
concerné avant de conclure à sa prise en charge.

Pour reproduire la construction et le contrôle avec les dépendances de build
installées, lancer `python -m tools.hh_build_frozen_smoke`. Le paquet temporaire
est supprimé à la fin de l’exécution.

## Linux ARM64 isolé · #1626

Le paquet de la révision `a430be30ce30550bc0b2887931ca069421fc1e88` a été
construit et testé dans un conteneur Debian Trixie ARM64 avec Python 3.11.18,
PySide6 6.11.1 et pypoker-eval 1.3.6. Le smoke PyInstaller a réussi avec Qt
hors écran et le réseau désactivé pendant son exécution. Le contexte de
construction contenait une archive du code applicatif et des ressources utiles,
avec exclusion des fichiers nommés PT4.

Le résultat couvre l’aperçu, l’annulation, les lots, la protection des sources,
le mapping privé, les interruptions, la reprise et la publication concurrente.
Le test ne couvre pas Windows, Linux x86-64 ni l’affichage sur un bureau réel.

Pour reproduire depuis une copie propre de la révision à vérifier, préparer un
contexte temporaire avec les seuls fichiers nécessaires, puis construire et lancer
le conteneur. La construction nécessite un accès aux dépendances publiques.

```sh
context=$(mktemp -d)
git archive HEAD -- fpdb_3_legacy gfx icons fonts locale HUD_config.xml.example \
  pyproject.toml uv.lock README.md LICENSE .github/ci-constraints.txt \
  tools/install_ci_dependencies.py tools/hh_build_frozen_smoke.py \
  tools/hh_wave3_frozen_smoke.py tools/frozen_probe_runner.py \
  tools/pyinstaller_hooks ':(exclude,icase,glob)**/*pt4*' | tar -xf - -C "$context"
cp tools/containers/history-smoke.Dockerfile "$context/Dockerfile"
docker build -t fpdb-history-smoke "$context"
docker run --rm --network none fpdb-history-smoke
```

Le résultat attendu se termine par un objet JSON dont `status` vaut `passed`.
Supprimer ensuite le contexte temporaire et l’image si leur conservation est
inutile.

## Aperçu et dialogue empaquetés sous Linux · #1683 et #1630

Sur Debian Trixie ARM64, Python 3.11.18 et PySide6 6.11.1, les deux sondes ont
réussi sur un même paquet PyInstaller jetable. Qt fonctionnait hors écran et
le conteneur n’avait pas d’accès réseau pendant les sondes. Le code applicatif
provenait de `aea36fc2c`, avec les fichiers nommés PT4 exclus du contexte.

Les exemples intégrés ont été validés et bloqués pour l’export. Le fichier
synthétique local a été masqué, puis l’aperçu réinitialisé sans modifier la
source. Le dialogue de lot a validé et enregistré une sortie revue.
Ces résultats ne couvrent pas Windows, Linux x86-64 ni les lecteurs d’écran.

Pour reconstruire et exécuter les deux sondes sur un poste disposant des
dépendances de build

```sh
QT_QPA_PLATFORM=offscreen python -m tools.hh_build_dialog_smoke
```

Le lanceur construit une seule fois et supprime le paquet après les sondes.
Pour reproduire dans le conteneur décrit ci-dessus, utiliser le dépôt complet
comme contexte de build, avec les ressources et les outils de packaging. Le
commit indiqué décrit la mesure historique. Lancer ensuite
`docker run --rm --network none fpdb-history-smoke python -m tools.hh_build_dialog_smoke`.
