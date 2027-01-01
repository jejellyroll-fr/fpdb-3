# Study Explorer assembled acceptance

## Evidence and scope

The [offscreen manifest](study-1731/offscreen.json) records source revision
`11073af5f9b52637bedf728175e5ebb0875452ad`, OS, Qt, style theme, locale, font,
DPR, requested and actual client geometry. The host uses a disposable database
populated with synthetic fixtures and the application’s actual tab methods.
Representative screenshots use the same synthetic profile.

| Compact | Full size |
| --- | --- |
| ![Light French, compact](study-1731/light_blue-fr_FR-1024x768.png) | ![Light French, full size](study-1731/light_blue-fr_FR-1920x1080.png) |
| ![Dark English, compact](study-1731/dark_teal-en-1024x768.png) | ![Dark English, full size](study-1731/dark_teal-en-1920x1080.png) |

| Coverage | Result |
| --- | --- |
| macOS, Qt offscreen, eight logical client sizes | Navigation and resize round trips passed |
| macOS, Qt offscreen, 100/125/150/200% Qt scale factors | 32 size/theme/locale cases passed per factor |
| MTT, shared Omaha, PLO5 and 15-panel river | Assembled variant tests passed |
| Guided return, source hands and keyboard activation | Passed in the tabbed test host |
| Clipped action, lost selection, stale view theme | Negative controls detected each fault |
| Native macOS, Windows and Linux scaling and window managers | Pending |
| Native Windows Snap | Pending, requires separate native evidence |

Qt scale factors emulate scaling inside the offscreen platform. Native OS
scaling and Snap behavior remain unverified. Native window managers may allocate
a different client size. Such cases are skipped with the actual size.
Additional empty, loading, low-sample, unavailable and long-text states are
covered separately by the Study Explorer state tests.

## Reproduce

With the project’s Qt test dependencies installed, run

```sh
QT_QPA_PLATFORM=offscreen python -m pytest -q -o addopts= --disable-warnings tests/qt/test_study_assembled_acceptance.py
python -m ruff check tests/qt/test_study_assembled_acceptance.py tools/merge_study_qa.py
```

The full suite returned 48 passed. From the repository root, capture each scale
with the following commands

```sh
for scale in 1 1.25 1.5 2; do
  QT_QPA_PLATFORM=offscreen QT_SCALE_FACTOR=$scale \
  FPDB_STUDY_QA_CAPTURE=/tmp/study-qa/scale-$scale \
  FPDB_STUDY_QA_REVISION=$(git rev-parse HEAD) \
  python -m pytest -q -o addopts= --disable-warnings tests/qt/test_study_assembled_acceptance.py -k test_study_theme_and_language_in_host
done
python tools/merge_study_qa.py /tmp/study-qa docs/audits/study-1731/offscreen.json
```

Each scale returned 32 passed and 16 deselected. The recorded runs had no
failures or skips. Set `FPDB_STUDY_QA_SCREENSHOTS=1` to also capture the compact
and full-size screenshots.

## Fractional-scale evidence

The [scale manifest](study-1731/offscreen-scale-20270101.json) records 128
geometry cases and per-node pytest outcomes for each of four runs. The source
revision was `7bc238fcc0e12dcd6afa21acd3faf4f0c36c8fda`. Each run passed
52 tests with zero failures or skips. This includes the clipping, lost-selection
and stale-theme controls. The earlier 32 passed and 16 deselected came from
selecting only the 32 theme/language/size cases in the earlier assembled
suite. The current run includes the additional assembled controls and three
state tests.

The tests set the Qt default locale to en_US or fr_FR for each language case
and restore it afterward. The primary action checks its accessible label,
keyboard traversal and focus. The unavailable-panel test checks the disabled
reason and prevents selection. These checks do not certify a native screen
reader.

### Platform coverage

Each cell covers the indicated theme and language combination. Offscreen
means Qt scale factors were exercised on macOS ARM64. Native operating-system
scaling and window management remain pending on all platforms, including
Windows Snap. No theme/language combination was excluded from the offscreen
runs. Native combinations are unverified.

| Platform | Scale | Light EN | Light FR | Dark EN | Dark FR |
| --- | --- | --- | --- | --- | --- |
| macOS | 100% | Offscreen | Offscreen | Offscreen | Offscreen |
| macOS | 125% | Offscreen | Offscreen | Offscreen | Offscreen |
| macOS | 150% | Offscreen | Offscreen | Offscreen | Offscreen |
| macOS | 200% | Offscreen | Offscreen | Offscreen | Offscreen |
| Windows | 100% | Pending | Pending | Pending | Pending |
| Windows | 125% | Pending | Pending | Pending | Pending |
| Windows | 150% | Pending | Pending | Pending | Pending |
| Windows | 200% | Pending | Pending | Pending | Pending |
| Linux | 100% | Pending | Pending | Pending | Pending |
| Linux | 125% | Pending | Pending | Pending | Pending |
| Linux | 150% | Pending | Pending | Pending | Pending |
| Linux | 200% | Pending | Pending | Pending | Pending |

### Reproduce the scale manifest

From the repository root, with the Qt test dependencies installed and a fresh
capture directory, run

```sh
for scale in 1 1.25 1.5 2; do
  QT_QPA_PLATFORM=offscreen QT_SCALE_FACTOR=$scale \
  FPDB_STUDY_QA_EXPECT_PLATFORM=offscreen \
  FPDB_STUDY_QA_CAPTURE=/tmp/study-qa/scale-$scale \
  FPDB_STUDY_QA_RESULTS=/tmp/study-qa/scale-$scale/pytest-results.json \
  FPDB_STUDY_QA_REVISION=$(git rev-parse HEAD) \
  python -m pytest -p tools.study_qa_report -q -o addopts= --disable-warnings \
    tests/qt/test_study_assembled_acceptance.py \
    tests/qt/test_study_states_acceptance_1731.py || exit 1
done
python tools/merge_study_qa.py /tmp/study-qa docs/audits/study-1731/offscreen-scale-20270101.json
```

Set `FPDB_STUDY_QA_SCREENSHOTS=1` to capture representative screenshots.
The pytest report records each node outcome and any skip reason. The manifest
revision identifies the tested source, before the evidence commit.
