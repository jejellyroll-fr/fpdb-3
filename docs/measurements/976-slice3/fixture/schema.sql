index Backings_playerId_idx;
CREATE INDEX Backings_playerId_idx ON Backings(playerId)

index Backings_tourneysPlayersId_idx;
CREATE INDEX Backings_tourneysPlayersId_idx ON Backings(tourneysPlayersId)

index Boards_handId_idx;
CREATE INDEX Boards_handId_idx ON Boards(handId)

index CardsCache_Compound_idx;
CREATE UNIQUE INDEX CardsCache_Compound_idx ON CardsCache(weekId, monthId, gametypeId, tourneyTypeId, playerId, startCards)

index Gametypes_siteId_idx;
CREATE INDEX Gametypes_siteId_idx ON Gametypes(siteId)

index HandsActions_actionId_idx;
CREATE INDEX HandsActions_actionId_idx ON HandsActions(actionId)

index HandsActions_actionType_idx;
CREATE INDEX HandsActions_actionType_idx ON HandsActions(actionType)

index HandsActions_handId_idx;
CREATE INDEX HandsActions_handId_idx ON HandsActions(handId)

index HandsActions_playerId_idx;
CREATE INDEX HandsActions_playerId_idx ON HandsActions(playerId)

index HandsActions_street_idx;
CREATE INDEX HandsActions_street_idx ON HandsActions(street)

index HandsPlayers_handId_idx;
CREATE INDEX HandsPlayers_handId_idx ON HandsPlayers(handId)

index HandsPlayers_playerId_idx;
CREATE INDEX HandsPlayers_playerId_idx ON HandsPlayers(playerId)

index HandsPlayers_tourneysPlayersId_idx;
CREATE INDEX HandsPlayers_tourneysPlayersId_idx ON HandsPlayers(tourneysPlayersId)

index HandsPots_handId_idx;
CREATE INDEX HandsPots_handId_idx ON HandsPots(handId)

index HandsPots_playerId_idx;
CREATE INDEX HandsPots_playerId_idx ON HandsPots(playerId)

index HandsStove_handId_idx;
CREATE INDEX HandsStove_handId_idx ON HandsStove(handId)

index HandsStove_playerId_idx;
CREATE INDEX HandsStove_playerId_idx ON HandsStove(playerId)

index Hands_fileId_idx;
CREATE INDEX Hands_fileId_idx ON Hands(fileId)

index Hands_gametypeId_idx;
CREATE INDEX Hands_gametypeId_idx ON Hands(gametypeId)

index Hands_sessionId_idx;
CREATE INDEX Hands_sessionId_idx ON Hands(sessionId)

index Hands_tourneyId_idx;
CREATE INDEX Hands_tourneyId_idx ON Hands(tourneyId)

index HudCache_Compound_idx;
CREATE UNIQUE INDEX HudCache_Compound_idx ON HudCache(gametypeId, playerId, seats, position, tourneyTypeId, styleKey)

index HudCache_gametypeId_idx;
CREATE INDEX HudCache_gametypeId_idx ON HudCache(gametypeId)

index HudCache_playerId_idx;
CREATE INDEX HudCache_playerId_idx ON HudCache(playerId)

index HudCache_tourneyTypeId_idx;
CREATE INDEX HudCache_tourneyTypeId_idx ON HudCache(tourneyTypeId)

index Players_siteId_idx;
CREATE INDEX Players_siteId_idx ON Players(siteId)

index PositionsCache_Compound_idx;
CREATE UNIQUE INDEX PositionsCache_Compound_idx ON PositionsCache(weekId, monthId, gametypeId, tourneyTypeId, playerId, seats, maxPosition, position)

index RawHands_id_idx;
CREATE INDEX RawHands_id_idx ON RawHands(id)

index RawTourneys_id_idx;
CREATE INDEX RawTourneys_id_idx ON RawTourneys(id)

index SessionsCache_Compound_idx;
CREATE INDEX SessionsCache_Compound_idx ON SessionsCache(gametypeId, playerId)

index SessionsCache_gametypeId_idx;
CREATE INDEX SessionsCache_gametypeId_idx ON SessionsCache(gametypeId)

index SessionsCache_playerId_idx;
CREATE INDEX SessionsCache_playerId_idx ON SessionsCache(playerId)

index SessionsCache_sessionId_idx;
CREATE INDEX SessionsCache_sessionId_idx ON SessionsCache(sessionId)

index Sessions_monthId_idx;
CREATE INDEX Sessions_monthId_idx ON Sessions(monthId)

index Sessions_weekId_idx;
CREATE INDEX Sessions_weekId_idx ON Sessions(weekId)

index TourneyTypes_siteId_idx;
CREATE INDEX TourneyTypes_siteId_idx ON TourneyTypes(siteId)

index TourneysCache_Compound_idx;
CREATE UNIQUE INDEX TourneysCache_Compound_idx ON TourneysCache(tourneyId, playerId)

index TourneysCache_playerId_idx;
CREATE INDEX TourneysCache_playerId_idx ON TourneysCache(playerId)

index TourneysCache_sessionId_idx;
CREATE INDEX TourneysCache_sessionId_idx ON TourneysCache(sessionId)

index TourneysCache_tourneyId_idx;
CREATE INDEX TourneysCache_tourneyId_idx ON TourneysCache(tourneyId)

index TourneysPlayers_playerId_idx;
CREATE INDEX TourneysPlayers_playerId_idx ON TourneysPlayers(playerId)

index Tourneys_sessionId_idx;
CREATE INDEX Tourneys_sessionId_idx ON Tourneys(sessionId)

index Tourneys_tourneyTypeId_idx;
CREATE INDEX Tourneys_tourneyTypeId_idx ON Tourneys(tourneyTypeId)

index action_bubble_factor_tourney;
CREATE INDEX action_bubble_factor_tourney ON ActionBubbleFactors (tourneyId)

index aofanalyses_decision_idx;
CREATE INDEX aofanalyses_decision_idx ON AofDecisionAnalyses (decisionId)

index aofanalyses_status_idx;
CREATE INDEX aofanalyses_status_idx ON AofDecisionAnalyses (status)

index aofdecisions_hand_idx;
CREATE INDEX aofdecisions_hand_idx ON AofDecisions (handId)

index aofdecisions_player_idx;
CREATE INDEX aofdecisions_player_idx ON AofDecisions (playerId)

index aofdecisions_range_idx;
CREATE INDEX aofdecisions_range_idx ON AofDecisions
               (category, role, activeOpponents, handId, cardsObservable)

index boardfeatures_hand_idx;
CREATE INDEX boardfeatures_hand_idx ON BoardFeatures (handId)

index boardfeatures_texture_idx;
CREATE INDEX boardfeatures_texture_idx ON BoardFeatures (textureMask)

index cards_idx;
CREATE UNIQUE INDEX cards_idx ON StartCards (category, rank)

index cash_idx;
CREATE INDEX cash_idx ON HandsPlayers (startCash)

index certification_actions_hand;
CREATE INDEX certification_actions_hand ON HandsActions (handId)

index certification_hands_start;
CREATE INDEX certification_hands_start ON Hands (startTime)

index certification_players_hand;
CREATE INDEX certification_players_hand ON HandsPlayers (handId)

index eff_stack_idx;
CREATE INDEX eff_stack_idx ON HandsPlayers (effStack)

index handactions_action_street_idx;
CREATE INDEX handactions_action_street_idx ON HandsActions (actionType, street)

index handactions_hand_idx;
CREATE INDEX handactions_hand_idx ON HandsActions (handId, actionNo)

index handactions_player_idx;
CREATE INDEX handactions_player_idx ON HandsActions (playerId, handId)

index handactions_sizing_idx;
CREATE INDEX handactions_sizing_idx ON HandsActions (sizingBp)

index handactions_street_position_idx;
CREATE INDEX handactions_street_position_idx ON HandsActions (street, position)

index handbookmarks_site_idx;
CREATE INDEX handbookmarks_site_idx ON HandBookmarks (siteId, siteHandNo)

index handbookmarks_status_idx;
CREATE INDEX handbookmarks_status_idx ON HandBookmarks (reviewStatus)

index handbookmarktags_tag_idx;
CREATE INDEX handbookmarktags_tag_idx ON HandBookmarkTags (tagId)

index hands_gametype_time_idx;
CREATE INDEX hands_gametype_time_idx ON Hands (gametypeId, startTime)

index hands_start_time_idx;
CREATE INDEX hands_start_time_idx ON Hands (startTime)

index handsplayers_hand_player_idx;
CREATE INDEX handsplayers_hand_player_idx ON HandsPlayers (handId, playerId)

index handssituations_aggressor_idx;
CREATE INDEX handssituations_aggressor_idx ON HandsSituations (isPreflopAggressor)

index handssituations_hand_idx;
CREATE INDEX handssituations_hand_idx ON HandsSituations (handId, actionNo)

index handssituations_player_idx;
CREATE INDEX handssituations_player_idx ON HandsSituations (playerId)

index handssituations_pot_role_idx;
CREATE INDEX handssituations_pot_role_idx ON HandsSituations (potType, role)

index handssituations_street_response_idx;
CREATE INDEX handssituations_street_response_idx ON HandsSituations (streetName, response)

index handstates_hand_idx;
CREATE INDEX handstates_hand_idx ON HandStates (handId, actionNo)

index handstates_made_hand_idx;
CREATE INDEX handstates_made_hand_idx ON HandStates (madeHand, streetName)

index handstates_nutness_idx;
CREATE INDEX handstates_nutness_idx ON HandStates (nutness, streetName)

index handstates_player_idx;
CREATE INDEX handstates_player_idx ON HandStates (playerId)

index handtags_presetkey_idx;
CREATE UNIQUE INDEX handtags_presetkey_idx ON HandTags (presetKey)

index heroSeat_idx;
CREATE UNIQUE INDEX heroSeat_idx ON Hands (id, heroSeat)

index index_file;
CREATE UNIQUE INDEX index_file ON Files (file)

index index_playerName;
CREATE INDEX index_playerName ON Players (name)

index index_tableName;
CREATE INDEX index_tableName ON Hands (tableName)

index name;
CREATE UNIQUE INDEX name ON Players (name, siteId)

index playerSeat_idx;
CREATE UNIQUE INDEX playerSeat_idx ON HandsPlayers (handId, seatNo)

index player_heroes;
CREATE INDEX player_heroes ON Players (hero)

index playerautonotes_hand_idx;
CREATE INDEX playerautonotes_hand_idx ON PlayerAutoNotes (handId)

index playerautonotes_player_idx;
CREATE INDEX playerautonotes_player_idx ON PlayerAutoNotes (playerId)

index playerautonotes_rule_idx;
CREATE INDEX playerautonotes_rule_idx ON PlayerAutoNotes (ruleId, ruleVersion)

index position_idx;
CREATE INDEX position_idx ON HandsPlayers (position)

index pot_idx;
CREATE INDEX pot_idx ON Hands (finalPot)

index profit_idx;
CREATE INDEX profit_idx ON HandsPlayers (totalProfit)

index seats_idx;
CREATE INDEX seats_idx ON Hands (seats)

index siteHandNo;
CREATE UNIQUE INDEX siteHandNo ON Hands (siteHandNo, gametypeId)

index siteTourneyNo;
CREATE UNIQUE INDEX siteTourneyNo ON Tourneys (siteTourneyNo, tourneyTypeId)

index street_idx;
CREATE INDEX street_idx ON HandsStove (streetId, boardId)

index tourneyId;
CREATE UNIQUE INDEX tourneyId ON TourneysPlayers (tourneyId, playerId, entryId)

index winnings_idx;
CREATE INDEX winnings_idx ON HandsPlayers (winnings)

table ActionBubbleFactors;
CREATE TABLE ActionBubbleFactors (
                        id INTEGER PRIMARY KEY,
                        handId INT NOT NULL,
                        actionNo INT NOT NULL,
                        tourneyId INT NOT NULL,
                        opponent TEXT NOT NULL,
                        bubbleFactor INT NOT NULL,
                        UNIQUE (handId, actionNo))

table Actions;
CREATE TABLE Actions (
                        id INTEGER PRIMARY KEY,
                        name TEXT NOT NULL,
                        code TEXT NOT NULL)

table AnalyticsMeta;
CREATE TABLE AnalyticsMeta (name TEXT PRIMARY KEY, value TEXT NOT NULL)

table AofDecisionAnalyses;
CREATE TABLE AofDecisionAnalyses (
                        id INTEGER PRIMARY KEY,
                        decisionId INT NOT NULL,
                        backend TEXT NOT NULL,
                        backendVersion TEXT NOT NULL,
                        rangeModel TEXT NOT NULL,
                        rangeVersion INT NOT NULL,
                        analysisVersion INT NOT NULL,
                        equityPpm INT,
                        evChips BIGINT,
                        evBbPpm BIGINT,
                        breakEvenPpm INT,
                        samples BIGINT,
                        stderrPpm INT,
                        status TEXT NOT NULL,
                        errorText TEXT,
                        createdTs timestamp DEFAULT CURRENT_TIMESTAMP,
                        updatedTs timestamp DEFAULT CURRENT_TIMESTAMP,
                        UNIQUE (
                            decisionId, backend, backendVersion, rangeModel, rangeVersion, analysisVersion),
                        FOREIGN KEY(decisionId) REFERENCES AofDecisions(id) ON DELETE CASCADE
                        )

table AofDecisions;
CREATE TABLE AofDecisions (
                        id INTEGER PRIMARY KEY,
                        handId INT NOT NULL,
                        playerId INT NOT NULL,
                        category TEXT NOT NULL,
                        decision TEXT NOT NULL,
                        role TEXT NOT NULL,
                        activeOpponents INT NOT NULL,
                        potBefore BIGINT NOT NULL,
                        amountToCommit BIGINT NOT NULL,
                        blindCommitted BIGINT NOT NULL,
                        cardsObservable BOOLEAN NOT NULL,
                        holeCards TEXT,
                        flopCards TEXT,
                        madeHand TEXT,
                        flushDraw TEXT,
                        straightOuts INT,
                        classifierVersion INT NOT NULL,
                        createdTs timestamp DEFAULT CURRENT_TIMESTAMP,
                        updatedTs timestamp DEFAULT CURRENT_TIMESTAMP,
                        UNIQUE (handId, playerId, classifierVersion),
                        FOREIGN KEY(handId) REFERENCES Hands(id) ON DELETE CASCADE,
                        FOREIGN KEY(playerId) REFERENCES Players(id) ON DELETE CASCADE
                        )

table Autorates;
CREATE TABLE Autorates (
                            id INTEGER PRIMARY KEY,
                            playerId INT,
                            gametypeId INT,
                            description TEXT,
                            shortDesc TEXT,
                            ratingTime timestamp,
                            handCount int)

table Backings;
CREATE TABLE Backings (
                        id INTEGER PRIMARY KEY,
                        tourneysPlayersId INT NOT NULL,
                        playerId INT NOT NULL,
                        buyInPercentage REAL UNSIGNED NOT NULL,
                        payOffPercentage REAL UNSIGNED NOT NULL)

table BoardFeatures;
CREATE TABLE BoardFeatures (
                            id INTEGER PRIMARY KEY,
                            handId INT NOT NULL,
                            boardId SMALLINT NOT NULL DEFAULT 1,
                            street SMALLINT NOT NULL,
                            streetName VARCHAR(12) NOT NULL DEFAULT '',
                            cardCount SMALLINT NOT NULL DEFAULT 0,
                            textureMask INT NOT NULL DEFAULT 0,
                            runoutMask INT NOT NULL DEFAULT 0,
                            topRank SMALLINT NOT NULL DEFAULT 0,
                            suitStructure VARCHAR(12) NOT NULL DEFAULT '',
                            pairing VARCHAR(12) NOT NULL DEFAULT '',
                            rankBucket VARCHAR(12) NOT NULL DEFAULT '',
                            connectivity VARCHAR(16) NOT NULL DEFAULT '')

table Boards;
CREATE TABLE Boards (
                            id INTEGER PRIMARY KEY,
                            handId INT NOT NULL,
                            boardId INT,
                            boardcard1 INT,  /* 0=none, 1-13=2-Ah 14-26=2-Ad 27-39=2-Ac 40-52=2-As */
                            boardcard2 INT,
                            boardcard3 INT,
                            boardcard4 INT,
                            boardcard5 INT)

table CardsCache;
CREATE TABLE CardsCache (
                                id INTEGER PRIMARY KEY,
                                weekId INT,
                                monthId INT,
                                gametypeId INT,
                                tourneyTypeId INT,
                                playerId INT,
                                startCards INT,
                                n INT,
                                street0VPIChance INT,
                                street0VPI INT,
                                street0AggrChance INT,
                                street0Aggr INT,
                                street0CalledRaiseChance INT,
                                street0CalledRaiseDone INT,
                                street0FaceRaise INT,
                                street0_2BChance INT,
                                street0_2BDone INT,
                                street0_3BChance INT,
                                street0_3BDone INT,
                                street0_4BChance INT,
                                street0_4BDone INT,
                                street0_C4BChance INT,
                                street0_C4BDone INT,
                                street0_FoldTo2BChance INT,
                                street0_FoldTo2BDone INT,
                                street0_FoldTo3BChance INT,
                                street0_FoldTo3BDone INT,
                                street0_FoldTo4BChance INT,
                                street0_FoldTo4BDone INT,
                                street0_SqueezeChance INT,
                                street0_SqueezeDone INT,
                                raiseToStealChance INT,
                                raiseToStealDone INT,
                                stealChance INT,
                                stealDone INT,
                                success_Steal INT,
                                street1Seen INT,
                                street2Seen INT,
                                street3Seen INT,
                                street4Seen INT,
                                sawShowdown INT,
                                street1Aggr INT,
                                street2Aggr INT,
                                street3Aggr INT,
                                street4Aggr INT,
                                otherRaisedStreet0 INT,
                                otherRaisedStreet1 INT,
                                otherRaisedStreet2 INT,
                                otherRaisedStreet3 INT,
                                otherRaisedStreet4 INT,
                                foldToOtherRaisedStreet0 INT,
                                foldToOtherRaisedStreet1 INT,
                                foldToOtherRaisedStreet2 INT,
                                foldToOtherRaisedStreet3 INT,
                                foldToOtherRaisedStreet4 INT,
                                wonWhenSeenStreet1 INT,
                                wonWhenSeenStreet2 INT,
                                wonWhenSeenStreet3 INT,
                                wonWhenSeenStreet4 INT,
                                wonAtSD INT,
                                raiseFirstInChance INT,
                                raisedFirstIn INT,
                                foldBbToStealChance INT,
                                foldedBbToSteal INT,
                                foldSbToStealChance INT,
                                foldedSbToSteal INT,
                                street1CBChance INT,
                                street1CBDone INT,
                                street2CBChance INT,
                                street2CBDone INT,
                                street3CBChance INT,
                                street3CBDone INT,
                                street4CBChance INT,
                                street4CBDone INT,
                                foldToStreet1CBChance INT,
                                foldToStreet1CBDone INT,
                                foldToStreet2CBChance INT,
                                foldToStreet2CBDone INT,
                                foldToStreet3CBChance INT,
                                foldToStreet3CBDone INT,
                                foldToStreet4CBChance INT,
                                foldToStreet4CBDone INT,
                                common INT,
                                committed INT,
                                winnings INT,
                                rake INT,
                                rakeDealt decimal,
                                rakeContributed decimal,
                                rakeWeighted decimal,
                                totalProfit INT,
                                allInEV decimal,
                                showdownWinnings INT,
                                nonShowdownWinnings INT,
                                street1CheckCallRaiseChance INT,
                                street1CheckCallDone INT,
                                street1CheckRaiseDone INT,
                                street2CheckCallRaiseChance INT,
                                street2CheckCallDone INT,
                                street2CheckRaiseDone INT,
                                street3CheckCallRaiseChance INT,
                                street3CheckCallDone INT,
                                street3CheckRaiseDone INT,
                                street4CheckCallRaiseChance INT,
                                street4CheckCallDone INT,
                                street4CheckRaiseDone INT,
                                street0Calls INT,
                                street1Calls INT,
                                street2Calls INT,
                                street3Calls INT,
                                street4Calls INT,
                                street0Bets INT,
                                street1Bets INT,
                                street2Bets INT,
                                street3Bets INT,
                                street4Bets INT,
                                street0Raises INT,
                                street1Raises INT,
                                street2Raises INT,
                                street3Raises INT,
                                street4Raises INT,
                                street1Discards INT,
                                street2Discards INT,
                                street3Discards INT)

table Files;
CREATE TABLE Files (
                        id INTEGER PRIMARY KEY,
                        file TEXT NOT NULL,
                        site VARCHAR(32),
                        type VARCHAR(7),
                        startTime timestamp NOT NULL,
                        lastUpdate timestamp NOT NULL,
                        endTime timestamp,
                        hands INT,
                        storedHands INT,
                        dups INT,
                        partial INT,
                        skipped INT,
                        errs INT,
                        ttime100 INT,
                        finished BOOLEAN
                        )

table Gametypes;
CREATE TABLE Gametypes (
                        id INTEGER PRIMARY KEY NOT NULL,
                        siteId INTEGER NOT NULL,
                        currency TEXT NOT NULL,
                        type TEXT NOT NULL,
                        base TEXT NOT NULL,
                        category TEXT NOT NULL,
                        limitType TEXT NOT NULL,
                        hiLo TEXT NOT NULL,
                        mix TEXT NOT NULL,
                        smallBlind INTEGER,
                        bigBlind INTEGER,
                        smallBet INTEGER NOT NULL,
                        bigBet INTEGER NOT NULL,
                        maxSeats INT NOT NULL,
                        ante INT NOT NULL,
                        buyinType TEXT NOT NULL,
                        fast INT,
                        newToGame INT,
                        homeGame INT,
                        split INT,
                        FOREIGN KEY(siteId) REFERENCES Sites(id) ON DELETE CASCADE)

table HandBookmarkTags;
CREATE TABLE HandBookmarkTags (
                        bookmarkId INT NOT NULL,
                        tagId INT NOT NULL,
                        PRIMARY KEY (bookmarkId, tagId))

table HandBookmarks;
CREATE TABLE HandBookmarks (
                        id INTEGER PRIMARY KEY,
                        handId INT NOT NULL UNIQUE,
                        siteId INT NOT NULL,
                        siteHandNo INT NOT NULL,
                        note TEXT NOT NULL DEFAULT '',
                        reviewStatus VARCHAR(12) NOT NULL DEFAULT 'unreviewed',
                        source VARCHAR(16) NOT NULL DEFAULT 'manual',
                        createdTs timestamp DEFAULT CURRENT_TIMESTAMP,
                        updatedTs timestamp DEFAULT CURRENT_TIMESTAMP)

table HandStates;
CREATE TABLE HandStates (
                        id INTEGER PRIMARY KEY,
                        handId INT NOT NULL,
                        playerId INT NOT NULL,
                        actionNo SMALLINT NOT NULL,
                        street SMALLINT NOT NULL,
                        streetName VARCHAR(12) NOT NULL DEFAULT '',
                        madeHand VARCHAR(20) NOT NULL DEFAULT '',
                        madeHandRank SMALLINT NOT NULL DEFAULT 0,
                        madeHandLabel VARCHAR(64) NOT NULL DEFAULT '',
                        pairDetail VARCHAR(24),
                        drawsMask INT NOT NULL DEFAULT 0,
                        nutness VARCHAR(12) NOT NULL DEFAULT '',
                        nutnessBeats INT NOT NULL DEFAULT 0,
                        nutnessHoldings INT NOT NULL DEFAULT 0,
                        blockersMask INT NOT NULL DEFAULT 0,
                        stateVersion SMALLINT NOT NULL DEFAULT 0)

table HandTags;
CREATE TABLE HandTags (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        name VARCHAR(64) NOT NULL,
                        nameKey VARCHAR(64) NOT NULL UNIQUE,
                        color VARCHAR(7),
                        description TEXT,
                        origin VARCHAR(8) NOT NULL DEFAULT 'user',
                        presetKey VARCHAR(48),
                        iconKey VARCHAR(32),
                        sortOrder INT NOT NULL DEFAULT 0,
                        pinned BOOLEAN NOT NULL DEFAULT FALSE,
                        hidden BOOLEAN NOT NULL DEFAULT FALSE,
                        createdTs timestamp DEFAULT CURRENT_TIMESTAMP)

table Hands;
CREATE TABLE Hands (
                                    id INTEGER PRIMARY KEY,
                                    tableName TEXT(50) NOT NULL,
                                    siteHandNo INT NOT NULL,
                                    tourneyId INT,
                                    gametypeId INT NOT NULL,
                                    sessionId INT,
                                    fileId INT NOT NULL,
                                    startTime timestamp NOT NULL,
                                    importTime timestamp NOT NULL,
                                    seats INT NOT NULL,
                                    heroSeat INT NOT NULL,
                                    maxPosition INT NOT NULL,
                                    boardcard1 INT,  /* 0=none, 1-13=2-Ah 14-26=2-Ad 27-39=2-Ac 40-52=2-As */
                                    boardcard2 INT,
                                    boardcard3 INT,
                                    boardcard4 INT,
                                    boardcard5 INT,
                                    sharedcard7 INT DEFAULT 0,
                                    texture INT,
                                    runItTwice BOOLEAN,
                                    playersVpi INT NOT NULL,         /* num of players vpi */
                                    playersAtStreet1 INT NOT NULL,   /* num of players seeing flop/street4 */
                                    playersAtStreet2 INT NOT NULL,
                                    playersAtStreet3 INT NOT NULL,
                                    playersAtStreet4 INT NOT NULL,
                                    playersAtShowdown INT NOT NULL,
                                    street0Raises INT NOT NULL, /* num small bets paid to see flop/street4, including blind */
                                    street1Raises INT NOT NULL, /* num small bets paid to see turn/street5 */
                                    street2Raises INT NOT NULL, /* num big bets paid to see river/street6 */
                                    street3Raises INT NOT NULL, /* num big bets paid to see sd/street7 */
                                    street4Raises INT NOT NULL, /* num big bets paid to see showdown */
                                    street0Pot INT,                 /* pot size at preflop/street3 */
                                    street1Pot INT,                 /* pot size at flop/street4 */
                                    street2Pot INT,                 /* pot size at turn/street5 */
                                    street3Pot INT,                 /* pot size at river/street6 */
                                    street4Pot INT,                 /* pot size at sd/street7 */
                                    finalPot INT,                   /* final pot size */
                                    bombPot INT,                    /* bomb pot amount (0 = no bomb pot) */
                                    splashPot INT,                  /* splash pot amount (0 = no splash pot) */
                                    layeredAntes BOOLEAN,           /* trimmed uneven antes booked as contributions (#886) */
                                    comment TEXT,
                                    commentTs timestamp)

table HandsActions;
CREATE TABLE HandsActions (
                        id INTEGER PRIMARY KEY,
                        handId INT NOT NULL,
                        playerId INT NOT NULL,
                        street SMALLINT,
                        actionNo SMALLINT,
                        streetActionNo SMALLINT,
                        actionId SMALLINT,
                        amount INT,
                        raiseTo INT,
                        amountCalled INT,
                        numDiscarded SMALLINT,
                        cardsDiscarded TEXT,
                        allIn BOOLEAN,
                        actionType VARCHAR(24),
                        toCall BIGINT DEFAULT 0,
                        potBefore BIGINT DEFAULT 0,
                        potAfter BIGINT DEFAULT 0,
                        sizingBp INT DEFAULT 0,
                        position SMALLINT,
                        relativePosition SMALLINT DEFAULT 0,
                        inPosition BOOLEAN DEFAULT false,
                        effectiveStack BIGINT DEFAULT 0,
                        effectiveStackBB INT DEFAULT 0,
                        sprBefore INT DEFAULT 0,
                        isAggressor BOOLEAN DEFAULT false,
                        facingActionType VARCHAR(24),
                        facingAmount BIGINT DEFAULT 0,
                        facingSizingBp INT DEFAULT 0,
                        raiserCount SMALLINT DEFAULT 0,
                        callerCount SMALLINT DEFAULT 0,
                        playersInHand SMALLINT DEFAULT 0
                        )

table HandsCashout;
CREATE TABLE HandsCashout (
                        id INTEGER PRIMARY KEY,
                        handId INT NOT NULL,
                        playerId INT NOT NULL,
                        amount decimal,
                        fee decimal
                        )

table HandsPlayers;
CREATE TABLE HandsPlayers (
                                id INTEGER PRIMARY KEY,
                                handId INT NOT NULL,
                                playerId INT NOT NULL,
                                startCash INT NOT NULL,
                                effStack INT NOT NULL,
                                startBounty INT,
                                endBounty INT,
                                position TEXT,
                                seatNo INT NOT NULL,
                                sitout BOOLEAN NOT NULL,

                                card1 INT NOT NULL,  /* 0=none, 1-13=2-Ah 14-26=2-Ad 27-39=2-Ac 40-52=2-As */
                                card2 INT NOT NULL,
                                card3 INT,
                                card4 INT,
                                card5 INT,
                                card6 INT,
                                card7 INT,
                                card8 INT,  /* cards 8-20 for draw hands */
                                card9 INT,
                                card10 INT,
                                card11 INT,
                                card12 INT,
                                card13 INT,
                                card14 INT,
                                card15 INT,
                                card16 INT,
                                card17 INT,
                                card18 INT,
                                card19 INT,
                                card20 INT,
                                startCards INT,

                                common INT NOT NULL,
                                committed INT NOT NULL,
                                winnings INT NOT NULL,
                                rake INT NOT NULL,
                                rakeDealt decimal NOT NULL,
                                rakeContributed decimal NOT NULL,
                                rakeWeighted decimal NOT NULL,
                                totalProfit INT,
                                allInEV decimal,
                                allInEVCalculated BOOLEAN DEFAULT 0,
                                comment TEXT,
                                commentTs timestamp,
                                tourneysPlayersId INT,

                                wonWhenSeenStreet1 INT,
                                wonWhenSeenStreet2 INT,
                                wonWhenSeenStreet3 INT,
                                wonWhenSeenStreet4 INT,
                                wonAtSD INT,

                                street0VPIChance INT,
                                street0VPI INT,
                                street0AggrChance INT,
                                street0Aggr INT,
                                street0CalledRaiseChance INT,
                                street0CalledRaiseDone INT,
                                street0FaceRaise INT,
                                street0_2BChance INT,
                                street0_2BDone INT,
                                street0_3BChance INT,
                                street0_3BDone INT,
                                street0_4BChance INT,
                                street0_4BDone INT,
                                street0_C4BChance INT,
                                street0_C4BDone INT,
                                street0_FoldTo2BChance INT,
                                street0_FoldTo2BDone INT,
                                street0_FoldTo3BChance INT,
                                street0_FoldTo3BDone INT,
                                street0_FoldTo4BChance INT,
                                street0_FoldTo4BDone INT,
                                street0_SqueezeChance INT,
                                street0_SqueezeDone INT,

                                raiseToStealChance INT,
                                raiseToStealDone INT,
                                stealChance INT,
                                stealDone INT,
                                success_Steal INT,

                                street1Seen INT,
                                street2Seen INT,
                                street3Seen INT,
                                street4Seen INT,
                                sawShowdown INT,
                                showed      INT,

                                street0AllIn INT,
                                street1AllIn INT,
                                street2AllIn INT,
                                street3AllIn INT,
                                street4AllIn INT,
                                wentAllIn INT,
                                splashWinnings INT,

                                street0InPosition INT,
                                street1InPosition INT,
                                street2InPosition INT,
                                street3InPosition INT,
                                street4InPosition INT,
                                street0FirstToAct INT,
                                street1FirstToAct INT,
                                street2FirstToAct INT,
                                street3FirstToAct INT,
                                street4FirstToAct INT,

                                street1Aggr INT,
                                street2Aggr INT,
                                street3Aggr INT,
                                street4Aggr INT,

                                otherRaisedStreet0 INT,
                                otherRaisedStreet1 INT,
                                otherRaisedStreet2 INT,
                                otherRaisedStreet3 INT,
                                otherRaisedStreet4 INT,
                                foldToOtherRaisedStreet0 INT,
                                foldToOtherRaisedStreet1 INT,
                                foldToOtherRaisedStreet2 INT,
                                foldToOtherRaisedStreet3 INT,
                                foldToOtherRaisedStreet4 INT,

                                raiseFirstInChance INT,
                                raisedFirstIn INT,
                                foldBbToStealChance INT,
                                foldedBbToSteal INT,
                                foldSbToStealChance INT,
                                foldedSbToSteal INT,

                                street1CBChance INT,
                                street1CBDone INT,
                                street2CBChance INT,
                                street2CBDone INT,
                                street3CBChance INT,
                                street3CBDone INT,
                                street4CBChance INT,
                                street4CBDone INT,
                                street2DelayedCBChance INT,
                                street2DelayedCBDone INT,
                                street2ProbeChance INT,
                                street2ProbeDone INT,

                                foldToStreet1CBChance INT,
                                foldToStreet1CBDone INT,
                                foldToStreet2CBChance INT,
                                foldToStreet2CBDone INT,
                                foldToStreet3CBChance INT,
                                foldToStreet3CBDone INT,
                                foldToStreet4CBChance INT,
                                foldToStreet4CBDone INT,

                                street1CheckCallRaiseChance INT,
                                street1CheckCallDone INT,
                                street1CheckRaiseDone INT,
                                street2CheckCallRaiseChance INT,
                                street2CheckCallDone INT,
                                street2CheckRaiseDone INT,
                                street3CheckCallRaiseChance INT,
                                street3CheckCallDone INT,
                                street3CheckRaiseDone INT,
                                street4CheckCallRaiseChance INT,
                                street4CheckCallDone INT,
                                street4CheckRaiseDone INT,

                                street0Calls INT,
                                street1Calls INT,
                                street2Calls INT,
                                street3Calls INT,
                                street4Calls INT,
                                street0Bets INT,
                                street1Bets INT,
                                street2Bets INT,
                                street3Bets INT,
                                street4Bets INT,
                                street0Raises INT,
                                street1Raises INT,
                                street2Raises INT,
                                street3Raises INT,
        street4Raises INT,
                                 street1Discards INT,
                                 street2Discards INT,
                                 street3Discards INT,

                                 handString TEXT,
                                 street0Limp INT,
                                 street0OpenLimp INT,
                                 actionString VARCHAR(15),
                                 cashOutFee INT DEFAULT 0,
                                isCashOut BOOLEAN DEFAULT 0,
                                street1_3BChance INT,
                                street1_3BDone INT,
                                street2_3BChance INT,
                                street2_3BDone INT,
                                street3_3BChance INT,
                                street3_3BDone INT,
                                  street1_4BChance INT,
                                  street1_4BDone INT,
                                  street1_FoldTo4BChance INT,
                                  street1_FoldTo4BDone INT,
                                  street2_4BChance INT,
                                  street2_4BDone INT,
                                  street2_FoldTo4BChance INT,
                                  street2_FoldTo4BDone INT,
                                  street3_4BChance INT,
                                  street3_4BDone INT,
                                  street3_FoldTo4BChance INT,
                                  street3_FoldTo4BDone INT,
                                  street1OpenChance INT,
                                  street1OpenDone INT,
                                  street2OpenChance INT,
                                  street2OpenDone INT,
                                  street3OpenChance INT,
                                  street3OpenDone INT,
                                  flg_f_fold INT,
                                  flg_t_fold INT,
                                  flg_r_fold INT,
                                  street1FirstRaise INT,
                                  street2FirstRaise INT,
                                  street3FirstRaise INT,
                                  street1FaceRaise INT,
                                  street2FaceRaise INT,
                                  street3FaceRaise INT,
                                  flg_f_donk_def_opp INT,
                                  flg_t_float_opp INT,
                                  flg_t_float INT,
                                  flg_t_float_def_opp INT,
                                  flg_r_float_opp INT,
                                  flg_r_float INT,
                                  flg_r_float_def_opp INT,
                                  flg_t_donk_def_opp INT,
                                  flg_r_donk_def_opp INT,
                                  street1_FoldTo3BChance INT,
                                  street1_FoldTo3BDone INT,
                                  street2_FoldTo3BChance INT,
                                  street2_FoldTo3BDone INT,
                                  street3_FoldTo3BChance INT,
                                  street3_FoldTo3BDone INT,
                                  street0_FoldToSqueezeChance INT,
                                  street0_FoldToSqueezeDone INT,
                                  street0_FaceLimpers INT,
                                  cnt_gp_open_opp INT,
                                  cnt_gp_2x INT,
                                  cnt_gp_os INT,
                                  cnt_gp_limp INT,
                                  flg_blind_ds INT,
                                  flg_blind_db INT,
                                  flg_blind_k INT,
                                  flg_faced_allin INT,
                                  flg_fold_to_allin INT,
                                  cnt_f_bet_facing INT,
                                  val_f_bet_facing_bp INT,
                                  cnt_t_bet_facing INT,
                                  val_t_bet_facing_bp INT,
                                  cnt_r_bet_facing INT,
                                  val_r_bet_facing_bp INT,
                                  cnt_p_2bet_facing INT,
                                  val_p_2bet_facing_bp INT,
                                  cnt_p_3bet_facing INT,
                                  val_p_3bet_facing_bp INT,
                                  cnt_p_4bet_facing INT,
                                  val_p_4bet_facing_bp INT,
                                  cnt_f_bet_made INT,
                                  val_f_bet_made_bp INT,
                                  cnt_t_bet_made INT,
                                  val_t_bet_made_bp INT,
                                  cnt_r_bet_made INT,
                                  val_r_bet_made_bp INT,
                                  cnt_f_spr INT,
                                  val_f_spr INT,
                                  cnt_t_spr INT,
                                  val_t_spr INT,
                                  cnt_r_spr INT,
                                  val_r_spr INT,
                                  cnt_p_raise_made INT,
                                  val_p_raise_made_bp INT,
                                  cnt_f_raise_made INT,
                                  val_f_raise_made_bp INT,
                                  cnt_t_raise_made INT,
                                  val_t_raise_made_bp INT,
                                  cnt_r_raise_made INT,
                                  val_r_raise_made_bp INT,
                                  cnt_f_2bet_facing INT,
                                  val_f_2bet_facing_bp INT,
                                  cnt_f_3bet_facing INT,
                                  val_f_3bet_facing_bp INT,
                                  cnt_f_4bet_facing INT,
                                  val_f_4bet_facing_bp INT,
                                  cnt_t_2bet_facing INT,
                                  val_t_2bet_facing_bp INT,
                                  cnt_t_3bet_facing INT,
                                  val_t_3bet_facing_bp INT,
                                  cnt_t_4bet_facing INT,
                                  val_t_4bet_facing_bp INT,
                                  cnt_r_2bet_facing INT,
                                  val_r_2bet_facing_bp INT,
                                  cnt_r_3bet_facing INT,
                                  val_r_3bet_facing_bp INT,
                                  cnt_r_4bet_facing INT,
                                  val_r_4bet_facing_bp INT,
                                  amt_blind INT,
                                  amt_bet_p INT,
                                  amt_bet_f INT,
                                  amt_bet_t INT,
                                  amt_bet_r INT,
                                  amt_bet_ttl INT,
                                  cnt_p_raise_facing INT,
                                  val_p_raise_facing_bp INT,
                                  cnt_f_raise_facing INT,
                                  val_f_raise_facing_bp INT,
                                  cnt_t_raise_facing INT,
                                  val_t_raise_facing_bp INT,
                                  cnt_r_raise_facing INT,
                                  val_r_raise_facing_bp INT,
                                  cnt_p_raise_made_2 INT,
                                  val_p_raise_made_2_bp INT,
                                  cnt_f_raise_made_2 INT,
                                  val_f_raise_made_2_bp INT,
                                  cnt_t_raise_made_2 INT,
                                  val_t_raise_made_2_bp INT,
                                  cnt_r_raise_made_2 INT,
                                  val_r_raise_made_2_bp INT,
                                  cnt_p_5bet_facing INT,
                                  val_p_5bet_facing_bp INT,
                                  enum_p_3bet_action CHAR(1) DEFAULT 'N',
                                  enum_p_4bet_action CHAR(1) DEFAULT 'N',
                                  enum_p_squeeze_action CHAR(1) DEFAULT 'N',
                                  enum_f_3bet_action CHAR(1) DEFAULT 'N',
                                  enum_f_4bet_action CHAR(1) DEFAULT 'N',
                                  enum_f_cbet_action CHAR(1) DEFAULT 'N',
                                  enum_f_donk_action CHAR(1) DEFAULT 'N',
                                  enum_t_3bet_action CHAR(1) DEFAULT 'N',
                                  enum_t_4bet_action CHAR(1) DEFAULT 'N',
                                  enum_t_cbet_action CHAR(1) DEFAULT 'N',
                                  enum_t_float_action CHAR(1) DEFAULT 'N',
                                  enum_t_donk_action CHAR(1) DEFAULT 'N',
                                  enum_r_3bet_action CHAR(1) DEFAULT 'N',
                                  enum_r_4bet_action CHAR(1) DEFAULT 'N',
                                  enum_r_cbet_action CHAR(1) DEFAULT 'N',
                                  enum_r_float_action CHAR(1) DEFAULT 'N',
                                  enum_r_donk_action CHAR(1) DEFAULT 'N',
                                  enum_face_allin CHAR(1) DEFAULT 'N',
                                  enum_face_allin_action CHAR(1) DEFAULT 'N',
                                  enum_folded CHAR(1) DEFAULT 'N')

table HandsPots;
CREATE TABLE HandsPots (
                        id INTEGER PRIMARY KEY,
                        handId INT NOT NULL,
                        potId INT,
                        boardId INT,
                        hiLo TEXT NOT NULL,
                        playerId INT NOT NULL,
                        pot INT,
                        collected INT,
                        rake INT
                        )

table HandsShowdown;
CREATE TABLE HandsShowdown (
                        id INTEGER PRIMARY KEY,
                        handId INT NOT NULL,
                        playerId INT NOT NULL,
                        combo TEXT,
                        cards TEXT
                        )

table HandsSituations;
CREATE TABLE HandsSituations (
                        id INTEGER PRIMARY KEY,
                        handId INT NOT NULL,
                        playerId INT NOT NULL,
                        actionNo SMALLINT NOT NULL,
                        street SMALLINT NOT NULL,
                        streetName VARCHAR(12) NOT NULL DEFAULT '',
                        position SMALLINT,
                        relativePosition SMALLINT NOT NULL DEFAULT 0,
                        inPosition BOOLEAN NOT NULL DEFAULT 0,
                        effectiveStack BIGINT NOT NULL DEFAULT 0,
                        effectiveStackBB INT NOT NULL DEFAULT 0,
                        stackBucket VARCHAR(12) NOT NULL DEFAULT '',
                        sprBefore INT NOT NULL DEFAULT 0,
                        isHero BOOLEAN NOT NULL DEFAULT 0,
                        potType VARCHAR(16) NOT NULL DEFAULT '',
                        multiway BOOLEAN NOT NULL DEFAULT 0,
                        playersInHand SMALLINT NOT NULL DEFAULT 0,
                        preflopAggressor VARCHAR(32),
                        isPreflopAggressor BOOLEAN NOT NULL DEFAULT 0,
                        streetAggressor VARCHAR(32),
                        isAggressor BOOLEAN NOT NULL DEFAULT 0,
                        previousAggressor VARCHAR(32),
                        isPreviousAggressor BOOLEAN NOT NULL DEFAULT 0,
                        previousAggressorLed BOOLEAN NOT NULL DEFAULT 0,
                        previousAggressorChecked BOOLEAN NOT NULL DEFAULT 0,
                        previousAggressorPosition SMALLINT,
                        inPositionVsPreviousAggressor BOOLEAN,
                        aggressorCheckedThisStreet BOOLEAN NOT NULL DEFAULT 0,
                        previousRaiser VARCHAR(32),
                        isPreviousRaiser BOOLEAN NOT NULL DEFAULT 0,
                        toCall BIGINT NOT NULL DEFAULT 0,
                        potBefore BIGINT NOT NULL DEFAULT 0,
                        potAfter BIGINT NOT NULL DEFAULT 0,
                        potOddsBp INT NOT NULL DEFAULT 0,
                        facingAction VARCHAR(24),
                        facingPlayer VARCHAR(32),
                        facingPosition SMALLINT,
                        inPositionVsFacing BOOLEAN,
                        facingAmount BIGINT NOT NULL DEFAULT 0,
                        facingSizingBp INT NOT NULL DEFAULT 0,
                        facingAllIn BOOLEAN NOT NULL DEFAULT 0,
                        betLevelFaced SMALLINT NOT NULL DEFAULT 0,
                        raisesBefore SMALLINT NOT NULL DEFAULT 0,
                        callsBefore SMALLINT NOT NULL DEFAULT 0,
                        callersBetweenRaises SMALLINT NOT NULL DEFAULT 0,
                        callersSinceRaise SMALLINT NOT NULL DEFAULT 0,
                        streetActions TEXT,
                        previousStreetActions TEXT,
                        board VARCHAR(64) NOT NULL DEFAULT '',
                        response VARCHAR(24) NOT NULL DEFAULT '',
                        isAllIn BOOLEAN NOT NULL DEFAULT 0,
                        role VARCHAR(32) NOT NULL DEFAULT '',
                        labels TEXT,
                        primaryLabel VARCHAR(64) NOT NULL DEFAULT '',
                        groupName VARCHAR(32) NOT NULL DEFAULT '',
                        enumKey VARCHAR(64),
                        enumResponse VARCHAR(24),
                        enumAnswers TEXT,
                        situationVersion SMALLINT NOT NULL DEFAULT 0)

table HandsStove;
CREATE TABLE HandsStove (
                        id INTEGER PRIMARY KEY,
                        handId INT NOT NULL,
                        playerId INT NOT NULL,
                        streetId INT,
                        boardId INT,
                        hiLo TEXT NOT NULL,
                        rankId INT,
                        value INT,
                        cards TEXT,
                        ev decimal
                        )

table HudCache;
CREATE TABLE HudCache (
                                id INTEGER PRIMARY KEY,
                                gametypeId INT,
                                playerId INT,
                                seats INT,
                                position TEXT,
                                tourneyTypeId INT,
                                styleKey TEXT NOT NULL,  /* 1st char is style (A/T/H/S), other 6 are the key */
                                n INT,
                                street0VPIChance INT,
                                street0VPI INT,
                                street0AggrChance INT,
                                street0Aggr INT,
                                street0CalledRaiseChance INT,
                                street0CalledRaiseDone INT,
                                street0FaceRaise INT,
                                street0_2BChance INT,
                                street0_2BDone INT,
                                street0_3BChance INT,
                                street0_3BDone INT,
                                street0_4BChance INT,
                                street0_4BDone INT,
                                street0_C4BChance INT,
                                street0_C4BDone INT,
                                street0_FoldTo2BChance INT,
                                street0_FoldTo2BDone INT,
                                street0_FoldTo3BChance INT,
                                street0_FoldTo3BDone INT,
                                street0_FoldTo4BChance INT,
                                street0_FoldTo4BDone INT,
                                street0_SqueezeChance INT,
                                street0_SqueezeDone INT,
                                raiseToStealChance INT,
                                raiseToStealDone INT,
                                stealChance INT,
                                stealDone INT,
                                success_Steal INT,
                                street1Seen INT,
                                street2Seen INT,
                                street3Seen INT,
                                street4Seen INT,
                                sawShowdown INT,
                                street1Aggr INT,
                                street2Aggr INT,
                                street3Aggr INT,
                                street4Aggr INT,
                                otherRaisedStreet0 INT,
                                otherRaisedStreet1 INT,
                                otherRaisedStreet2 INT,
                                otherRaisedStreet3 INT,
                                otherRaisedStreet4 INT,
                                foldToOtherRaisedStreet0 INT,
                                foldToOtherRaisedStreet1 INT,
                                foldToOtherRaisedStreet2 INT,
                                foldToOtherRaisedStreet3 INT,
                                foldToOtherRaisedStreet4 INT,
                                wonWhenSeenStreet1 INT,
                                wonWhenSeenStreet2 INT,
                                wonWhenSeenStreet3 INT,
                                wonWhenSeenStreet4 INT,
                                wonAtSD INT,
                                raiseFirstInChance INT,
                                raisedFirstIn INT,
                                foldBbToStealChance INT,
                                foldedBbToSteal INT,
                                foldSbToStealChance INT,
                                foldedSbToSteal INT,
                                street1CBChance INT,
                                street1CBDone INT,
                                street2CBChance INT,
                                street2CBDone INT,
                                street3CBChance INT,
                                street3CBDone INT,
                                street4CBChance INT,
                                street4CBDone INT,
                                foldToStreet1CBChance INT,
                                foldToStreet1CBDone INT,
                                foldToStreet2CBChance INT,
                                foldToStreet2CBDone INT,
                                foldToStreet3CBChance INT,
                                foldToStreet3CBDone INT,
                                foldToStreet4CBChance INT,
                                foldToStreet4CBDone INT,
                                common INT,
                                committed INT,
                                winnings INT,
                                rake INT,
                                rakeDealt decimal,
                                rakeContributed decimal,
                                rakeWeighted decimal,
                                totalProfit INT,
                                allInEV decimal,
                                showdownWinnings INT,
                                nonShowdownWinnings INT,
                                street1CheckCallRaiseChance INT,
                                street1CheckCallDone INT,
                                street1CheckRaiseDone INT,
                                street2CheckCallRaiseChance INT,
                                street2CheckCallDone INT,
                                street2CheckRaiseDone INT,
                                street3CheckCallRaiseChance INT,
                                street3CheckCallDone INT,
                                street3CheckRaiseDone INT,
                                street4CheckCallRaiseChance INT,
                                street4CheckCallDone INT,
                                street4CheckRaiseDone INT,
                                street0Calls INT,
                                street1Calls INT,
                                street2Calls INT,
                                street3Calls INT,
                                street4Calls INT,
                                street0Bets INT,
                                street1Bets INT,
                                street2Bets INT,
                                street3Bets INT,
                                street4Bets INT,
                                street0Raises INT,
                                street1Raises INT,
                                street2Raises INT,
                                street3Raises INT,
                                street4Raises INT,
        street1Discards INT,
                                  street2Discards INT,
                                  street3Discards INT,
                                  street0Limp INT,
                                  street0OpenLimpChance INT,
                                  street0OpenLimp INT,
                                  street1_3BChance INT,
                                  street1_3BDone INT,
                                  street2_3BChance INT,
                                  street2_3BDone INT,
                                  street3_3BChance INT,
                                  street3_3BDone INT,
                                  street1_4BChance INT,
                                  street1_4BDone INT,
                                  street1_FoldTo4BChance INT,
                                  street1_FoldTo4BDone INT,
                                  street2_4BChance INT,
                                  street2_4BDone INT,
                                  street2_FoldTo4BChance INT,
                                  street2_FoldTo4BDone INT,
                                  street3_4BChance INT,
                                  street3_4BDone INT,
                                  street3_FoldTo4BChance INT,
                                  street3_FoldTo4BDone INT,
                                  street1OpenChance INT,
                                  street1OpenDone INT,
                                  street2OpenChance INT,
                                  street2OpenDone INT,
                                  street3OpenChance INT,
                                  street3OpenDone INT,
                                  flg_f_fold INT,
                                  flg_t_fold INT,
                                  flg_r_fold INT,
                                  street1FirstRaise INT,
                                  street2FirstRaise INT,
                                  street3FirstRaise INT,
                                  street1FaceRaise INT,
                                  street2FaceRaise INT,
                                  street3FaceRaise INT,
                                  flg_f_donk_def_opp INT,
                                  flg_t_float_opp INT,
                                  flg_t_float INT,
                                  flg_t_float_def_opp INT,
                                  flg_r_float_opp INT,
                                  flg_r_float INT,
                                  flg_r_float_def_opp INT,
                                  flg_t_donk_def_opp INT,
                                  flg_r_donk_def_opp INT,
                                  street1_FoldTo3BChance INT,
                                  street1_FoldTo3BDone INT,
                                  street2_FoldTo3BChance INT,
                                  street2_FoldTo3BDone INT,
                                  street3_FoldTo3BChance INT,
                                  street3_FoldTo3BDone INT,
                                  street0_FoldToSqueezeChance INT,
                                  street0_FoldToSqueezeDone INT,
                                  street0_FaceLimpers INT,
                                  cnt_gp_open_opp INT,
                                  cnt_gp_2x INT,
                                  cnt_gp_os INT,
                                  cnt_gp_limp INT,
                                  flg_blind_ds INT,
                                  flg_blind_db INT,
                                  flg_blind_k INT,
                                  flg_faced_allin INT,
                                  flg_fold_to_allin INT,
                                  cnt_f_bet_facing INT,
                                  val_f_bet_facing_bp INT,
                                  cnt_t_bet_facing INT,
                                  val_t_bet_facing_bp INT,
                                  cnt_r_bet_facing INT,
                                  val_r_bet_facing_bp INT,
                                  cnt_p_2bet_facing INT,
                                  val_p_2bet_facing_bp INT,
                                  cnt_p_3bet_facing INT,
                                  val_p_3bet_facing_bp INT,
                                  cnt_p_4bet_facing INT,
                                  val_p_4bet_facing_bp INT,
                                  cnt_f_bet_made INT,
                                  val_f_bet_made_bp INT,
                                  cnt_t_bet_made INT,
                                  val_t_bet_made_bp INT,
                                  cnt_r_bet_made INT,
                                  val_r_bet_made_bp INT,
                                  cnt_f_spr INT,
                                  val_f_spr INT,
                                  cnt_t_spr INT,
                                  val_t_spr INT,
                                  cnt_r_spr INT,
                                  val_r_spr INT,
                                  cnt_p_raise_made INT,
                                  val_p_raise_made_bp INT,
                                  cnt_f_raise_made INT,
                                  val_f_raise_made_bp INT,
                                  cnt_t_raise_made INT,
                                  val_t_raise_made_bp INT,
                                  cnt_r_raise_made INT,
                                  val_r_raise_made_bp INT,
                                  cnt_f_2bet_facing INT,
                                  val_f_2bet_facing_bp INT,
                                  cnt_f_3bet_facing INT,
                                  val_f_3bet_facing_bp INT,
                                  cnt_f_4bet_facing INT,
                                  val_f_4bet_facing_bp INT,
                                  cnt_t_2bet_facing INT,
                                  val_t_2bet_facing_bp INT,
                                  cnt_t_3bet_facing INT,
                                  val_t_3bet_facing_bp INT,
                                  cnt_t_4bet_facing INT,
                                  val_t_4bet_facing_bp INT,
                                  cnt_r_2bet_facing INT,
                                  val_r_2bet_facing_bp INT,
                                  cnt_r_3bet_facing INT,
                                  val_r_3bet_facing_bp INT,
                                  cnt_r_4bet_facing INT,
                                  val_r_4bet_facing_bp INT,
                                  amt_blind INT,
                                  amt_bet_p INT,
                                  amt_bet_f INT,
                                  amt_bet_t INT,
                                  amt_bet_r INT,
                                  amt_bet_ttl INT,
                                  cnt_p_raise_facing INT,
                                  val_p_raise_facing_bp INT,
                                  cnt_f_raise_facing INT,
                                  val_f_raise_facing_bp INT,
                                  cnt_t_raise_facing INT,
                                  val_t_raise_facing_bp INT,
                                  cnt_r_raise_facing INT,
                                  val_r_raise_facing_bp INT,
                                  cnt_p_raise_made_2 INT,
                                  val_p_raise_made_2_bp INT,
                                  cnt_f_raise_made_2 INT,
                                  val_f_raise_made_2_bp INT,
                                  cnt_t_raise_made_2 INT,
                                  val_t_raise_made_2_bp INT,
                                  cnt_r_raise_made_2 INT,
                                  val_r_raise_made_2_bp INT,
                                  cnt_p_5bet_facing INT,
                                  val_p_5bet_facing_bp INT,
                                  street2DelayedCBChance INT,
                                  street2DelayedCBDone INT,
                                  street2ProbeChance INT,
                                  street2ProbeDone INT,
                                  cnt_p_face_3bet INT,
                                  cnt_p_call_3bet INT,
                                  cnt_p_raise_3bet INT,
                                  cnt_p_face_4bet INT,
                                  cnt_p_call_4bet INT,
                                  cnt_p_raise_4bet INT,
                                  cnt_p_face_squeeze INT,
                                  cnt_p_call_squeeze INT,
                                  cnt_p_raise_squeeze INT,
                                  cnt_f_face_cbet INT,
                                  cnt_f_call_cbet INT,
                                  cnt_f_raise_cbet INT,
                                  cnt_f_face_donk INT,
                                  cnt_f_call_donk INT,
                                  cnt_f_raise_donk INT,
                                  cnt_f_face_3bet INT,
                                  cnt_f_call_3bet INT,
                                  cnt_f_raise_3bet INT,
                                  cnt_f_face_4bet INT,
                                  cnt_f_call_4bet INT,
                                  cnt_f_raise_4bet INT,
                                  cnt_t_face_cbet INT,
                                  cnt_t_call_cbet INT,
                                  cnt_t_raise_cbet INT,
                                  cnt_t_face_donk INT,
                                  cnt_t_call_donk INT,
                                  cnt_t_raise_donk INT,
                                  cnt_t_face_3bet INT,
                                  cnt_t_call_3bet INT,
                                  cnt_t_raise_3bet INT,
                                  cnt_t_face_4bet INT,
                                  cnt_t_call_4bet INT,
                                  cnt_t_raise_4bet INT,
                                  cnt_t_face_float INT,
                                  cnt_t_call_float INT,
                                  cnt_t_raise_float INT,
                                  cnt_r_face_cbet INT,
                                  cnt_r_call_cbet INT,
                                  cnt_r_raise_cbet INT,
                                  cnt_r_face_donk INT,
                                  cnt_r_call_donk INT,
                                  cnt_r_raise_donk INT,
                                  cnt_r_face_3bet INT,
                                  cnt_r_call_3bet INT,
                                  cnt_r_raise_3bet INT,
                                  cnt_r_face_4bet INT,
                                  cnt_r_call_4bet INT,
                                  cnt_r_raise_4bet INT,
                                  cnt_r_face_float INT,
                                  cnt_r_call_float INT,
                                  cnt_r_raise_float INT)

table Months;
CREATE TABLE Months (
                        id INTEGER PRIMARY KEY,
                        monthStart timestamp NOT NULL)

table PlayerAutoNotes;
CREATE TABLE PlayerAutoNotes (
                        id INTEGER PRIMARY KEY,
                        playerId INT NOT NULL,
                        handId INT NOT NULL,
                        ruleId TEXT NOT NULL,
                        ruleVersion INT NOT NULL DEFAULT 1,
                        noteText TEXT NOT NULL,
                        evidence TEXT NOT NULL,
                        createdTs timestamp DEFAULT CURRENT_TIMESTAMP,
                        updatedTs timestamp DEFAULT CURRENT_TIMESTAMP,
                        UNIQUE (playerId, handId, ruleId, ruleVersion)
                        )

table Players;
CREATE TABLE Players (
                        id INTEGER PRIMARY KEY,
                        name TEXT COLLATE BINARY,
                        siteId INTEGER,
                        hero BOOLEAN,
                        chars TEXT,
                        comment TEXT,
                        commentTs timestamp,
                        profil TEXT,
                        color_code TEXT DEFAULT '#FFFFFF',
                        symbol TEXT DEFAULT '★',
                        FOREIGN KEY(siteId) REFERENCES Sites(id) ON DELETE CASCADE)

table PositionsCache;
CREATE TABLE PositionsCache (
                                id INTEGER PRIMARY KEY,
                                weekId INT,
                                monthId INT,
                                gametypeId INT,
                                tourneyTypeId INT,
                                playerId INT,
                                seats INT,
                                maxPosition INT NOT NULL,
                                position TEXT,
                                n INT,
                                street0VPIChance INT,
                                street0VPI INT,
                                street0AggrChance INT,
                                street0Aggr INT,
                                street0CalledRaiseChance INT,
                                street0CalledRaiseDone INT,
                                street0FaceRaise INT,
                                street0_2BChance INT,
                                street0_2BDone INT,
                                street0_3BChance INT,
                                street0_3BDone INT,
                                street0_4BChance INT,
                                street0_4BDone INT,
                                street0_C4BChance INT,
                                street0_C4BDone INT,
                                street0_FoldTo2BChance INT,
                                street0_FoldTo2BDone INT,
                                street0_FoldTo3BChance INT,
                                street0_FoldTo3BDone INT,
                                street0_FoldTo4BChance INT,
                                street0_FoldTo4BDone INT,
                                street0_SqueezeChance INT,
                                street0_SqueezeDone INT,
                                raiseToStealChance INT,
                                raiseToStealDone INT,
                                stealChance INT,
                                stealDone INT,
                                success_Steal INT,
                                street1Seen INT,
                                street2Seen INT,
                                street3Seen INT,
                                street4Seen INT,
                                sawShowdown INT,
                                street1Aggr INT,
                                street2Aggr INT,
                                street3Aggr INT,
                                street4Aggr INT,
                                otherRaisedStreet0 INT,
                                otherRaisedStreet1 INT,
                                otherRaisedStreet2 INT,
                                otherRaisedStreet3 INT,
                                otherRaisedStreet4 INT,
                                foldToOtherRaisedStreet0 INT,
                                foldToOtherRaisedStreet1 INT,
                                foldToOtherRaisedStreet2 INT,
                                foldToOtherRaisedStreet3 INT,
                                foldToOtherRaisedStreet4 INT,
                                wonWhenSeenStreet1 INT,
                                wonWhenSeenStreet2 INT,
                                wonWhenSeenStreet3 INT,
                                wonWhenSeenStreet4 INT,
                                wonAtSD INT,
                                raiseFirstInChance INT,
                                raisedFirstIn INT,
                                foldBbToStealChance INT,
                                foldedBbToSteal INT,
                                foldSbToStealChance INT,
                                foldedSbToSteal INT,
                                street1CBChance INT,
                                street1CBDone INT,
                                street2CBChance INT,
                                street2CBDone INT,
                                street3CBChance INT,
                                street3CBDone INT,
                                street4CBChance INT,
                                street4CBDone INT,
                                foldToStreet1CBChance INT,
                                foldToStreet1CBDone INT,
                                foldToStreet2CBChance INT,
                                foldToStreet2CBDone INT,
                                foldToStreet3CBChance INT,
                                foldToStreet3CBDone INT,
                                foldToStreet4CBChance INT,
                                foldToStreet4CBDone INT,
                                common INT,
                                committed INT,
                                winnings INT,
                                rake INT,
                                rakeDealt decimal,
                                rakeContributed decimal,
                                rakeWeighted decimal,
                                totalProfit INT,
                                allInEV decimal,
                                showdownWinnings INT,
                                nonShowdownWinnings INT,
                                street1CheckCallRaiseChance INT,
                                street1CheckCallDone INT,
                                street1CheckRaiseDone INT,
                                street2CheckCallRaiseChance INT,
                                street2CheckCallDone INT,
                                street2CheckRaiseDone INT,
                                street3CheckCallRaiseChance INT,
                                street3CheckCallDone INT,
                                street3CheckRaiseDone INT,
                                street4CheckCallRaiseChance INT,
                                street4CheckCallDone INT,
                                street4CheckRaiseDone INT,
                                street0Calls INT,
                                street1Calls INT,
                                street2Calls INT,
                                street3Calls INT,
                                street4Calls INT,
                                street0Bets INT,
                                street1Bets INT,
                                street2Bets INT,
                                street3Bets INT,
                                street4Bets INT,
                                street0Raises INT,
                                street1Raises INT,
                                street2Raises INT,
                                street3Raises INT,
                                street4Raises INT,
                                street1Discards INT,
                                street2Discards INT,
                                street3Discards INT)

table Rank;
CREATE TABLE Rank (
                        id INTEGER PRIMARY KEY,
                        name TEXT NOT NULL)

table RawHands;
CREATE TABLE RawHands (
                        id INTEGER PRIMARY KEY,
                        handId BIGINT NOT NULL,
                        rawHand TEXT NOT NULL,
                        complain BOOLEAN NOT NULL DEFAULT FALSE)

table RawTourneys;
CREATE TABLE RawTourneys (
                        id INTEGER PRIMARY KEY,
                        tourneyId BIGINT NOT NULL,
                        rawTourney TEXT NOT NULL,
                        complain BOOLEAN NOT NULL DEFAULT FALSE)

table Sessions;
CREATE TABLE Sessions (
                        id INTEGER PRIMARY KEY,
                        weekId INT,
                        monthId INT,
                        sessionStart timestamp NOT NULL,
                        sessionEnd timestamp NOT NULL)

table SessionsCache;
CREATE TABLE SessionsCache (
                                id INTEGER PRIMARY KEY,
                                sessionId INT,
                                startTime timestamp NOT NULL,
                                endTime timestamp NOT NULL,
                                gametypeId INT,
                                playerId INT,
                                n INT,
                                street0VPIChance INT,
                                street0VPI INT,
                                street0AggrChance INT,
                                street0Aggr INT,
                                street0CalledRaiseChance INT,
                                street0CalledRaiseDone INT,
                                street0FaceRaise INT,
                                street0_2BChance INT,
                                street0_2BDone INT,
                                street0_3BChance INT,
                                street0_3BDone INT,
                                street0_4BChance INT,
                                street0_4BDone INT,
                                street0_C4BChance INT,
                                street0_C4BDone INT,
                                street0_FoldTo2BChance INT,
                                street0_FoldTo2BDone INT,
                                street0_FoldTo3BChance INT,
                                street0_FoldTo3BDone INT,
                                street0_FoldTo4BChance INT,
                                street0_FoldTo4BDone INT,
                                street0_SqueezeChance INT,
                                street0_SqueezeDone INT,
                                raiseToStealChance INT,
                                raiseToStealDone INT,
                                stealChance INT,
                                stealDone INT,
                                success_Steal INT,
                                street1Seen INT,
                                street2Seen INT,
                                street3Seen INT,
                                street4Seen INT,
                                sawShowdown INT,
                                street1Aggr INT,
                                street2Aggr INT,
                                street3Aggr INT,
                                street4Aggr INT,
                                otherRaisedStreet0 INT,
                                otherRaisedStreet1 INT,
                                otherRaisedStreet2 INT,
                                otherRaisedStreet3 INT,
                                otherRaisedStreet4 INT,
                                foldToOtherRaisedStreet0 INT,
                                foldToOtherRaisedStreet1 INT,
                                foldToOtherRaisedStreet2 INT,
                                foldToOtherRaisedStreet3 INT,
                                foldToOtherRaisedStreet4 INT,
                                wonWhenSeenStreet1 INT,
                                wonWhenSeenStreet2 INT,
                                wonWhenSeenStreet3 INT,
                                wonWhenSeenStreet4 INT,
                                wonAtSD INT,
                                raiseFirstInChance INT,
                                raisedFirstIn INT,
                                foldBbToStealChance INT,
                                foldedBbToSteal INT,
                                foldSbToStealChance INT,
                                foldedSbToSteal INT,
                                street1CBChance INT,
                                street1CBDone INT,
                                street2CBChance INT,
                                street2CBDone INT,
                                street3CBChance INT,
                                street3CBDone INT,
                                street4CBChance INT,
                                street4CBDone INT,
                                foldToStreet1CBChance INT,
                                foldToStreet1CBDone INT,
                                foldToStreet2CBChance INT,
                                foldToStreet2CBDone INT,
                                foldToStreet3CBChance INT,
                                foldToStreet3CBDone INT,
                                foldToStreet4CBChance INT,
                                foldToStreet4CBDone INT,
                                common INT,
                                committed INT,
                                winnings INT,
                                rake INT,
                                rakeDealt decimal,
                                rakeContributed decimal,
                                rakeWeighted decimal,
                                totalProfit INT,
                                allInEV decimal,
                                showdownWinnings INT,
                                nonShowdownWinnings INT,
                                street1CheckCallRaiseChance INT,
                                street1CheckCallDone INT,
                                street1CheckRaiseDone INT,
                                street2CheckCallRaiseChance INT,
                                street2CheckCallDone INT,
                                street2CheckRaiseDone INT,
                                street3CheckCallRaiseChance INT,
                                street3CheckCallDone INT,
                                street3CheckRaiseDone INT,
                                street4CheckCallRaiseChance INT,
                                street4CheckCallDone INT,
                                street4CheckRaiseDone INT,
                                street0Calls INT,
                                street1Calls INT,
                                street2Calls INT,
                                street3Calls INT,
                                street4Calls INT,
                                street0Bets INT,
                                street1Bets INT,
                                street2Bets INT,
                                street3Bets INT,
                                street4Bets INT,
                                street0Raises INT,
                                street1Raises INT,
                                street2Raises INT,
                                street3Raises INT,
                                street4Raises INT,
                                street1Discards INT,
                                street2Discards INT,
                                street3Discards INT)

table Settings;
CREATE TABLE Settings
            (version INTEGER NOT NULL)

table Sites;
CREATE TABLE Sites (
                        id INTEGER PRIMARY KEY,
                        name TEXT NOT NULL,
                        code TEXT NOT NULL)

table StartCards;
CREATE TABLE StartCards (
                        id INTEGER PRIMARY KEY,
                        category TEXT NOT NULL,
                        name TEXT NOT NULL,
                        rank SMALLINT NOT NULL,
                        combinations SMALLINT NOT NULL)

table TourneyPayouts;
CREATE TABLE TourneyPayouts (
                        id INTEGER PRIMARY KEY,
                        tourneyId INT NOT NULL,
                        place INT NOT NULL,
                        amount INT NOT NULL,
                        source TEXT NOT NULL,
                        FOREIGN KEY (tourneyId) REFERENCES Tourneys(id),
                        UNIQUE (tourneyId, place))

table TourneyTypes;
CREATE TABLE TourneyTypes (
                        id INTEGER PRIMARY KEY,
                        siteId INT NOT NULL,
                        currency VARCHAR(4),
                        buyin INT,
                        fee INT,
                        category TEXT,
                        limitType TEXT,
                        buyInChips INT,
                        stack VARCHAR(8),
                        maxSeats INT,
                        rebuy BOOLEAN,
                        rebuyCost INT,
                        rebuyFee INT,
                        rebuyChips INT,
                        addOn BOOLEAN,
                        addOnCost INT,
                        addOnFee INT,
                        addOnChips INT,
                        knockout BOOLEAN,
                        koBounty INT,
                        progressive BOOLEAN,
                        step BOOLEAN,
                        stepNo INT,
                        chance BOOLEAN,
                        chanceCount INT,
                        speed TEXT,
                        shootout BOOLEAN,
                        matrix BOOLEAN,
                        multiEntry BOOLEAN,
                        reEntry BOOLEAN,
                        fast BOOLEAN,
                        newToGame BOOLEAN,
                        homeGame BOOLEAN,
                        split BOOLEAN,
                        sng BOOLEAN,
                        fifty50 BOOLEAN,
                        time BOOLEAN,
                        timeAmt INT,
                        satellite BOOLEAN,
                        doubleOrNothing BOOLEAN,
                        cashOut BOOLEAN,
                        onDemand BOOLEAN,
                        flighted BOOLEAN,
                        guarantee BOOLEAN,
                        guaranteeAmt INT,
                        lottery BOOLEAN DEFAULT FALSE,
                        multiplier INT DEFAULT 1)

table Tourneys;
CREATE TABLE Tourneys (
                        id INTEGER PRIMARY KEY,
                        tourneyTypeId INT,
                        sessionId INT,
                        siteTourneyNo INT,
                        entries INT,
                        prizepool INT,
                        startTime timestamp,
                        endTime timestamp,
                        tourneyName TEXT,
                        totalRebuyCount INT,
                        totalAddOnCount INT,
                        added INT,
                        addedCurrency VARCHAR(4),
                        comment TEXT,
                        commentTs timestamp)

table TourneysCache;
CREATE TABLE TourneysCache (
                                id INTEGER PRIMARY KEY,
                                sessionId INT,
                                startTime timestamp NOT NULL,
                                endTime timestamp NOT NULL,
                                tourneyId INT,
                                playerId INT,
                                n INT,
                                street0VPIChance INT,
                                street0VPI INT,
                                street0AggrChance INT,
                                street0Aggr INT,
                                street0CalledRaiseChance INT,
                                street0CalledRaiseDone INT,
                                street0FaceRaise INT,
                                street0_2BChance INT,
                                street0_2BDone INT,
                                street0_3BChance INT,
                                street0_3BDone INT,
                                street0_4BChance INT,
                                street0_4BDone INT,
                                street0_C4BChance INT,
                                street0_C4BDone INT,
                                street0_FoldTo2BChance INT,
                                street0_FoldTo2BDone INT,
                                street0_FoldTo3BChance INT,
                                street0_FoldTo3BDone INT,
                                street0_FoldTo4BChance INT,
                                street0_FoldTo4BDone INT,
                                street0_SqueezeChance INT,
                                street0_SqueezeDone INT,
                                raiseToStealChance INT,
                                raiseToStealDone INT,
                                stealChance INT,
                                stealDone INT,
                                success_Steal INT,
                                street1Seen INT,
                                street2Seen INT,
                                street3Seen INT,
                                street4Seen INT,
                                sawShowdown INT,
                                street1Aggr INT,
                                street2Aggr INT,
                                street3Aggr INT,
                                street4Aggr INT,
                                otherRaisedStreet0 INT,
                                otherRaisedStreet1 INT,
                                otherRaisedStreet2 INT,
                                otherRaisedStreet3 INT,
                                otherRaisedStreet4 INT,
                                foldToOtherRaisedStreet0 INT,
                                foldToOtherRaisedStreet1 INT,
                                foldToOtherRaisedStreet2 INT,
                                foldToOtherRaisedStreet3 INT,
                                foldToOtherRaisedStreet4 INT,
                                wonWhenSeenStreet1 INT,
                                wonWhenSeenStreet2 INT,
                                wonWhenSeenStreet3 INT,
                                wonWhenSeenStreet4 INT,
                                wonAtSD INT,
                                raiseFirstInChance INT,
                                raisedFirstIn INT,
                                foldBbToStealChance INT,
                                foldedBbToSteal INT,
                                foldSbToStealChance INT,
                                foldedSbToSteal INT,
                                street1CBChance INT,
                                street1CBDone INT,
                                street2CBChance INT,
                                street2CBDone INT,
                                street3CBChance INT,
                                street3CBDone INT,
                                street4CBChance INT,
                                street4CBDone INT,
                                foldToStreet1CBChance INT,
                                foldToStreet1CBDone INT,
                                foldToStreet2CBChance INT,
                                foldToStreet2CBDone INT,
                                foldToStreet3CBChance INT,
                                foldToStreet3CBDone INT,
                                foldToStreet4CBChance INT,
                                foldToStreet4CBDone INT,
                                common INT,
                                committed INT,
                                winnings INT,
                                rake INT,
                                rakeDealt decimal,
                                rakeContributed decimal,
                                rakeWeighted decimal,
                                totalProfit INT,
                                allInEV decimal,
                                showdownWinnings INT,
                                nonShowdownWinnings INT,
                                street1CheckCallRaiseChance INT,
                                street1CheckCallDone INT,
                                street1CheckRaiseDone INT,
                                street2CheckCallRaiseChance INT,
                                street2CheckCallDone INT,
                                street2CheckRaiseDone INT,
                                street3CheckCallRaiseChance INT,
                                street3CheckCallDone INT,
                                street3CheckRaiseDone INT,
                                street4CheckCallRaiseChance INT,
                                street4CheckCallDone INT,
                                street4CheckRaiseDone INT,
                                street0Calls INT,
                                street1Calls INT,
                                street2Calls INT,
                                street3Calls INT,
                                street4Calls INT,
                                street0Bets INT,
                                street1Bets INT,
                                street2Bets INT,
                                street3Bets INT,
                                street4Bets INT,
                                street0Raises INT,
                                street1Raises INT,
                                street2Raises INT,
                                street3Raises INT,
                                street4Raises INT,
                                street1Discards INT,
                                street2Discards INT,
                                street3Discards INT)

table TourneysPlayers;
CREATE TABLE TourneysPlayers (
                        id INTEGER PRIMARY KEY,
                        tourneyId INT,
                        playerId INT,
                        entryId INT,
                        rank INT,
                        winnings INT,
                        winningsCurrency VARCHAR(4),
                        rebuyCount INT,
                        addOnCount INT,
                        koCount decimal,
                        koWinnings INT,
                        comment TEXT,
                        commentTs timestamp,
                        FOREIGN KEY (tourneyId) REFERENCES Tourneys(id),
                        FOREIGN KEY (playerId) REFERENCES Players(id)
                        )

table Weeks;
CREATE TABLE Weeks (
                        id INTEGER PRIMARY KEY,
                        weekStart timestamp NOT NULL)

table sqlite_sequence;
CREATE TABLE sqlite_sequence(name,seq)

table sqlite_stat1;
CREATE TABLE sqlite_stat1(tbl,idx,stat)

table sqlite_stat4;
CREATE TABLE sqlite_stat4(tbl,idx,neq,nlt,ndlt,sample)
