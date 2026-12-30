# KingsClub Drawmaha labels

New imports retain separate category IDs for `Drawmaha`, `2-7 Drawmaha` and
`Captain`. Existing rows stored as `drawmaha` retain their original category.
The old mapping combined Captain with 2-7 Drawmaha, so those rows cannot be
separated without their source histories.

The conventional Drawmaha draw side uses five-card high, as described in the
[BARGE rules](https://www.barge.org/rulebook/dramaha.html) and
[SWC rules](https://swcpoker.club/poker-rules/draw-poker-games/drawmaha-sviten-poker).
The 2-7 variant uses unrestricted deuce-to-seven. The unqualified KingsClub
Captain label does not establish a draw ranking, so its rule remains unknown.
The category records the label without inferring an award or a showdown.
The KingsClub fold example does not independently certify either split award.

The board and draw structure is shared with the existing Drawmaha reader.
Newly recognized labels record the exchange after flop betting and before
turn betting. Explicit uncalled bets are returned once. Raw native histories
and player mappings are excluded from the synthetic tests.
