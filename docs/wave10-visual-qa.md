# Vérification visuelle Wave 10

Les fenêtres Qt Research ont été ouvertes hors écran avec une base isolée et
des données anonymisées. Les essais couvrent les thèmes clair et sombre,
l’anglais et le français, les largeurs de 640 et 1 280 pixels et le passage
de 1 600 à 640 pixels. La sélection cumulative ciblée a réussi 13 tests.
La sélection plus large Research/HUD avait réussi 89 tests sur la branche QA.
Sur la révision stable `23ad3f766`, une sélection élargie a réussi 242 tests
Qt et en a ignoré un. Elle comprend également les tests Tiramisu de development.

| Écran et scénario | Preuve | Résultat |
|---|---|---|
| Résumé français avant/après | Captures privées locales | Troncature reproduite et corrigée |
| Matrice compacte, thème sombre | Capture privée locale | Version de règle lisible, défilement horizontal |
| Taux en anglais, thème clair | Capture privée locale | Zéro, inconnu et non pris en charge distingués |
| Tri, filtre et ouverture d’une main | Test d’interaction Qt | Main sélectionnée conservée |
| HUD sur une table réelle | Aucun client actif utilisé | Non vérifié |
| Écrans physiques et autres systèmes | Aucune capture correspondante | Non vérifié |

Les captures ont été examinées et restent dans les artefacts privés de la
session. Elles ne sont pas publiées dans Git. Le contrôle automatisé couvre
les interactions et la géométrie des scénarios cités.

## Audit et contrat du Replayer

L’audit global borné a échoué. Il a ouvert 839 couples surface/variante,
atteint 764 états et laissé 76 variantes non ouvertes pour cause de délai,
d’échec ou d’état inaccessible. Il a signalé 1 227 nouveaux constats et
4 831 constats connus. Ces nombres ne mesurent pas les régressions imputables
à Wave 10. La couverture classe 67 surfaces, dont deux sans preuve d’audit ou
de test comportemental.

Le contrat du Replayer a réussi 36 cas et la suite comportementale 84 tests.
Aucune maquette de référence n’était disponible. Les positions et l’animation
des tirages des mains natives A-5 restent à vérifier.

Une étiquette de durée était tronquée dans Research. Le panneau réserve
désormais davantage de largeur et permet le défilement. Après correction,
l’audit ciblé a ouvert quatre variantes et huit états sans nouveau défaut
de widget. Il ne valide pas le contraste de tous les écrans.

## Reproduction

`QT_QPA_PLATFORM=offscreen uv run --no-sync pytest -m qt -q tests/qt/test_wave10_research_layout.py tests/qt/test_wave10_theme_state.py tests/qt/test_wave8_draw_visual.py`
