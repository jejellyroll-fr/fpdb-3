# Performances Wave 10

Les dix répétitions utilisent les mêmes 20 mains sur macOS ARM64, Python
3.12.14 et une base SQLite neuve. La référence est `468d6683`. La mesure
Wave 10 précède les derniers ajustements visuels. Les mesures portent sur ce
petit corpus et ne permettent pas de conclure à l’échelle de production.

| Mesure | Référence médiane / p95, ms | Wave 10 médiane / p95, ms | Delta médiane |
|---|---:|---:|---:|
| Import | 143,889 / 212,065 | 144,204 / 194,111 | +0,2 % |
| Reconstruction du cache | 15,273 / 17,210 | 15,912 / 18,966 | +4,2 % |
| Research à froid | 12,088 / 22,060 | 13,679 / 17,295 | +13,2 % |
| Research à chaud | 11,502 / 13,166 | 12,463 / 13,777 | +8,4 % |
| Requête HUD | 0,489 / 1,576 | 0,514 / 1,523 | +5,1 % |

Le débit médian passe de 139,0 à 138,7 mains/s. Le pic mémoire passe de
159 105 024 à 159 236 096 octets. Les fichiers SQLite font chacun 1 060 864
octets. Les appels SQL restent à 285 à l’import, 49 à froid, 43 à chaud, 5 à
la reconstruction et 1 pour la requête HUD. Le surcoût Research à chaud
approche 1 ms. Le profilage signale le contrôle des preuves de tirage.

Les résultats agrégés sont disponibles pour la [référence](wave10-qa/benchmark-baseline.json)
et [Wave 10](wave10-qa/benchmark-wave10.json). Le script de mesure
[wave10_nonregression.py](../tools/wave10_nonregression.py) permet de reproduire
les essais. Les mesures Phenom synthétiques par backend figurent dans
[la documentation de l’importeur](mixed-games-wave10-phenom-import.md).
