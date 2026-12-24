"""Game and tournament type persistence queries."""

from __future__ import annotations


def game_type_queries(db_server: str) -> dict[str, str]:
    """Return game/tournament type lookup and persistence queries.

    ``limitType`` is deliberately part of both game lookups.  It is a required
    dimension of ``Gametypes`` and distinguishes variants that otherwise share
    the same site, category, stakes and table size.
    """
    query: dict[str, str] = {}
    query["getGametypeFL"] = """SELECT id
                                       FROM Gametypes
                                       WHERE siteId=%s
                                       AND   type=%s
                                       AND   category=%s
                                       AND   limitType=%s
                                       AND   smallBet=%s
                                       AND   bigBet=%s
                                       AND   maxSeats=%s
                                       AND   ante=%s
    """

    query["getGametypeNL"] = """SELECT id
                                       FROM Gametypes
                                       WHERE siteId=%s
                                       AND   type=%s
                                       AND   category=%s
                                       AND   limitType=%s
                                       AND   currency=%s
                                       AND   mix=%s
                                       AND   (smallBlind=%s OR (smallBlind IS NULL AND <nullblind> IS NULL))
                                       AND   (bigBlind=%s OR (bigBlind IS NULL AND <nullblind> IS NULL))
                                       AND   maxSeats=%s
                                       AND   ante=%s
                                       AND   buyinType=%s
                                       AND   fast=%s
                                       AND   newToGame=%s
                                       AND   homeGame=%s
                                       AND   split=%s
    """

    query[
        "insertGameTypes"
    ] = """insert into Gametypes (siteId, currency, type, base, category, limitType, hiLo, mix,
                                           smallBlind, bigBlind, smallBet, bigBet, maxSeats, ante, buyinType, fast, newToGame, homeGame, split)
                                       values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)"""

    query["isAlreadyInDB"] = """SELECT H.id FROM Hands H
                                     INNER JOIN Gametypes G ON (H.gametypeId = G.id)
                                     WHERE siteHandNo=%s AND G.siteId=%s<heroSeat>
    """

    # PostgreSQL only, see Database.preload_duplicate_check.
    query["hands_already_stored"] = """SELECT H.siteHandNo, G.siteId, H.heroSeat FROM Hands H
                                            INNER JOIN Gametypes G ON (H.gametypeId = G.id)
                                            WHERE H.siteHandNo = ANY(%s::bigint[]) AND G.siteId = ANY(%s::int[])
    """

    query["getTourneyTypeIdByTourneyNo"] = """SELECT tt.id,
                                                          tt.siteId,
                                                          tt.currency,
                                                          tt.buyin,
                                                          tt.fee,
                                                          tt.category,
                                                          tt.limitType,
                                                          tt.maxSeats,
                                                          tt.sng,
                                                          tt.knockout,
                                                          tt.koBounty,
                                                          tt.progressive,
                                                          tt.rebuy,
                                                          tt.rebuyCost,
                                                          tt.addOn,
                                                          tt.addOnCost,
                                                          tt.speed,
                                                          tt.shootout,
                                                          tt.matrix,
                                                          tt.fast,
                                                          tt.stack,
                                                          tt.step,
                                                          tt.stepNo,
                                                          tt.chance,
                                                          tt.chanceCount,
                                                          tt.multiEntry,
                                                          tt.reEntry,
                                                          tt.homeGame,
                                                          tt.newToGame,
                                                          tt.split,
                                                          tt.fifty50,
                                                          tt.time,
                                                          tt.timeAmt,
                                                          tt.satellite,
                                                          tt.doubleOrNothing,
                                                          tt.cashOut,
                                                          tt.onDemand,
                                                          tt.flighted,
                                                          tt.guarantee,
                                                          tt.guaranteeAmt,
                                                          tt.lottery,
                                                          tt.multiplier
                                                FROM TourneyTypes tt
                                                INNER JOIN Tourneys t ON (t.tourneyTypeId = tt.id)
                                                WHERE t.siteTourneyNo=%s AND tt.siteId=%s
    """

    # Keep this order in sync with insertTourneyType and the persistence row.
    # Most dimensions are nullable in at least one supported schema. SQL '='
    # cannot find a previously inserted row when any of them is NULL.
    type_lookup = """SELECT id FROM TourneyTypes WHERE siteId=%s
        AND currency IS %s AND buyin IS %s AND fee IS %s AND category IS %s
        AND limitType IS %s AND maxSeats IS %s AND sng IS %s AND knockout IS %s
        AND koBounty IS %s AND progressive IS %s AND rebuy IS %s AND rebuyCost IS %s
        AND addOn IS %s AND addOnCost IS %s AND speed IS %s AND shootout IS %s
        AND matrix IS %s AND fast IS %s AND stack IS %s AND step IS %s
        AND stepNo IS %s AND chance IS %s AND chanceCount IS %s AND multiEntry IS %s
        AND reEntry IS %s AND homeGame IS %s AND newToGame IS %s AND split IS %s
        AND fifty50 IS %s AND time IS %s AND timeAmt IS %s AND satellite IS %s
        AND doubleOrNothing IS %s AND cashOut IS %s AND onDemand IS %s AND flighted IS %s
        AND guarantee IS %s AND guaranteeAmt IS %s AND lottery IS %s AND multiplier IS %s
    """
    operator = {"sqlite": "IS", "postgresql": "IS NOT DISTINCT FROM", "mysql": "<=>"}[db_server]
    query["getTourneyTypeId"] = type_lookup.replace(" IS %s", f" {operator} %s")

    query["insertTourneyType"] = """insert into TourneyTypes (
                                               siteId, currency, buyin, fee, category, limitType, maxSeats, sng, knockout, koBounty, progressive,
                                               rebuy, rebuyCost, addOn, addOnCost, speed, shootout, matrix, fast,
                                               stack, step, stepNo, chance, chanceCount, multiEntry, reEntry, homeGame, newToGame, split,
                                               fifty50, time, timeAmt, satellite, doubleOrNothing, cashOut, onDemand, flighted, guarantee, guaranteeAmt,
                                               lottery, multiplier
                                               )
                                          values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                                                  %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
    """

    if db_server == "sqlite":
        query["updateTourneyTypeId"] = """UPDATE Tourneys
                                            SET tourneyTypeId = %s
                                            WHERE tourneyTypeId in (SELECT id FROM TourneyTypes WHERE siteId=%s)
                                            AND siteTourneyNo=%s
        """
    elif db_server == "postgresql":
        query["updateTourneyTypeId"] = """UPDATE Tourneys t
                                            SET tourneyTypeId = %s
                                            FROM TourneyTypes tt
                                            WHERE t.tourneyTypeId = tt.id
                                            AND tt.siteId=%s
                                            AND t.siteTourneyNo=%s
        """
    else:
        query[
            "updateTourneyTypeId"
        ] = """UPDATE Tourneys t INNER JOIN TourneyTypes tt ON (t.tourneyTypeId = tt.id)
                                            SET tourneyTypeId = %s
                                            WHERE tt.siteId=%s AND t.siteTourneyNo=%s
        """

    query["selectTourneyWithTypeId"] = """SELECT id
                                            FROM Tourneys
                                            WHERE tourneyTypeId = %s
    """

    query["deleteTourneyTypeId"] = """DELETE FROM TourneyTypes WHERE id = %s
    """

    # The params used only in an "IS NULL" check give the driver no type
    # context: psycopg 3 with server-side binding raises IndeterminateDatatype
    # on them. Render them with an explicit cast per backend (the <signed>
    # token pattern used in database_hud_stats.py). The placeholder count is
    # unchanged, so existing bind sites keep working; sqlite placeholders are
    # rewritten to "?" later by finalize_query_placeholders and need no cast.
    null_blind_param = {"postgresql": "%s::bigint", "mysql": "CAST(%s AS SIGNED)"}.get(db_server, "%s")
    query["getGametypeNL"] = query["getGametypeNL"].replace("<nullblind>", null_blind_param)
    return query
