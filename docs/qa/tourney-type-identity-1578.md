# Tourney type identity

The importer compares all inserted type dimensions. Unknown values remain
NULL, and an explicit zero remains zero. PartyPoker histories with a known
buy-in and no fee now retain an unknown fee until a later record supplies it.
Previously imported zero fees may have been genuine or may have represented
missing data. This change cannot distinguish those historical rows.

To count pre-existing duplicate groups, run this read-only query on an
authorized database. SQL grouping places NULL values in the same group.
The query performs no writes. Consolidation and foreign-key rewrites are
outside this fix.

```sql
SELECT COUNT(*) AS duplicate_groups, SUM(n - 1) AS excess_rows
FROM (
    SELECT COUNT(*) AS n
    FROM TourneyTypes
    GROUP BY siteId, currency, buyin, fee, category, limitType, maxSeats,
        sng, knockout, koBounty, progressive, rebuy, rebuyCost, addOn,
        addOnCost, speed, shootout, matrix, fast, stack, step, stepNo,
        chance, chanceCount, multiEntry, reEntry, homeGame, newToGame,
        split, fifty50, time, timeAmt, satellite, doubleOrNothing,
        cashOut, onDemand, flighted, guarantee, guaranteeAmt, lottery,
        multiplier
    HAVING COUNT(*) > 1
) AS duplicate_types;
```
