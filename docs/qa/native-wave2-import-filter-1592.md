# Winamax positioning sidecar exclusion

## Root cause and reproduction

The positioning sidecar was accepted as an import candidate and could reach site detection and failure caching. A temporary directory with a valid history and the sidecar reproduces the selection error.

## Changes and regression coverage

Exclude the exact basename case-insensitively at discovery and direct selection. The new tests cover nested paths, mixed case, repeated monitoring, a changed sidecar and legitimate `.dat` histories. The ignored file is left in place.

## Validation and limitations

The focused importer and SQLite history suites passed 40 tests on macOS with Python 3.11. Applicable platform checks remain subject to CI. No user database or PT4 data was used.

## Compatibility and credits

The change is limited to file discovery and leaves Wave 1 parsing unchanged. [bagage](https://github.com/bagage) identified the filename in [PokeitCo/fpdb-chaz#24](https://github.com/PokeitCo/fpdb-chaz/pull/24). Exact case-insensitive matching and monitoring tests were developed for fpdb-3.

Related issue [#1592](https://github.com/jejellyroll-fr/fpdb-3/issues/1592).
