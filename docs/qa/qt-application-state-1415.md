# Qt application state restoration (#1415)

## Restoration behavior

`tests/helpers/qt_application_state.py` checks a saved style wrapper with
`shiboken6.isValid()` before giving it back to `QApplication`. If Qt has deleted
a built-in style, the guard recreates it with the `QStyleFactory` key captured
before the test. An invalid custom or proxy style has no generic safe factory;
normal teardown raises a clear `RuntimeError`. If the test body already raised,
that exception remains primary and the restoration failure is added as a note.

The guard also restores the stylesheet, palette, font and the three fpdb theme
properties. It remembers which dynamic properties existed, so originally absent
properties are removed on exit. Nested scopes each restore their own snapshot.

## Focused evidence

Environment: Python 3.12.14, PySide6/Qt 6.11.1 and qt-material 2.14.

```text
rtk uv run pytest -m qt tests/test_qt_application_state.py -q
6 passed
```

The tests cover factory-style replacement, spacing behavior, palette/font and
property restoration, originally absent properties, nested scopes, exceptions,
and an invalid original proxy style.

## Report-suite status on the #1418 branch

The report matrix and research contrast suite were run alone and together in
both orders, with this guard cherry-picked onto
`codex/issue-1413-report-spacing`.

| Run | Result |
| --- | ---: |
| Report matrix alone | 81 passed, 21 failed |
| Research contrast alone | 4 passed, 2 failed |
| Matrix then contrast | 85 passed, 23 failed |
| Contrast then matrix | 85 passed, 23 failed |

The exact 21 matrix failures and two contrast failures also reproduced on the
same #1418 branch without this guard. The isolated failures include ring player
stats reporting a 0 px gap instead of 4 px and dark teal/light blue contrast
cases reporting labels that were not painted. Those failures remain for the
report-spacing and visual QA work; this change does not weaken the assertions.

The invalid-wrapper behavior was exercised explicitly under the locked
PySide6 6.11.1 runtime. The reported PySide6 Essentials 6.12.1 / qt-material
2.17 combination was not installed or tested here. No dependency change is
proposed from the locked-environment evidence.
