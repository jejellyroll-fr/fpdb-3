# Study Explorer native macOS evidence

The [manifest](manifest.json) records the theme and locale captures at
source revision `d585fc66a714c941ef44cc431ef2fa7b711b3322`. The
[synthetic capture](dark-en.png) contains only the test window. This run used
Qt Cocoa on macOS ARM64, Qt 6.12.1, and a Retina display at DPR 2.

The assembled and state suites returned 14 passed and 6 skipped. The window
manager limited client height to 827 logical pixels on a 1512×859 available
screen. Requested sizes and actual allocations for skipped navigation cases
were 2048×1152 → 1512×827, 1920×1080 → 1512×827,
1440×900 → 1440×827, 960×1040 → 960×827, 768×900 → 768×827,
and 705×920 → 705×827. These cases remain pending on a larger screen.

```sh
QT_QPA_PLATFORM=cocoa FPDB_STUDY_QA_CAPTURE=/tmp/study-cocoa \
FPDB_STUDY_QA_REVISION=$(git rev-parse HEAD) \
python -m pytest -q -rs -o addopts= --disable-warnings \
  tests/qt/test_study_assembled_acceptance.py tests/qt/test_study_states_acceptance_1731.py
```

Only the native DPR 2 display was tested. Windows, Linux, other native
scales and Windows Snap remain pending. The separate offscreen matrix
does not establish native scaling.
