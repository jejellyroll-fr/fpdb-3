"""Read-only, bounded verification of Phenom identity backfills."""

import os
import tempfile
from pathlib import Path

import pytest

from fpdb_3_legacy.external_identity_migration import audit_phenom_cash_batch, backfill_phenom_cash_batch
from fpdb_3_legacy.external_identity_store import ExternalIdentity, ExternalIdentityStore
from tests.test_external_identity_store_1613 import ENGINES, connection_for
from tests.test_phenom_identity_migration_1613 import seed


@pytest.mark.parametrize("backend", ENGINES)
def test_audit_checks_committed_rows_without_writing(backend):
    with tempfile.TemporaryDirectory(prefix="fpdb-id-", dir="/tmp" if os.name == "posix" else None) as temporary, \
            connection_for(backend, Path(temporary)) as (connection, _):
        seed(connection, backend)
        store = ExternalIdentityStore(connection, backend)
        args = dict(site_id=1, public_db=True)
        initial = audit_phenom_cash_batch(store, after_id=0, limit=1, **args)
        assert (initial.last_hand_id, initial.checked, initial.issues, initial.done) == (
            1, 1, ((1, "missing_mapping"),), False
        )
        store.bind(ExternalIdentity("hand", 1, "phenom-hex12", "0000000000ab", hero_seat=2), 1)
        backfill_phenom_cash_batch(store, after_id=1, limit=1, **args)
        connection.commit()
        readonly = ExternalIdentityStore(connection, backend, read_only=True)
        first = audit_phenom_cash_batch(readonly, after_id=0, limit=2, **args)
        assert (first.last_hand_id, first.checked, first.derived, first.observed, first.issues, first.done) == (
            2, 2, 1, 1, (), False
        )
        last = audit_phenom_cash_batch(readonly, after_id=2, limit=2, **args)
        assert (last.last_hand_id, last.checked, last.issues, last.done) == (6, 1, ((6, "invalid_legacy_id"),), True)
        assert len(store.for_owner("hand", 1)) == len(store.for_owner("hand", 2)) == 1


def test_audit_reports_wrong_owner_and_invalid_seat(tmp_path):
    with connection_for("sqlite", tmp_path) as (connection, _):
        seed(connection, "sqlite")
        store = ExternalIdentityStore(connection, "sqlite")
        store.bind(ExternalIdentity("hand", 1, "phenom-hex12", "0000000000ab", hero_seat=2), 2)
        connection.execute("UPDATE Hands SET heroSeat=NULL WHERE id=2")
        connection.commit()
        audit = audit_phenom_cash_batch(store, site_id=1, after_id=0, limit=10, public_db=True)
        assert audit.issues == ((1, "wrong_owner"), (2, "invalid_hero_seat"), (6, "invalid_legacy_id"))
        assert audit.derived == audit.observed == 0
        assert store.lookup(ExternalIdentity("hand", 1, "phenom-hex12", "0000000000ab", hero_seat=2)) == 2


def test_audit_reports_corrupted_source_without_exposing_token(tmp_path):
    with connection_for("sqlite", tmp_path) as (connection, _):
        seed(connection, "sqlite")
        store = ExternalIdentityStore(connection, "sqlite")
        backfill_phenom_cash_batch(store, site_id=1, after_id=0, limit=1, public_db=True)
        connection.execute("UPDATE HandExternalIds SET sourceToken=? WHERE handId=1", (b"corrupted",))
        connection.commit()
        audit = audit_phenom_cash_batch(store, site_id=1, after_id=0, limit=1, public_db=True)
        assert audit.issues == ((1, "source_conflict"),)
        assert "corrupted" not in repr(audit)


def test_audit_ignores_unrelated_malformed_identity_for_same_owner(tmp_path):
    with connection_for("sqlite", tmp_path) as (connection, _):
        seed(connection, "sqlite")
        store = ExternalIdentityStore(connection, "sqlite")
        backfill_phenom_cash_batch(store, site_id=1, after_id=0, limit=1, public_db=True)
        store.bind(ExternalIdentity("hand", 1, "other-format", "other"), 1)
        connection.execute("UPDATE HandExternalIds SET sourceToken=? WHERE formatKey=?",
                           (b"\xff", b"other-format"))
        connection.commit()
        audit = audit_phenom_cash_batch(store, site_id=1, after_id=0, limit=1, public_db=True)
        assert (audit.derived, audit.observed, audit.issues) == (1, 0, ())


def test_audit_rejects_invalid_provenance(tmp_path):
    with connection_for("sqlite", tmp_path) as (connection, _):
        seed(connection, "sqlite")
        store = ExternalIdentityStore(connection, "sqlite")
        backfill_phenom_cash_batch(store, site_id=1, after_id=0, limit=1, public_db=True)
        connection.execute("UPDATE HandExternalIds SET sourceDerived=2 WHERE handId=1")
        connection.commit()
        audit = audit_phenom_cash_batch(store, site_id=1, after_id=0, limit=1, public_db=True)
        assert audit.issues == ((1, "source_conflict"),)
