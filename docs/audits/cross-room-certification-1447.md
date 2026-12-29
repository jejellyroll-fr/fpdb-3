# Cross-room certification checkpoint

The [independent 16-case audit](https://github.com/jejellyroll-fr/fpdb-3/issues/1447#issuecomment-8145343561)
was rerun on clean development revision `0c6cb7b2d8cbb3c443e6d2bbb67482d18f6e70f5`
using temporary SQLite databases. The extracted Python file has SHA-256
`3547a9de552d0f7ef2014f3e18baaf418c654bfbdcfa08149cd062735f9e6410`.

| Probe | Result |
| --- | --- |
| WPN stored amounts, reports and restored hand | 3 passed |
| iPoker stored amounts, reports and restored hand, both XML orders | 6 passed |
| WPN dead small blind | 1 passed |
| PokerStars timestamp controls | 5 passed |
| Installed evaluator 2-7 alias comparison | 1 failed |

The local run used macOS arm64, CPython 3.13.13 and the installed
`pypoker-eval` 1.3.6 binding. The loaded `pypokereval.so` SHA-256 was
`d934ea1192bad7189e82dadcb2fff582dbdc0bfadf8a858d41192b5f8bd31b8f`.
The lockfile pins `e2ac55be773486728185649839ade7d296b48d24`.
The installed binary's build provenance was not independently verified.

The alias probe returned `[[1], [0]]` for `lowball27` and
`27_triple_draw` respectively, against the expected `[[0], [0]]`.
The upstream candidate and its release requirements remain tracked in
[#1753](https://github.com/jejellyroll-fr/fpdb-3/issues/1753) and
[upstream #796](https://github.com/jejellyroll-fr/poker-eval/issues/796).
No dependency change or historical data repair was made.

To reproduce, extract the Python block from the linked comment into a file
outside the checkout and run from the repository root.

```sh
python -m pytest -q -o addopts= /path/to/test_fpdb3_audit_45369f103.py
```

These probes do not certify every room, database backend, HUD view or cache
rebuild. Keep #1447 open until its broader acceptance criteria are met.
