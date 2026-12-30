# Player scatter plot

Open **Research → Player scatter plot** to explore completed UTC days of cash
games. Choose a compatible game, betting structure, currency, table size and
ante from the game selector. Mixed games, tournaments and the current UTC day
are excluded.

Open **Filters and axes** to choose the date range, axes and minimum samples.
The default axes are VPIP and realized big blinds per 100 hands. VPIP and PFR
use the stored native opportunity counters. The win rate sums each hand's
profit divided by that hand's big blind, then divides by the number of hands.
It is unavailable if any hand cannot be priced in big blinds. A zero value is
displayed as zero. Missing values and insufficient samples are omitted.

Select a point or drag a rectangle to filter the player table. Select a row
and open **Source hands** to inspect the same hand population in the replayer.
Players are scoped by room. The hero flag comes from the local player record.
The table remains usable with the keyboard when the plotting library is absent.

**Save settings** stores the game, date range, axes and thresholds locally.
**Export anonymous CSV** writes only the displayed numeric measures and sample
counts with newly shuffled labels. It omits names, sites, database IDs and
notes. Rare combinations of statistics may still be recognizable to someone
with outside knowledge, so review the file before sharing it.
