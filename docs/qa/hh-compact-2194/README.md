# Compact hand history review

The four macOS screenshots show a synthetic HORSE hand on the native Qt
Cocoa backend. The desktop reported 1512 × 859 available points and a
device pixel ratio of 2. The preview and comparison use a 1000 × 650 dialog,
and the compact and export views use 640 × 560.

The focused Qt tests cover keyboard access, English and French catalogs,
light and dark palettes, preview reuse, concealment, rejected input and
export restrictions. The native acceptance workflow runs the tests with
Cocoa, Windows and XCB (under Xvfb on Linux). Hosted runner results are
available in the pull request checks. Physical desktop certification remains
separate from hosted runner testing.
