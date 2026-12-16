# Native equity engine

fpdb uses `pypoker-eval` through `fpdb_3_legacy/equity.py`. The application
installs the pinned `v1.3.3` native dependency by default (`pyproject.toml`). It still starts when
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

Measured on the pinned `pypoker-eval` 1.3.3 wheel (Python 3.13, macOS arm64).
The postflop hand state (`docs/hand-state.md`) relies on these facts, and
`tests/test_hand_state_omaha.py::TestEvaluatorContract` keeps them checked.

* **`eval_hand(side, hole, board)` with the hole cards and the board passed
  apart applies Omaha's rule**: exactly two hole cards and exactly three board
  cards (`OmahaHiLow8_Best` in the binding). `Ah Kd Qc Js` on
  `2h 5h 8h 9h Ts` is a queen-high straight, not a flush; the same nine cards
  passed together as one hand are read as Hold'em and make the flush. Through
  the Python wrapper this is `best_hand("hi", hole, board)` /
  `best_hand_value("hi", hole, board)`.
* It accepts **4 to 6 hole cards** and **3 to 5 board cards**. Any `side`
  other than `"low"` is the high hand; `"low"` is the eight-or-better low.
* **It never reports bad input.** The binding ignores `OmahaHiLow8_Best`'s
  error code, so two, three or seven hole cards, a board of two or six cards,
  a hole card that is also on the board, the same card twice, or a `__`
  placeholder in the hole all come back as `[0, ['Nothing']]`, a value that
  looks like a hand. A `__` on the board is silently dropped: a padded turn
  is evaluated as a flop. Callers must validate first. The hand state does,
  and refuses an empty answer.
* **Cost**: about 0.65 µs per call for 4 hole cards on a flop, 1.1 µs on a
  river, and 2 µs for 6 hole cards on a river. `evaln` on five cards is about
  0.3 µs.
* **The typed Omaha features** (`pe_hand_features.h`: made hand, pair detail,
  flush/straight draws, wraps, redraws, nut flag, blockers for 4 to 6 hole
  cards) have been in the C library since poker-eval v1.3.0, but **the Python
  binding does not expose them**, neither in v1.3.3 nor at the current
  upstream head. Exposing them, and making `eval_hand` raise on bad input,
  is jejellyroll-fr/poker-eval#618. Until then fpdb derives the features in
  Python (`hand_state_omaha.py`) with the definitions of the v1.3.3
  `hand_features.c`. `docs/hand-state.md` lists where fpdb's vocabulary
  differs, which is what a switch to the native call would have to map.
* `poker_eval(game=...)` takes `omaha` and `omaha8` with four- to six-card
  pockets. The names `omaha5`, `omaha6`, `omaha5_8`, `shortdeck` and
  `courchevel` are refused with a `RuntimeError` listing the valid games.
  fpdb's five- and six-card categories reach it as `omaha` / `omaha8`
  through `Card.games`.
