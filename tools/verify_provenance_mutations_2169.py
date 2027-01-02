"""Run synthetic provenance regressions against isolated in-process mutations.

Run with `python -m tools.verify_provenance_mutations_2169`. The pytest
plugin changes functions in the child process only. No source files are edited.
"""

import argparse
import inspect
import os
import subprocess  # nosec B404  # isolated, fixed pytest invocation
import sys
import tempfile
import textwrap
from pathlib import Path

from defusedxml import ElementTree as ET

CASES = {
    "stale-room": "tests/test_stars_room_boundaries_2163.py::test_failed_hand_resets_previous_room_identity",
    "forced-com": "tests/test_provenance_matrix_2169.py::test_parser_order_and_currency_do_not_change_explicit_room",
    "currency-dispatch": "tests/test_provenance_matrix_2169.py::test_parser_order_and_currency_do_not_change_explicit_room",
    "missing-mpl": "tests/test_explicit_stars_headers_2165.py::test_required_room_dispatch[MPLPoker]",
    "missing-suprema": "tests/test_explicit_stars_headers_2165.py::test_required_room_dispatch[SupremaPoker]",
    "sql-forced-com": "tests/test_mpl_suprema_matrix_2165.py::test_explicit_rooms_currency_and_plo5_after_restart[sqlite]",
    "sql-missing-mpl": "tests/test_mpl_suprema_matrix_2165.py::test_explicit_rooms_currency_and_plo5_after_restart[sqlite]",
    "sql-missing-suprema": "tests/test_mpl_suprema_matrix_2165.py::test_explicit_rooms_currency_and_plo5_after_restart[sqlite]",
    "lost-declaration": "tests/test_hand_provenance_2164.py::test_native_declaration_and_conflict",
    "unknown-resolved": "tests/test_provenance_storage_2164.py::test_format_compatibility_is_not_native_proof_or_statistical_evidence",
    "ignored-namespace": "tests/test_admission_provenance_identity.py::test_batch_admission_requires_matching_source_evidence",
    "ignored-source-id": "tests/test_admission_provenance_identity.py::test_different_raw_source_ids_conflict",
    "lossy-player-name": "tests/test_player_identity_length_2166.py::test_names_with_common_stored_prefix_cannot_be_duplicates",
    "truncated-id": "tests/test_atomic_hand_admission_2166.py::test_numeric_storage_refuses_lossy_identifiers",
    "id-only": "tests/test_atomic_hand_admission_2166.py::test_room_and_public_hero_seat_are_part_of_identity",
    "format-only": "tests/test_atomic_hand_admission_2166.py::test_room_and_public_hero_seat_are_part_of_identity",
    "early-tournament": "tests/test_atomic_hand_admission_2166.py::test_conflicting_tournament_does_not_create_tournament_rows",
    "leaked-selection": "tests/test_provenance_matrix_2169.py::test_declared_mixed_file_permutations_and_retry",
}

PROVENANCE_CASES = CASES.copy()
RECOVERY_CASES = {
    "filename-only": "tests/test_import_recovery_preview_2585.py::test_rewrite_never_calls_parser_or_lookup",
    "ignored-source-digest": "tests/test_import_recovery_journal_2585.py::test_exact_bytes_relocation_rewrite_and_missing",
    "ignored-record-boundary": "tests/test_import_recovery_journal_2585.py::test_record_boundary_is_verified_even_when_source_is_unchanged",
    "recovery-namespace": "tests/test_import_recovery_preview_2585.py::test_unproven_or_wrong_identity_is_conflicting[changes0]",
    "writable-snapshot": "tests/test_import_recovery_snapshot_2585.py::test_snapshot_scoped_lookup_and_revision_are_readonly",
}
CASES.update(RECOVERY_CASES)

SQL_MUTANTS = ("sql-forced-com", "sql-missing-mpl", "sql-missing-suprema")
SQL_BACKENDS = ("sqlite", "postgresql", "mariadb", "mysql")


def _sql_node(backend):
    if backend not in SQL_BACKENDS:
        raise ValueError("Unsupported disposable SQL backend")
    return f"tests/test_mpl_suprema_matrix_2165.py::test_explicit_rooms_currency_and_plo5_after_restart[{backend}]"


ALLOWED_NODES = set(CASES.values()) | {_sql_node(backend) for backend in SQL_BACKENDS}


def _replace_function(owner, name, before, after, *, is_property=False):
    original = getattr(owner, name)
    function = original.fget if is_property else original
    source = textwrap.dedent(inspect.getsource(function))
    if source.count(before) != 1:
        raise RuntimeError(f"Mutation anchor changed: {name}")
    namespace = function.__globals__.copy()
    # Only fixed, in-repository function sources and hardcoded mutation anchors are used.
    exec(compile(source.replace(before, after, 1), inspect.getsourcefile(function), "exec"), namespace)  # nosec B102  # nosemgrep  # pylint: disable=exec-used
    replacement = namespace[function.__name__]
    setattr(owner, name, property(replacement) if is_property else replacement)


def _configure_recovery_mutation(mutation):
    if mutation == "filename-only":
        from fpdb_3_legacy import import_recovery_journal

        _replace_function(
            import_recovery_journal, "verify_record",
            "source_digest == record.source_digest and record_digest == record.record_digest",
            "path.name == Path(record.source).name",
        )
    elif mutation in ("ignored-source-digest", "ignored-record-boundary"):
        from fpdb_3_legacy import import_recovery_journal

        before = "source_digest == record.source_digest and record_digest == record.record_digest"
        after = ("record_digest == record.record_digest" if mutation == "ignored-source-digest"
                 else "source_digest == record.source_digest")
        _replace_function(import_recovery_journal, "verify_record", before, after)
    elif mutation == "recovery-namespace":
        from fpdb_3_legacy import import_recovery_preview

        _replace_function(import_recovery_preview, "_valid_state", "state.namespace == record.namespace", "True")
    elif mutation == "writable-snapshot":
        from fpdb_3_legacy import import_recovery_snapshot

        _replace_function(
            import_recovery_snapshot, "recovery_snapshot",
            'connection = sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)\n'
            '    try:\n        connection.execute("PRAGMA query_only=ON")',
            'connection = sqlite3.connect(path.as_uri() + "?mode=rw", uri=True)\n'
            '    try:\n        connection.execute("PRAGMA query_only=OFF")',
        )


def pytest_configure():  # noqa: C901, PLR0912
    """Apply one mutation only when loaded explicitly as a pytest plugin."""
    mutation = os.environ.get("FPDB_2169_MUTANT")
    if not mutation:
        return
    if mutation in RECOVERY_CASES:
        _configure_recovery_mutation(mutation)
        return
    _configure_provenance_mutation(mutation)


def _configure_provenance_mutation(mutation):  # noqa: C901, PLR0912
    from fpdb_3_legacy import hand_admission
    from fpdb_3_legacy.hand_provenance import HandProvenance
    from fpdb_3_legacy.PokerStarsToFpdb import PokerStars

    if mutation == "stale-room":
        _replace_function(
            PokerStars,
            "determineGameType",
            "self.sitename, initial_site_id = self._initial_site_identity",
            "initial_site_id = self.site_id",
        )
    elif mutation in ("forced-com", "sql-forced-com"):
        _replace_function(
            PokerStars,
            "_detectSiteType",
            'if mg["SITE"] == "PokerMaster":',
            'if True:\n        self.sitename = "PokerStars.COM"\n        self.site_id = SITE_POKERSTARS_COM\n        return\n    if mg["SITE"] == "PokerMaster":',
        )
    elif mutation == "currency-dispatch":
        original = PokerStars._detectSiteType

        def detect(self, mg, hand_text, info):
            original(self, mg, hand_text, info)
            if "EUR" in hand_text:
                self.sitename = "PokerStars.FR"
                self.site_id = 5

        PokerStars._detectSiteType = detect
    elif mutation in ("missing-mpl", "missing-suprema", "sql-missing-mpl", "sql-missing-suprema"):
        import fpdb_3_legacy.PokerStarsToFpdb as stars

        original = stars.canonical_stars_room
        removed = "MPLPoker" if mutation in ("missing-mpl", "sql-missing-mpl") else "SupremaPoker"

        def missing_room(name):
            room = original(name)
            return None if room == removed else room

        stars.canonical_stars_room = missing_room
    elif mutation == "lost-declaration":
        _replace_function(
            PokerStars, "_resolve_hand_provenance", "declaration = self.source_declaration", "declaration = None"
        )
    elif mutation == "unknown-resolved":
        _replace_function(
            HandProvenance,
            "resolved",
            "return self.reason == SourceReason.DECLARED and self.kind != SourceKind.UNKNOWN",
            "return True",
            is_property=True,
        )
    elif mutation == "ignored-namespace":
        _replace_function(
            hand_admission,
            "_source_identity",
            "return (decision.room, decision.network, decision.id_namespace, decision.kind, decision.reason,\n"
            "            decision.source_hand_id)",
            "return (decision.room, decision.network, None, decision.kind, decision.reason, decision.source_hand_id)",
        )
    elif mutation == "ignored-source-id":
        _replace_function(hand_admission, "_source_identity", "decision.source_hand_id)", "None)")
    elif mutation == "lossy-player-name":
        _replace_function(
            hand_admission, "_facts",
            'if any(len(player[1] or " ") > PLAYER_NAME_MAX_LENGTH for player in hand.players):\n'
            '        return None\n'
            '    if any(len(str(action[0])) > PLAYER_NAME_MAX_LENGTH\n'
            '           for actions in getattr(hand, "actions", {}).values() for action in actions):',
            "if False:",
        )
    elif mutation == "truncated-id":
        _replace_function(
            hand_admission,
            "legacy_hand_number",
            'if len(value) > 19 or (len(value) > 1 and value.startswith("0")):',
            "if len(value) > 19:",
        )
    elif mutation in ("id-only", "format-only"):
        _replace_function(
            hand_admission,
            "classify_hands",
            "key = (number, hand.siteId, hero_seat(hand) if hand.publicDB else None)",
            "key = (number,)" if mutation == "id-only" else 'key = ("PokerStars",)',
        )
    elif mutation == "early-tournament":
        from fpdb_3_legacy.Importer import Importer

        _replace_function(
            Importer,
            "_import_hh_file",
            "existing = self.database.stored_hand_identities(handlist)",
            'for hand in handlist:\n                    hand.prepInsert(self.database, printtest=self.settings["testData"])\n'
            "                existing = self.database.stored_hand_identities(handlist)",
        )
    elif mutation == "leaked-selection":
        from fpdb_3_legacy.Importer import Importer

        original = Importer.addImportFile

        def add_file(self, *args, **kwargs):
            if kwargs.get("source_declaration") is not None:
                self._mutation_last_declaration = kwargs["source_declaration"]
            else:
                kwargs["source_declaration"] = getattr(self, "_mutation_last_declaration", None)
            return original(self, *args, **kwargs)

        Importer.addImportFile = add_file
    else:
        raise RuntimeError("Unknown provenance mutation")


def _run(nodes, mutation, report):
    env = os.environ.copy()
    env.pop("FPDB_2169_MUTANT", None)
    if mutation:
        env["FPDB_2169_MUTANT"] = mutation
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    command = [
        sys.executable,
        "-m",
        "pytest",
        "-q",
        "-o",
        "addopts=",
        "-p",
        "no:cacheprovider",
        "-p",
        "tools.verify_provenance_mutations_2169",
        "--junitxml",
        str(report),
        *nodes,
    ]
    # The executable and pytest node IDs come from this module and the fixed CASES table.
    if any(node not in ALLOWED_NODES for node in nodes):
        raise ValueError("Unknown test node")
    process = subprocess.run(command, env=env, capture_output=True, text=True, check=False)  # nosec B603  # nosemgrep
    if not report.exists():
        return "invalid", "pytest did not produce a report"
    root = ET.parse(report).getroot()
    cases = list(root.iter("testcase"))
    failures = [case for case in cases if case.find("failure") is not None]
    errors = [case for case in cases if case.find("error") is not None or case.find("skipped") is not None]
    if errors or not cases:
        return "invalid", "test errors or skipped cases"
    if process.returncode == 0 and not failures:
        return "passed", ""
    if process.returncode == 1 and failures:
        return "killed", failures[0].get("name", "")
    return "invalid", f"pytest exit {process.returncode}"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--only", action="append", choices=CASES, default=[])
    parser.add_argument("--group", choices=("provenance", "recovery"), default="provenance")
    parser.add_argument("--sql-backend", choices=SQL_BACKENDS,
                        help="Run the explicit-room SQL mutants on one disposable backend")
    args = parser.parse_args()
    selected = args.only or list(PROVENANCE_CASES if args.group == "provenance" else RECOVERY_CASES)
    if args.sql_backend:
        if args.group != "provenance" or any(name not in SQL_MUTANTS for name in args.only):
            parser.error("--sql-backend only supports the explicit-room SQL mutants")
        selected = args.only or list(SQL_MUTANTS)
        CASES.update(dict.fromkeys(SQL_MUTANTS, _sql_node(args.sql_backend)))
        # Pytest collects the requested backend only. Server startup remains
        # confined to the existing disposable test fixture.
        os.environ["FPDB_ADMISSION_ENGINES"] = "" if args.sql_backend == "sqlite" else args.sql_backend
    with tempfile.TemporaryDirectory(prefix="fpdb-provenance-mutations-") as directory:
        root = Path(directory)
        baseline, reason = _run([CASES[name] for name in selected], None, root / "baseline.xml")
        print(f"baseline: {baseline} {reason}")
        if baseline != "passed":
            return 1
        success = True
        for name in selected:
            verdict, reason = _run([CASES[name]], name, root / f"{name}.xml")
            print(f"{name}: {verdict} {reason}")
            success &= verdict == "killed"
        return 0 if success else 1


if __name__ == "__main__":
    raise SystemExit(main())
