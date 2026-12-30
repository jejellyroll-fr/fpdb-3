# Post-session chip flows

Open **Cash → Chip flows** from the main menu or navigation sidebar. Choose a
date range, game type and maximum number of recent hands, then load the sample.
The date range is inclusive. Select a currency or tournament event before
reading the totals. Tournament chips are kept separate for each event and never
added to cash amounts.

The three views use the same reconciled sample.

* **Player net changes** shows each player's gains or losses against the pot.
* **Heads-up net transfers** offsets the losing player's net loss against the
  winning player's net gain when exactly two contributors are involved. Charges
  remain unassigned to either player.
* **Pot contributions and collections** shows the recorded amounts into and out
  of the pot. Multiway awards are not allocated to individual opponents.

Select a diagram path or table row to see the contributing hands. Double-click
a hand to open the replayer. Narrow windows provide separate diagram and table
tabs. The table also remains available when the diagram has too many nodes.

## Accounting and limitations

Amounts are reconciled in integer units before aggregation. Net commitments
include common contributions, and collections plus stored rake must equal the
stored final pot. Missing or inconsistent totals, cashouts and external splash
or bomb money are excluded and counted in the status. No hand records are changed.

The stored hand tables generally contain net commitments only. They do not
preserve reliable gross contributions, uncalled-return amounts, or per-pot and
per-board award provenance. The database view therefore uses hand-level totals.
The reconciliation API can retain explicitly supplied pot and board identities
and validate explicit returns when available. It never reconstructs missing
provenance or assigns fees to a player. Stored rake is used as recorded; this is
not an independent rake calculation.
