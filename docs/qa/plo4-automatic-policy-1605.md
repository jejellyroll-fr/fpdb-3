# Automatic PLO4 check-raise policy

The automatic policy is limited to declared native PokerStars.COM cash
Omaha high hands with two exact standard blinds. Converted or unresolved
sources, other rooms, tournaments, fast and home games, mixed games, extra
posts and short blinds remain unverified. Explicit policies remain available
to callers with independently verified rules.

[PokerStars Omaha rules](https://www.pokerstars.com/poker/games/omaha/)
describe the pot-limit maximum as the active pot, table bets and the amount
to call, and the minimum raise as the previous bet or raise. The page does
not establish historical effective dates or cumulative short-all-in rules.
The timeline therefore retains its unverified reopening policy. This
implementation does not certify room-specific special posts or historical
rule changes. Contradictory action sequences and over-pot bets are rejected.

The tests use invented histories with explicit source declarations to exercise
the import contract. They do not establish the provenance of any archived
hand. Tests compare stored values, HUD cache, rebuilt cache and Research
observations for flop, turn and river.
