# Native equity engine

fpdb uses `pypoker-eval` through `fpdb_3_legacy/equity.py`. The application
installs the pinned `v1.3.6` native dependency by default (`pyproject.toml`). It still starts when
the extension cannot be loaded; equity and all-in EV are then skipped and the
rest of the application remains usable.

The prebuilt platform bundles include the backend. A source installation needs
the compiler and CMake toolchain described below when a compatible wheel is not
available.

## Local Python 3.13 build

With a checkout of the `poker-eval` repository at
`~/src/poker-eval`:

```bash
brew install cmake
cmake -S ~/src/poker-eval \
  -B ~/src/poker-eval/build \
  -DCMAKE_POSITION_INDEPENDENT_CODE=ON -DCMAKE_BUILD_TYPE=Release
cmake --build ~/src/poker-eval/build -j4
cd ~/src/fpdb-3
uv pip install --python .venv/bin/python setuptools
uv pip install --python .venv/bin/python --no-build-isolation \
  ~/src/poker-eval
```

Verify the native backend with:

```bash
.venv/bin/pytest -q tests/test_equity.py
```

Community-card streets shorter than five cards are padded with explicit
`__` placeholders. This is required by poker-eval: a three-card board without
placeholders is treated as final rather than as a flop awaiting turn/river.

## Omaha high hand evaluation: what the binding does (#1059)

Measured on the pinned `pypoker-eval` 1.3.6 wheel (Python 3.13, macOS arm64).
The postflop hand state (`docs/hand-state.md`) relies on these facts, and
`tests/test_hand_state_omaha.py::TestEvaluatorContract` keeps them checked.
The section "Changes in 1.3.6" below records what the engine stopped and
started doing between 1.3.3 and this pin.

* **`eval_hand(side, hole, board)` with the hole cards and the board passed
  apart applies Omaha's rule**: exactly two hole cards and exactly three board
  cards (`OmahaHiLow8_Best` in the binding). `Ah Kd Qc Js` on
  `2h 5h 8h 9h Ts` is a queen-high straight, not a flush; the same nine cards
  passed together as one hand are read as Hold'em and make the flush. Through
  the Python wrapper this is `best_hand("hi", hole, board)` /
  `best_hand_value("hi", hole, board)`.
* It accepts **4 to 6 hole cards** and **3 to 5 board cards** in Omaha.
  `side` is the *side of the pot*, not the game: `"hi"` or `"low"`, and
  anything else is refused (see below). `"low"` is the eight-or-better low.
* **It reports bad input by raising.** `eval_hand` checks the `side`, the hole
  and board counts and the cards themselves, and refuses with a `ValueError`
  (`side must be 'hi' or 'low'`, `wrong number of board cards`, `too many hole
  cards`, `a card is both in the hole and on the board`, `hand contains the same
  card more than once`, `card "__" is a placeholder`). This is the validation
  poker-eval #618 asked for, released in 1.3.5. Callers must still validate
  first: the hand state does, and so does the stove, which stores a hand it
  cannot evaluate instead of failing the whole import.
* **Cost**: about 0.5 µs per call for 4 hole cards on a flop, 0.7 µs on a
  river, and 1.9 µs for 6 hole cards on a river. `evaln` on five cards is about
  0.3 µs.
* **The typed Omaha features** (`pe_hand_features.h`: made hand, pair detail,
  flush/straight draws, wraps, redraws, nut flag, blockers for 4 to 6 hole
  cards) are **exposed in Python since 1.3.5**: `hand_features_version()` (1
  today), `hand_features_board(board)`, `hand_features(board, hand)` and
  `hand_features_batch(board, hands)`, returning every `pe_hand_features_t`
  field. The flags come back as `0`/`1` integers, not booleans, and the two
  per-suit fields (`suit_count`, `nut_flush_card`) come back in the C layer's
  suit order `c, d, h, s`, not the `h, d, c, s` of `card2string` — a trap the
  adapter decodes and `docs/hand-state.md#the-suit-order-the-engine-does-not-translate`
  works through. `hand_state_native.py` reads this API as typed records, and
  `hand_state_omaha.py` -- the Omaha classifier -- now *reads* it for the made
  hand, its value, the straight draws, `combo_draw`, `redraw` and three of the
  four blockers instead of deriving them again. Four things stay fpdb's, each
  for a reason the engine's answer cannot meet (the per-suit flush-draw bits,
  `backdoor_straight_draw`, `overcard_blocker`, and the pair detail);
  `docs/hand-state.md#where-fpdb-differs-from-the-native-features` says why, and
  `tests/test_hand_state_native.py` asserts, field by field, that the two agree
  and lists the places where they legitimately do not.
  `tests/test_poker_eval_capability.py` pins the version and the shape of this
  API, so the day the pin moves the suite says what the engine can do.
* **`best_hand`/`best_hand_value` with an empty board** evaluate Hold'em: any
  five of the seven cards. That is how `hand_state.py` reads a made hand, and
  why it passes `"hi"` -- the side of the pot, since 1.3.6 no longer accepts a
  game name there.
* `poker_eval(game=...)` takes `omaha` and `omaha8` with four- to six-card
  pockets. The names `omaha5`, `omaha6`, `omaha5_8`, `shortdeck` and
  `courchevel` are refused with a `RuntimeError` listing the valid games.
  fpdb's five- and six-card categories reach it as `omaha` / `omaha8`
  through `Card.games`.

## Changes in 1.3.6, and what the upgrade touched

`pypoker-eval` 1.3.6 carries the stud and draw all-in support (poker-eval #534),
the `BadugiHandVal_toString_n` fix (#600) and the typed Omaha features with the
`eval_hand` validation (#618, #619). Two of those are visible to fpdb without a
line of new code, and two cost a change:

* **`side` is the side of the pot.** `hand_state.py` used to pass its game name
  there (`best_hand("holdem", cards)`), which 1.3.3 accepted because it ignored
  the argument and 1.3.6 refuses with `side must be 'hi' or 'low', got
  'holdem'`. It passes `"hi"` now, as `hand_state_omaha.py` always did. The
  evaluation is the same one: with an empty board the binding reads any five of
  the cards, which is exactly the Hold'em made hand it was asked for.
* **A holding that repeats a card is refused.** `assembleHandsStove` now checks
  the cards are distinct before calling the engine and stores the hand without
  an evaluation when they are not -- a history that deals one card twice, or a
  hole card that is also on the board, exists in the wild (three of the analytics
  golden fixtures are written that way), and 1.3.3 answered those with a value
  that looked like a hand. Failing the whole file over one such hand would be
  worse than storing none of its showdown values.
* Nothing else moved: the equity sampling (`poker_eval`, `calculate_equity`) and
  the stud and draw paths call the engine exactly as before, and their suites
  pass unchanged on the new pin.

`tests/test_poker_eval_capability.py` fails, rather than the application, the
day the pinned version stops exporting `hand_features_version()` with version 1
or the typed-feature dict loses a field: the features are what #1059 needs, and
a pin that silently drops them would leave the application guessing.
