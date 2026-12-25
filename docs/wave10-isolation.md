# Isolation PT4

La référence initiale de development est
`468d6683b1bcf8c81cd861b2ee5cef947df723b9`. Les travaux Mixed Games ont été
réalisés dans de nouveaux worktrees. Le statut de l’espace utilisateur initial
est resté identique. Aucun audit privé, script de comparaison, accès à une
base PokerTracker ou service PT4 n’a été utilisé. Aucun service existant n’a
été arrêté ou redémarré.

Les chemins protégés sont listés dans le [manifeste](wave10-execution-manifest.json).
Le contrôle du diff cumulatif ne relève aucun changement sur ces chemins.
Les modifications partagées de `Hand.py` et de la configuration du site
Phenom sont couvertes par les tests de reconstruction et de migration.
Le modèle racine versionné `HUD_config.xml` passe de 106 à 107 et ajoute le site
Phenom désactivé. Ses autres paramètres sont inchangés. Le contrôle officiel
des versions de modèles passe. La configuration de l’espace utilisateur n’a
pas été modifiée.

Les métadonnées des 330 worktrees préexistants ont été comparées. Six
références locales ont évolué sur des branches Wave 9 ou de correction
indépendante. Le manifeste conserve les SHA observés. Aucun changement de
fichiers n’a été effectué dans ces worktrees. La PR PT4 #1553 a évolué pendant la campagne, puis a été fusionnée indépendamment à `186226e836c7a7c4ec7296b3eed56d4b0a5f1b36`. La fusion amont #1635 a également ajouté des chemins PT4 protégés. Au SHA `64c666146837e1fddf240f507d067e002f55fbd9`, 31 chemins protégés sont hérités de development et 46 sont recensés. Le diff de la campagne contre development ne modifie aucun chemin protégé. La campagne Mixed Games n’a effectué aucune écriture sur ces branches. Le journal Git indique aussi une avance de la référence de suivi locale `origin/codex/pt4-wave17-top20-live` par `fetch origin` à 17 h 01 UTC+1. Aucun worktree ni branche locale PT4 n’a été modifié par la campagne. Les PR #1479, #1493 et #1555 étaient déjà fusionnées.

La vérification de fraîcheur du Stats Guide a réussi. Le générateur officiel
calcule ses comparaisons synthétiques en mémoire. Aucun script d’audit PT4
n’a été lancé.

## Reproduction du manifeste

Dans un checkout dédié, relever les SHA initial et development du manifeste.
Après avoir préparé les fichiers du rapport, produire les listes
de chemins avec Git en conservant les séparateurs NUL. Utiliser un shell POSIX
ou `cmd.exe` sous Windows pour préserver les octets de la redirection.

~~~sh
git diff --cached --no-renames --name-only -z DEVELOPMENT_SHA > changed-paths.nul
git diff --no-renames --name-only -z >> changed-paths.nul
git ls-files --others --exclude-standard -z >> changed-paths.nul
git diff --no-renames --name-only -z INITIAL_SHA DEVELOPMENT_SHA > upstream-paths.nul
uv run --no-sync python tools/wave10_execution_manifest.py --initial initial-isolation.json --status pr-status.json --isolation isolation-final.json --validation merge-tree-validation.json --suite-summary suite-summary.json --post-merge post-merge-ci.json --changed-paths changed-paths.nul --upstream-paths upstream-paths.nul --output docs/wave10-execution-manifest.json --matrix docs/wave10-pr-review-matrix.md
~~~

Les entrées de suivi GitHub et de tests sont les relevés de campagne. Les listes
de chemins doivent être produites depuis les SHA indiqués. Le générateur vérifie
les chemins protégés et lit le HEAD du checkout. Les relevés volumineux restent
locaux et les résultats nécessaires sont conservés dans le manifeste.

Le générateur assemble les relevés fournis et les métadonnées Git. Les résultats de tests consignés ne constituent pas une attestation indépendante de leur exécution.

Les checks proviennent des API GitHub des exécutions et statuts du SHA indiqué. Le générateur rejette les checks sans SHA correspondant au HEAD.
