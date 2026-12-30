# Study Explorer assembled acceptance

## Evidence and scope

The [offscreen manifest](study-1731/offscreen.json) records the source revision
`a473c3c4feba76f2866b93be6dc25575d4fb58e6`, OS, Qt, style theme, locale, font,
DPR, requested and actual client geometry. The host uses a disposable database
populated with synthetic fixtures and the application’s actual tab methods.
Representative screenshots use the same synthetic profile.

![Light theme, French](study-1731/light-fr.png)
![Dark theme, English](study-1731/dark-en.png)

| Coverage | Result |
| --- | --- |
| macOS, Qt offscreen, eight logical client sizes | Navigation and resize round trips passed |
| macOS, Qt offscreen, 100/125/150/200% Qt scale factors | 4 theme/locale cases passed per factor |
| MTT, shared Omaha, PLO5 and 15-panel river | Assembled variant tests passed |
| Guided return, source hands and keyboard activation | Passed in the tabbed test host |
| Clipped action, lost selection, stale theme | Negative controls detected each fault |
| Native macOS, Windows and Linux scaling and window managers | Pending |
| Native Windows Snap | Pending, requires separate native evidence |

Qt scale factors emulate scaling inside the offscreen platform. The scale matrix
uses the theme/locale test at 1024×768. It does not establish native OS scaling,
Snap behavior, or every size/scale combination. Native window managers may
allocate a different client size. Such cases are skipped with the actual size.
Additional states and full-size/compact side-by-side evidence remain to be
certified before closing #1731.

## Reproduce

With the project's Qt test dependencies installed, run

```sh
QT_QPA_PLATFORM=offscreen python -m pytest -q -o addopts= --disable-warnings tests/qt/test_study_assembled_acceptance.py
python -m ruff check tests/qt/test_study_assembled_acceptance.py
```

The full suite returned 20 passed. For each of `1`, `1.25`, `1.5` and `2`, run

```sh
QT_QPA_PLATFORM=offscreen QT_SCALE_FACTOR=1 \
FPDB_STUDY_QA_CAPTURE=/tmp/study-qa/scale-1 \
FPDB_STUDY_QA_REVISION=$(git rev-parse HEAD) \
python -m pytest -q -o addopts= --disable-warnings tests/qt/test_study_assembled_acceptance.py -k test_study_theme_and_language_in_host
```

Adjust both scale values for each run. Each returned 4 passed and 16 deselected.
The recorded runs had no failures or skips.
