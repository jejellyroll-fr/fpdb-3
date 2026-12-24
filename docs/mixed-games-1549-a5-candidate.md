# A-5 Triple Draw room candidate

The versioned candidate in `draw_room_evidence.py` records Phenom Poker
fixed-limit cash rules and the evidence for each property. The operator's
[Draw rules](https://phenompoker.com/rules/draw/) describe three draws,
small/small/big/big sizing, four bets or raises excluding the big blind,
and a cash exception when the round starts with two players. The tournament
exception uses the remaining field and requires a separate profile.

The [operator terms](https://phenompoker.com/terms-of-service) identify
Phenom Poker S.A. and its stated Anjouan license. A license does not establish
a hand's jurisdiction. The rules page was accessed on 2026-12-24 and does not
supply an effective date. The candidate version identifies this evidence
snapshot only.

The treatment of already all-in players, short-all-in reopening, cumulative
increases and partial cap consumption remain unknown. The published timeout
behavior does not establish whether an export contains a cause field.

## Activation

The candidate is disabled. A matching native A-5 fixed-limit cash export,
verified parser sizing and decision-level reconciliation are still needed.
The separately evidenced 2-7 cash parser and A-5 tournament sample do not
establish A-5 cash support. A future activation must supply an evidenced
hand jurisdiction and effective date, and an explicit production approval.
The resolver checks the exact site, variant, format and limit, the matching
parser capability, and the hand jurisdiction and date. It never substitutes
2-7 rules. The optional `rule_jurisdiction` hand attribute must come from
verified source metadata before any candidate can be activated.

## Français

Le candidat Phenom A-5 Triple Draw Fixed Limit cash reste désactivé.
Les sources officielles documentent la structure et une partie du plafond.
Le traitement des joueurs à tapis et la réouverture restent inconnus.
Une exportation native A-5 cash autorisée, la vérification des décisions,
la juridiction applicable et la date d’effet sont nécessaires avant activation.
