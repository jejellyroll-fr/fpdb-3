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

## Fractional-scale negative control

The [new offscreen manifest](study-1731/offscreen-scale-20270101.json) records
128 geometry, theme and language cases on macOS ARM64, Qt 6.11.1. The tested
revision is `89a51495a8ccfb1b9dd3d885adda72ce658cf514`. All requested client
sizes matched the measured sizes at Qt scale factors 1, 1.25, 1.5 and 2.
Each scale passed all 52 assembled and state tests without skips.

The previous stale-theme control sampled the corner of a populated list.
At fractional scaling that pixel could fall on an alternate row, hiding the
deliberately stale background. The control now filters to one visible study
and samples the unoccupied viewport below it. The negative control detects
the stale background at all four scales.

```sh
for scale in 1 1.25 1.5 2; do
  QT_QPA_PLATFORM=offscreen QT_SCALE_FACTOR=$scale \
  FPDB_STUDY_QA_CAPTURE=/tmp/study-qa/scale-$scale \
  FPDB_STUDY_QA_REVISION=$(git rev-parse HEAD) \
  python -m pytest -q -o addopts= --disable-warnings \
    tests/qt/test_study_assembled_acceptance.py \
    tests/qt/test_study_states_acceptance_1731.py
done
python tools/merge_study_qa.py /tmp/study-qa /tmp/study-qa.json
```

These are offscreen Qt scale factors. Native OS display scaling and Windows
Snap still require separate evidence.
