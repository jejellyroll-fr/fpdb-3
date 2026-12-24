# Fixed Limit decision policies

The pre-action timeline records the live price separately from cap units.
A live big blind can consume one cap unit or none. Dead posts never set
the price. A short big blind sets the nominal price while another player
can respond, and its actual contribution remains separate. Opening bets and
partial all-ins have independent cap policies. The legacy partial policy
retains the old threshold-based accounting for existing callers.
Accumulated short raises require a full bet increment. When the cumulative
policy is unset, a boundary affected by that accumulation remains unknown.
Callers relying on historical accumulation must explicitly set
`cumulative_short_all_ins=True`.

The heads-up exception can be evaluated at the start of the hand, at the
start of the betting round, or at the current decision. A policy can also
disable it, leave it unknown, or use the explicitly supplied tournament
field size or table capacity. A non-folded player who is all-in remains in
the hand. The number of players with chips and the number of opponents
able to respond are separate facts. The policy must specify which population
it uses. An unknown tournament field cannot be inferred from table seats.

Reopening uses the configured all-in threshold for each actor. A player
who has not acted retains their right independently of a previous actor.
Multiple short increases reopen action only when the policy explicitly
allows accumulation. Unknown thresholds and uncertain cap accounting leave
dependent raise rights unknown. The first opening bet remains available
when its legality is demonstrable despite an unknown cap.

The Research decision ledger exposes the policy and the pre-action facts
in `fixed_limit_facts`. Values are captured before the recorded response.
Synthetic policies in the tests establish behavior of the engine only.
PokerStars.COM 2-7 cash retains unknown cap and reopening rules. No A-5
production profile is enabled by this change.

## Français

La chronologie distingue le prix à payer des unités consommées sur le
plafond. La grosse blind vivante peut compter ou non. Les mises mortes
ne fixent jamais le prix. Une grosse blind insuffisante conserve le prix
nominal lorsqu’un adversaire peut répondre. Les règles de comptabilisation
de la mise initiale et des relances partielles sont indépendantes.
Le cumul exige une mise complète. Si sa politique est inconnue, le plafond
concerné reste inconnu. Les appelants qui utilisent le cumul historique
doivent définir explicitement `cumulative_short_all_ins=True`.

L’exception heads-up peut être évaluée au début de la main, au début du
tour ou à la décision courante. Elle peut aussi être désactivée, inconnue
ou dépendre du nombre de joueurs du tournoi ou de la capacité de la table.
Un joueur à tapis reste dans la main. Le nombre de joueurs capables de
répondre est distinct. Une population de tournoi inconnue reste inconnue.

La réouverture est calculée pour chaque joueur avec un seuil explicite.
Le cumul des relances partielles exige une règle explicite. Le registre
Research conserve les faits et la politique avant la décision dans
`fixed_limit_facts`. Les profils synthétiques servent uniquement aux
tests. Les règles de plafond et de réouverture PokerStars.COM 2-7 cash
restent inconnues et aucun profil A-5 de production n’est activé.
