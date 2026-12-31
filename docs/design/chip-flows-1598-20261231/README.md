# Chip Flows · Post-session review

Part of [#1598](https://github.com/jejellyroll-fr/fpdb-3/issues/1598) under the Research section of [#435](https://github.com/jejellyroll-fr/fpdb-3/issues/435). These design references illustrate a native PySide6 interaction. All player names, cards, hands and results are synthetic.

[Download the offline prototype](./FPDB-3-Chip-Flows.html?raw=true) · [Open the full-size view](./FPDB-3-Flux-Hero.png)

![Hero loss selection and participating hands](./FPDB-3-Flux-Hero.png)

## Walkthrough

1. Download the HTML and open it locally. The first screen shows Hero's losses. Select **Vue initiale** to see the startup state and **Analyser la sélection** to load the sample.
2. On the default seven-day cash sample, 147 of 156 hands reconcile. Inspect the nine exclusions. Hero has 52 winning hands worth €103.45 and 31 losing hands worth €36.56. The net result is +€66.89. The €22.80 rake belongs to the whole selected group.
3. Select **Pertes** and sort by amount. The largest loss is hand 85126 at −€4.76. **Rejouer** illustrates the amounts in three steps. Production should open the existing replayer with the exact hand ID.
4. Switch between **Flux** and **Tableau**, then try **Duels HU** and **Mises et encaissements**. Choose **Aujourd’hui** to exercise the empty sample. Change to 30 days and all formats to switch currencies and tournaments.
5. The prototype uses an anchor date of 31 December 2026. Its deterministic sample illustrates layout only. Do not copy its generator, HTML renderer or mock review into FPDB. Load dates and authorized cards only when available, and respect the active theme, deck and visibility rules.

## Audit de l’interface

Référence [development e88b8d039](https://github.com/jejellyroll-fr/fpdb-3/tree/e88b8d039c9ff2177a471d8f370098bba8858842) après la PR #2060. Les deux fichiers Python de Chip Flows sont identiques à ceux de la révision 80a41ce87 identifiée sur la capture. Des modifications locales de cette installation restent possibles.

- La saisie des dates, les contrôles sur deux colonnes et le bouton sur toute la largeur repoussent les résultats. Avant la recherche, le graphique annonce déjà une absence de flux. Présenter une seule action principale et distinguer l’attente, une recherche vide, les exclusions, l’absence de duel et un échec.
- Les effectifs examinés et exclus portent sur le rapport global. Les résultats, le nombre de duels et les frais portent sur le groupe choisi. Afficher ces deux périmètres séparément. Éviter les taux qui mélangent leurs dénominateurs.
- Montrer le sens et le montant sans dépendre de la couleur. Le nœud Pot empêche de suggérer en multiway une dette entre deux sièges. Les rubans et le tableau doivent produire la même sélection, y compris au clavier.
- Préserver le diagramme circulaire existant et le tableau accessible. Le Sankey est la vue proposée par défaut. Si l’espace manque, privilégier les valeurs et le tableau. La maquette décrit l’intention, pas une dimension minimale de fenêtre.
- Le modèle contient déjà les montants des sources. Le panneau peut les exploiter et ouvrir le replayer existant. Les cartes et horodatages nécessitent un enrichissement local en lecture seule. La base actuelle ne fournit généralement que des totaux par main. N’inventer aucune attribution au pot ou au board.

## Two independent checks of the current Python model

The following checks ran directly against the unmodified `chip_flows.py` blob `577a7011919139f9d53d4e32da34a586a11043b0`. They exercise in-memory ledgers independently of the HTML. They do not certify database servers, native Qt or the completeness of stored pot identities.

| Scenario | Observed | UI acceptance |
| --- | --- | --- |
| Hand 5, two explicit pot/board slices | Player 3 gains 25 and loses 30. Player 2 gains 25 and 30 from separate slices. | In player balance, show one losing hand at −5 for player 3 and one winning hand at +55 for player 2. Expand both source slices. In flow detail preserve the original direction and amount. |
| EUR, USD and one inconsistent total | Three examined, two resolved, one excluded. Each currency has one resolved HU hand. | Show 2/3 globally and 1 in the selected group. On each valid hand show −100, +95, rake 5, direct offset 95. |

<details><summary>Reproduce from the project root using the existing Python environment</summary>

```python
from fpdb_3_legacy.chip_flows import FlowUnit, HandLedger, SeatLedger, aggregate_flows

u = FlowUnit("cash", "EUR")
def deal(hand, pot, board, bets, awards, fee=0, unit=u):
    seats = tuple(SeatLedger(i,i,b,a) for i,(b,a) in enumerate(zip(bets,awards),1))
    return HandLedger(hand,unit,seats,sum(bets),fee,pot_id=pot,board_id=board)

def changes(group, pid):
    return [(e.edge.amount if e.edge.target==pid else -e.edge.amount,
             tuple((s.hand_id,s.pot_id,s.board_id,s.amount) for s in e.sources))
            for e in group.edges if e.edge.kind=='change' and pid in (e.edge.source,e.edge.target)]

# Main pot shared by 2 and 3. Player 3 also loses the separate side pot to 2.
main = deal(5,0,1,[50,50,50],[0,75,75])
side = deal(5,1,2,[0,30,30],[0,60,0])
r = aggregate_flows([main,side])
g = r.groups[0]
assert (r.examined,g.resolved)==(1,1)
a = changes(g,3)
assert sorted(x[0] for x in a)==[-30,25]
assert sum(x[0] for x in a)==-5
assert changes(g,2)[0][0]==55 and len(changes(g,2)[0][1])==2
print('one hand, player 3:',a,'net = -5', 'player 2:',changes(g,2))
r2 = aggregate_flows([deal(8,None,None,[100,100],[0,195],5),deal(9,None,None,[100,100],[0,195],5,FlowUnit("cash","USD")),deal(10,None,None,[100,100],[0,194],5)])
assert (r2.examined,sum(g.resolved for g in r2.groups),r2.exclusions)==(3,2,(('not_conserved',1),))
for g in r2.groups:
    assert [e.edge.amount for e in g.edges if e.edge.kind=='net']==[95]
    assert [changes(g,i)[0][0] for i in [1,2]]==[-100,95]
print('all: 3 examined, 2 reconciled, 1 excluded; each currency: 1 reconciled, HU 95')
```
</details>
