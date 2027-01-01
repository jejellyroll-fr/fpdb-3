# Native SwC Poker capture

The downloaded SwC client does not write hand-history files for every game
family, and even for Hold'em/Omaha the text history omits data the client had --
for example the second board of a double-board bomb pot (the room writes one
board and pays out for two). Stud, draw, mixed games such as Drawmaha, and OFC
therefore need a capture path independent from the normal FPDB auto-import
directory. This works on macOS, Linux, and Windows; the mechanism differs by
platform (see "Loading the tap" below) but the archive format and decoder are
shared.

The tap is off until you turn it on in **Tools ▸ Live capture…**, after reading
what it does and the account risk; the capture command asks on the terminal.
See [live-capture.md](live-capture.md).

## Loading the tap

The tap is a small C library that records the plaintext OpenSSL hands back to
the client. How it gets in front of OpenSSL depends on the platform:

- **macOS / Linux** launch the client with the tap interposed --
  `DYLD_INSERT_LIBRARIES` / `LD_PRELOAD` -- so it must be started *through* the
  capture command (below). The client's own OpenSSL symbols are then overridden
  at load time.
- **Windows** has no launch-time interposition, and its client is a 32-bit Qt
  app that resolves OpenSSL dynamically (through `ssleay32.dll`), so nothing is
  in any import table to redirect. Instead the tap DLL is **injected** into the
  already-running `SwCPoker.exe` by a small same-bitness injector, and inside the
  client it installs an inline hook over `SSL_read`/`SSL_write` in `ssleay32.dll`.
  You therefore start the SwC client normally, then attach:

  ```bash
  uv run python -m fpdb_3_legacy.capture.swc_client --build   # first time only
  uv run python -m fpdb_3_legacy.capture.swc_client           # inject + follow
  ```

  Once the tap is turned on, starting Auto Import in the GUI does the same thing
  for an enabled SwC site: it builds the tap and injector and injects into the
  running client. The
  `swc-native.status` file records `tap-loaded` when the DLL is in and
  `tap-hooked` once SSL is hooked; capture begins on the client's next secure
  read. Both artifacts are 32-bit to match the client, built with clang (or a
  32-bit MinGW gcc); on a machine with only clang, the Windows SDK and MSVC x86
  import libraries are located automatically.

## Why this capture path

The SwC 2.0 macOS application is a native x86_64 Qt client. It connects to the
lobby on TCP 20001 and assigns tables to varying game-server ports (observed
20013 and 20020) using its bundled OpenSSL 1.0.
Packet capture sees encrypted TLS and requires elevated BPF access. The client
binary is unsigned and imports `SSL_read` and `SSL_write` directly, so FPDB can
passively observe plaintext after decryption without modifying the application
bundle or network traffic.

The tap defaults are intentionally narrow:

- server-to-client data only;
- SWC game-server ports are detected automatically;
- archive permissions `0600` under `~/.fpdb/swc-native-capture`;
- the lobby/login port 20001 is explicitly excluded.

Outbound capture is diagnostic-only because it can contain session-sensitive
messages.

## Build and run

First close SwC normally. An already-running process cannot inherit the tap.
The launcher also removes terminal `LANG`/`LC_*` variables because the older
Qt/C++ runtime bundled by SwC otherwise aborts while parsing decimal skin
values. This mirrors the environment used when the application starts from
Finder.

```bash
uv run python -m fpdb_3_legacy.capture.swc_client --build
uv run python -m fpdb_3_legacy.capture.swc_client
```

New native dealer messages are printed live with an `[SWC]` prefix. Qt window
diagnostics may still appear on stderr; they are unrelated to the capture.

Play one complete hand, close SwC normally, then validate the archive:

```bash
uv run python -m fpdb_3_legacy.capture.swc_client \
  --inspect ~/.fpdb/swc-native-capture/swc-native.raw
```

Dealer messages can be rendered separately while native state-snapshot decoding
is being developed:

```bash
uv run python -m fpdb_3_legacy.capture.swc_client \
  --dealer-history ~/.fpdb/swc-native-capture/swc-native.raw
```

Stable table ids, hand ids, round numbers, player identities, and snapshot
counts can be inspected without guessing undecoded action fields:

```bash
uv run python -m fpdb_3_legacy.capture.swc_client \
  --session-summary ~/.fpdb/swc-native-capture/swc-native.raw
```

Opaque changes in the native player-funds field can be inspected separately.
They are useful for correlating a seat with a player, but they are not monetary
amounts and must not be used as bets, stacks, or collections:

```bash
uv run python -m fpdb_3_legacy.capture.swc_client \
  --stack-history ~/.fpdb/swc-native-capture/swc-native.raw
```

The class-22 snapshot suffix also carries native animation events. These are
useful evidence for action decoding, but they are still reported as native
fields rather than FPDB actions:

```bash
uv run python -m fpdb_3_legacy.capture.swc_client \
  --animation-events ~/.fpdb/swc-native-capture/swc-native.raw
```

The confirmed fields can also be rendered as FPDB-aligned capture envelopes.
They include raw payload hashes, snapshot diffs, and per-snapshot native
animation events, but remain explicitly `capture_only`:

```bash
uv run python -m fpdb_3_legacy.capture.swc_client \
  --normalized-json ~/.fpdb/swc-native-capture/swc-native.raw
```

The archive is an append-only sequence of records. Each record preserves its
timestamp, direction, peer port, and the exact plaintext buffer returned by
OpenSSL. Do not publish an archive without reviewing it for player or session
data.

The adjacent `swc-native.status` file contains `tap-loaded` when dyld loaded
the interposer successfully. This separates injection failures from sessions
where no matching game-server buffer was received.

## Confirmed protocol fields

The native stream uses unsigned 32-bit little-endian message framing. Message
class 34 supplies table name/id and tournament id; class 22 supplies state
snapshots. A tournament table the room seats the player at can arrive with no
class-34 descriptor and only a class-31 one (#829): tournament id at offset 6,
table id at 14, the tournament id again at 19, the name's length (u16) at 24 and
the name from 26. Both descriptors end the name with the same block: three
bytes, a two-letter game signature, `03`, the seat capacity, then `12` on a
cash table or `00` on a tournament one. The signature's first letter is the
limit (`F` fixed, `P` pot, `U` no-limit, as the lobby lists every table) and
its second is `R` for a cash table or `T` for a tournament one. Across the captured Hold'em, Omaha, OFC, and tournament sessions,
the snapshot decoder has confirmed hand id, table id, round number, and each
length-prefixed player id/name. The full payload remains attached to every
snapshot while the variable card/action suffix is decoded.

Observed Hold'em and Omaha round values are `0` reset, `1` preflop, `2` flop,
`3` turn, `4` river, `5` showdown, and `6` settlement. Each player's funds,
active bit and cards live in the seat state block that *precedes* the player's
record; see "Seat array and native amounts" below. (Earlier notes here called
the funds opaque and non-monetary: they were read from the block after the
name -- the next player's -- and as a plain integer.)

### Seat array and native amounts

Established on the 2026-11-20 session (a 7-Card Stud freeroll, PLO, Drawmaha;
#829) and checked against the room's own `<nick s="N">` seat attributes, every
seat the Hold'em evidence had proven, and the Dealer's settlements.

- **Amounts.** Funds, roster stacks and animation amounts are one byte when
  under 32; otherwise the first byte sets `0x40` and keeps the low five bits,
  and the next two bytes hold the rest: `5c 2e 00` is 28 + 46 x 32 = 1500,
  `48 01 00` is 40 (`decode_native_amount`). Read as plain integers, every
  stack and every amount of 32 or more was wrong -- 1500 chips read as 11868,
  a $4.00 roster stack as 31.52.
- **Seat array.** A class-22 snapshot is `16 00`, a sequence number, four
  bytes, a flag, the two-letter game code (`SF`, `OP`, ...), the seat count at
  offset 13, then one entry per seat: `00` for an empty seat, or `01` + the
  seat's state block + the player's record (id, name, ..., `f0 bf`, then at a
  showdown a length-prefixed hand label). The type-9 index is this seat
  number (`_walk_native_seats`). 1755 of 1763 snapshots of the session walk;
  the rest are left unseated rather than guessed.
- **Seat state block.** `01 <flags> <8x> 00 <status> 00 00 00 00`, then the
  funds (amount), the street bet (amount), six bytes, and the cards: a count and
  that many slots, `ff` for a hidden card -- two down cards, the door card,
  fourth to sixth street, the seventh down card for stud (`native_seat_cards`).
  Status bit `0x40` is the player to act.
- **Animation events.** Types 1, 2, 3, 4, 6 and 25 are type, action, amount,
  seat: four bytes, six with a long amount. Types 7, 9 and 12 add a
  length-prefixed label and six bytes; the label is `TO` on an action the room
  takes for a player who timed out and `UB` on an uncalled bet, empty
  otherwise. Read at fixed lengths, either form threw the whole event list away.
- A snapshot's funds already reflect the actions it lists: 452 of 452 stud
  actions match their seat's funds change exactly.

Native type-15 settlement events are decoded separately. They provide the
winner roster index/name and the exact integer from `<money a="…">`; normalized hands
store it as `amount_native`. The same tag proves the settlement scale:
real-money marker `mt="R"` uses 100 native units per displayed unit (`120` →
`1.20`, `280` → `2.80`, `48` → `0.48`), while tournament marker `mt="T"`
uses one (`125` → `125`, `325` → `325`). Collections also preserve
`amount_displayed`, `money_type`, and `native_units_per_display_unit`. This
scale is not applied to action bytes until their full-width encoding is
confirmed.

Snapshot player order is exposed as `roster_index`, never as an FPDB seat.
Likewise, type-15 `<nick s="…">` is `player_index`; all four captured examples
match the winner's roster position. Both normalized player and collection
`seat_idx` fields remain null until the separate animation/table-seat mapping
is decoded. (It now is -- "Seat array and native amounts"; stud players carry
their seat, Hold'em and draw still take theirs from the evidence below.)

Normalized animation and action evidence likewise exposes the raw fourth byte
as `native_index`; `seat_idx` stays null even when a player identity is proven.
The client changes other candidate index bytes during a hand, so physical table
seat semantics are not claimed.

Dealer-chat winner lines are correlated with the latest native hand id already
observed on the same table. They supplement type-15 events only when the same
player/native amount is absent and carry `seat_idx: null` rather than inventing
a seat. On `test3.raw`, this recovers 11 additional exact settlements, bringing
settlement coverage from 4 to 15 of 24 normalized hands. Parenthesized
Hold'em/Omaha winner lines are accepted; OFC summary lines use a different
grammar and remain outside this settlement path.

Dealer lines shaped `Uncalled bet (…) returned to …` are stored separately in
the normalized `returned` array with the same exact cash/tournament scaling.
They are not collections and are not silently subtracted from action amounts;
future pot construction can apply them explicitly.

For cash games only, a returned amount can anchor a player to a native action
index when the final type-9 bet has the identical native byte. This proves
`index 8 → unebu` in Hold'em hand `298328340` and `index 0 → CAAD1` in PLO hand
`298328350`. Raises and tournament bytes are excluded from this rule.

A no-show winner supplies a second conservative anchor when every dealt index
has exactly the expected number of type-1 events (two Hold'em, four Omaha,
five Drawmaha), all fold indices are removed, and exactly one dealt index
remains. Ambiguous or showdown hands do not use this elimination.

Other in-hand Dealer lines are retained chronologically in `dealer_events`,
including timeouts and `Hand complete`. The audit exposes the latter as
`dealer_hand_complete`; timeout text is evidence only because captured examples
do not map unambiguously to an adjacent fold action.

The exact Hold'em/Omaha line `New hand started` is also retained and exposed as
`dealer_hand_started`. Numbered OFC lines (`New hand started (n of m)`) have a
different ordering and are deliberately excluded from this start marker.

Observed native animation-event lists are encoded as a little-endian event
count followed by compact records. Type 9 carries action-like bytes in the
shape `type/action/funds/seat` plus zero card-mnemonic bytes, and type 15
carries the dealer table message text. The capture for `test3.raw` currently
decodes 952 ordered animation events across 255 snapshots. Type-9 `funds` values match observed cash blinds
(`2`/`4` displays as `0.02`/`0.04`), while type-15 winner amounts preserve the
exact native integer and formatted dealer text. Actions remain capture evidence
until seat coverage and every amount rule are validated.

Variable type-10 events now preserve and decode evaluated-card mnemonics. For
example, `D.47;46;45;26;24.O.H` becomes `Ks Kh Kd 8h 8c`, matching the dealer's
full-house description. This is showdown-combination evidence; it is not yet
split into board and private cards.

Hold'em/Omaha snapshots also expose the cumulative community board immediately
before the table footer. The observed PLO hand progresses from `9h 8c 5h` to
`9h 8c 5h Ks`, then `9h 8c 5h Ks Kh`; the normalized step `board` field now
contains these confirmed cards.

When a hand has exactly one native winner and one evaluated type-10
combination, the decoder also derives only the private cards actually used by
subtracting the board as a multiset. The confirmed PLO example yields `Kd 8h`
for CAAD1. This does not claim the player's complete four-card Omaha hand.

The normalized evidence labels the confirmed native action codes (`1` fold,
`2` check, `3` call, `6` small blind, `7` big blind, `8` bet, `9` raise). On
`test3.raw` contains 242 type-9 events, including 183 carrying a confirmed
poker action code. Returned-bet and unique foldout-winner anchors prove a
player for 13 type-9 events and 10 recognized poker actions. All others retain
their native index, code, funds byte, and raw bytes without an invented player.

The type-9 funds field is preserved as `funds_byte`, not as an FPDB amount.
(Since #829 it is the decoded amount: the "80 ... 48" below is a long amount
read as one byte, see "Seat array and native amounts".)
Small cash blinds happen to match their native units, but hand `298328344`
contains a final bet byte of `80` followed by an exact return of `48`, proving
that direct amount semantics do not generalize. No action byte is summed into a
pot or labelled contribution/raise-to.

When an unknown animation prevents decoding the enclosing list, one uniquely
shaped 12-byte type-9 record can still be retained. This recovers observed
calls to 16, a bet of 80, and a call of 20 that were formerly hidden in
`test3.raw`.

Auxiliary animation types 1, 2, 3, and 25 have an observed fixed four-byte
shape. Their poker meaning remains intentionally unnamed, but decoding their
length restores complete event lists and preserves their exact order.

For Hold'em/Omaha, type 1 is confirmed as the private-card deal animation: it
appears twice per active Hold'em seat and four times per active Omaha seat.
Type 2 appears three times on the flop and once on both turn and river, while
type 3 opens that community-card transition. A type-9 action preceding these
events is therefore assigned to the previous FPDB street in normalized
evidence.

The normalized `action_evidence` chronology requires both a proven player and
native action label. It currently contains only the six returned-bet-anchored
actions; all ordered native events stay in `steps[].native_events`. The FPDB
`actions` array remains empty until player identity and amount semantics are
complete for the entire hand.

An evidence audit can be printed without expanding the full normalized JSON:

```bash
uv run python -m fpdb_3_legacy.capture.swc_client \
  --importability-audit ~/.fpdb/swc-native-capture/test3.raw
```

For every hand it reports resolved/total native player correlations,
resolved/total poker actions, unresolved action labels, observed blinds, and
settlement. The same fields live under
`metadata.importability` in normalized JSON. A hand remains `capture_only` if
even one player attribution is unresolved or its beginning/settlement is not
present; this also makes captures that started mid-hand explicit.

The player flag word exposes an observed active-player bit, but it is not used
as seat evidence. (The contradictions below came from reading it in the next
player's block; read from the player's own, it is consistent, and the seat
array now gives seats outright.) Pairing it with type 6 or type 9 produces contradictions, so
neither animation index can safely be treated as a stable player seat.

The complete observed native status byte is also preserved per player as
`native_status_values`. Only bit `0x40` currently has a confirmed meaning; the
other bits remain raw evidence until positive and negative examples establish
their semantics.

The former funds-based propagation and within-hand elimination experiments are
retained only in private diagnostic code; normalized output does not consume
them.

## Importability policy

Capturing a game does not make it importable. Raw captures are decoded into the
existing SwC normalization envelope first. A variant is enabled for `Hand.py`
only when actions, forced bets, street transitions, cards, collections, and
settlement can be represented truthfully. OFC and incomplete mixed-game hands
remain `capture_only`.

OFC Dealer lines shaped `Hand #n finished - player: ±points` and `TOTAL - …`
are decoded into `ofc_result` and `ofc_total`. Signed point values and the OFC
hand number are preserved exactly; they are scoring evidence, not Hold'em-style
actions or monetary collections.

A compact JSON-lines export avoids parsing the full snapshot envelope:

```bash
uv run python -m fpdb_3_legacy.capture.swc_client \
  --ofc-summary ~/.fpdb/swc-native-capture/test3.raw
```

Each line includes table/hand ids, resolved variant, hand scores, totals,
fantasy land, payouts, session start/completion markers, and the evaluated
showdown rows described below.

The OFC settlement snapshot reveals each shown board as evaluated rows shaped
`<X>.<card;ids>.<Y>.<Z>` (for example `H.42;19;16;14;13.M.H` decodes to
`Qh 6s 6c 5h 5d`). The richest such snapshot is decoded into `ofc_showdown_rows`:
each row keeps its exact cards and card count, and a three-card row is labelled
`row: top` because an OFC top row is always three cards. Five-card rows keep
`row: null` — middle and bottom are not distinguished, and rows are not grouped
into per-player boards, because the token order does not reliably match player
identity (grouping a captured example sequentially produces fouled boards and
dealer descriptions that contradict the assignment). The decode is rejected
outright if any card id repeats across rows, guarding against false-positive
byte matches. These rows are showdown-card evidence only; OFC stays
`capture_only` and no seat or per-round placement is claimed.

Final OFC lines shaped `player wins 82.56` are stored in `ofc_payouts` with
their exact two-decimal cash value and 100-unit scale. They remain separate
from per-hand point scores and ordinary poker collections.

Fantasy-land transitions are stored per player in `ofc_fantasy_land`, including
the explicit rule that the button is not moved. The captured table payloads use
opaque names (`Scimitar #3`, `Attard #1`) and contain no Pineapple marker, so
the name alone does not identify the variant. Attard nevertheless has a repeated
five-card initial deal followed by three-card deals in rounds 1–4, proving
`ofc_variant: pineapple`. Scimitar remains `unresolved` because its capture
begins at the end. Type-1 events are labelled `ofc_card_deal` and native action
code 21 is retained as OFC `turn_commit` evidence; the final placed rows are
decoded at settlement (see `ofc_showdown_rows` below), but the per-round
placement sequence and the discarded Pineapple card are not.

An explicit `Game complete, n hands played` marker is stored as
`ofc_game_complete` on the final captured hand, preserving the session hand
count independently from scores and payouts.

`New game started (n hands)` arrives before the first snapshot and is queued
until that next hand id, then stored as `ofc_game_start.planned_hands`. It is an
initial plan rather than an expected final count because fantasy land can add
hands to the session.

The captured table `No-Rake Micro Stakes 2-7 Single Draw` maps to FPDB
`base=draw`, `category=27_1draw`, `limitType=nl` with streets
`BLINDSANTES/DEAL/DRAWONE`. Its archive contains only one empty round-0
snapshot and no played hand, so no Draw action or discard semantics are claimed.

`Drawmaha` is classified separately as FPDB `base=draw`,
`category=drawmaha`, with the existing five-street DrawHand profile. Its limit
type remains unknown and its four captured hands remain `capture_only`; the
generic word `draw` no longer misclassifies them as 2-7 Single Draw.

Observed Drawmaha native rounds map as `0` blinds, `1` deal/first action round,
`2` `DRAWONE`, `3` `DRAWTWO`, `4` `DRAWTHREE`, `6` showdown, and `7`
settlement. Three complete captured hands end during round 1; the only round
3/4 hand starts mid-hand. Street placement is therefore available; per-player
draw counts are decoded from the dealer draw lines (see below) when present,
while the specific discarded and replacement cards remain undecoded.

The five-card deal count plus a unique no-show survivor identifies five
Drawmaha actions across the three complete hands: FoxPoker at native index 3,
and Rekegutt at native index 1. The partial round-3/4 hand receives no player
attribution.

## Draw-game discards

The dealer announces every draw exactly — `First draw: <player> draws 2`,
`Second draw: <player> stands pat`, `Final draw: <player> draws 1` — so the
per-player discard count is decoded from that text (never from action bytes)
into `native_draws`. Each entry keeps the dealer's own round ordinal
(`first`/`second`/`final`), the exact `cards_drawn` (zero for `stands pat`), and
`seat_idx: null`. A single-draw game shows only `final`; triple-draw games
(2-7 Triple Draw, Badugi, Badeucy, Badacey) show all three. The specific
discarded and replacement cards are still not decoded — only how many each
player drew.

## Mixed-game per-hand identification

A mixed-game table name never states the current game, and the native
game-type code is not carried at a fixed offset in the class-22 snapshot or the
class-34 table header. The rotation is instead announced in a class-26 message
shaped `Game changes to <NL|PL|FL> <game> <small>/<big>` (e.g. `Game changes to
FL 2-7 Triple Draw 40/80`). The game label matches a `SWC_GAME_DEFINITIONS`
label exactly, so `parse_native_game_change` resolves the FPDB base/category
through that shared HTTP-adapter table and the `NL`/`PL`/`FL` prefix gives the
limit type.

Each hand is bound to the most recent announced game at its first snapshot
(`native_game`), which then drives `family`, `base`, `category` and `limit_type`
instead of the table-name heuristic. On the captured `Sunday Mini 12-Game Mix`
this identifies 42 hands across all twelve games — Hold'em, Omaha, Omaha H/L,
Stud, Stud H/L, Razz, 2-7 Single Draw, 2-7 Triple Draw, Badugi, Badeucy and
Badacey — and each classification is corroborated by the observed round span
(max round 6 for flop games, 7 for stud, 9 for triple draw, 5 for single draw).
Hands captured before the first announcement keep the name-based family. The
hands stay `capture_only`: identification does not by itself decode every action
or resolve seats.

## Per-game streets

Once the exact game is known, `streets.allStreets` and each step's `street` are
resolved by FPDB category instead of family, so stud and the two draw depths no
longer share one profile:

- stud / stud H/L / razz: `BLINDSANTES, THIRD, FOURTH, FIFTH, SIXTH, SEVENTH`;
- 2-7 Single Draw: `BLINDSANTES, DEAL, DRAWONE`;
- 2-7 Triple Draw / Badugi / Badeucy / Badacey: `BLINDSANTES, DEAL, DRAWONE,
  DRAWTWO, DRAWTHREE`.

The native round -> street maps are anchored on the observed round span and, for
draw games, on the dealer-announced draw rounds (first/second/final at native
rounds 2/4/6); settlement is the last round and showdown the one before it.
Hold'em/Omaha keep their existing family profile and the community-card
round-before-reveal shift. Draw betting events on even native rounds still
belong to the preceding betting street until the draw transition.

## Stud hands (#829)

**Cards.** Each seat's cards are read from its own state block
(`native_seat_cards`): two down cards, the door card, fourth to sixth street,
then the seventh-street down card, `0xFF` where hidden. `extract_native_stud_upcards`
merges the readings of every snapshot slot by slot, so a card shown later fills
a slot hidden earlier; the down cards are compared as a set, because the
showdown lists them in hand-ranking order. A seat whose readings disagree is
dropped, and a card appearing twice rejects the whole decode. Down cards show
for the local player throughout, and for anyone else once all in or at the
showdown. The local player is the captured login, or else the single seat
showing its down cards on the first snapshot that deals them; the envelope
names it `hero`, which `StudHand.join_holecards` needs to file those cards as
down cards.

**Actions.** A stud action's player is whoever the seat array puts in the seat
the type-9 event names (`player_evidence_source: native_seat_record`); the
earlier guesses from the active bit and from departures are gone. Amounts are
the events' own. The first bet or raise on third street after the bring-in is a
completion (`completes`, `StudHand.addComplete`). A hand is reconstructed only
when its actions add up exactly to what the Dealer paid out and returned.

**Stacks.** `audit_native_seat_ledger` takes each player's stack as the first
snapshot's funds plus what that snapshot shows them paying (the antes), and
keeps it only if the hand closes for every participant: starting stack, less
their actions, plus what they collected and had returned, must be the funds the
last snapshot shows. It runs for every family whose amounts conserve; a closed
ledger's stacks take precedence over the type-23 roster ledger, which on the
2026-11-20 PLO table never closed.

**Stakes.** The gametype's `ante` is the ante read; on a fixed-limit table `sb`
and `bb` are half the small bet and the small bet, the convention
`SealsWithClubsToFpdb` uses for the room's text histories. The ratios (small
bet 5 x ante, big bet 10 x ante, bring-in 2.5 x ante rounded down) hold on every
level of the 2026-11-20 freeroll. In a tournament half a chip is kept (`sb` 7.5
on a 15/30 level), as the text importer writes it; at a cash table an odd small
bet leaves `sb`/`bb` at 0. Antes without blinds are never a bomb pot outside a
board game.

**Import.** `promote_native_stud_importability` opens a fixed-limit stud hand
to `Hand.py` when every participant has a distinct seat and a proven stack, the
ledger closes, every action has a player, the Dealer announced the start and the
end, a pot was collected and, in a tournament, the tournament is known. On the
2026-11-20 session that is 70 of 73 stud hands; the other three are the hand
the capture opened on, a hand joined after the deal, and the table's last hand,
whose all-in carries an unknown action code (24). Across every local capture,
92 of 100.

## Native draw imports

2-7 Single Draw, 2-7 Triple Draw, Badugi, Badeucy and Badacey can be
imported when the native evidence closes. Type-9 events identify the seat
and distinguish a draw (18) from a stand pat (19). Dealer messages supply
the number of cards drawn. The decoder matches both sources per player and
draw round, and interleaves the decisions with betting actions. It records
observed holdings only. Individual discarded and replacement cards are not
inferred from the draw count.

The importer requires dealer-confirmed hand boundaries, resolved seats and
blinds, a consistent button position, complete draw decisions, and a closed
per-seat ledger and settlement. An unannounced uniform ante can be recovered
from the preceding completed hand's closing balances when the balances and
current settlement agree. Missing baselines, ambiguous button positions,
unknown actions and unexplained money leave the hand in capture-only mode.
The anonymized fixture in `tests/fixtures/swc_native_draw_anonymized.json`
exercises these paths without distributing the raw capture or player names.

## Mixed games, 5-Card Draw and board hybrids

Game-change announcements are bound to each hand. An unrecognized announcement
clears the previous game so that subsequent hands cannot inherit incorrect
rules. Hold'em and Omaha hands use the physical seat array, and are promoted
only after checking the hand boundaries, blinds, button order, board coverage
and per-seat settlement. A spectator can import a public hand without private
cards. The anonymized mixed fixture exercises rotation, split collections and
SQLite duplicate detection. Existing double-board regression tests also cover
text history followed by native board repair.

The 12-Game Mix table in `test4.raw` contains 42 hands with 11 identified game
labels. The 16 unclassified hands belong to two other tables, which never sent
a game-change announcement in this capture. Two of them show six cards per
player alongside a five-card board candidate. This establishes a card shape,
not the high/low rules or the game of the other hands. Unknown games remain
capture-only. The `unannounced_game_evidence` metadata records these counts.

For a shareable aggregate report without player, table or hand identifiers, use

```bash
uv run python -m fpdb_3_legacy.capture.swc_client \
  --game-evidence ~/.fpdb/swc-native-capture/swc-native.raw
```

For a new capture, use `--no-include-outbound` and a new `--archive` path to
avoid recording client-to-server messages or mixing sessions. A complete hand
requires the user to play it in the client. Keep raw archives private.

5-Card Draw uses the single-draw decoding path. Its current test simulates the
wire format using anonymized single-draw evidence. A complete real 5-Card Draw
capture is still needed to verify the room's action codes, draw messages and
stakes. Until then, its protocol compatibility remains unconfirmed.

Drawmaha, Drawmaha 2-7, Sviten Special and Drawmadugi retain seat-labelled action
evidence and possible board blocks for inspection. Board candidates are not
trusted community cards and these variants remain capture-only. To enable them,
collect complete hands with a flop, turn, river, draw decisions and split-pot
settlements for each variant. Confirm the board layout, draw timing and variant
rules, including Sviten's draw procedure, before reconciling and importing both
halves of each pot. The local Drawmaha sample contains no complete board runout.
