"""Detached import cleanup accepts a missing lock lease."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from fpdb_3_legacy.GuiAutoImport import GuiAutoImport
from fpdb_3_legacy.GuiBulkImport import GuiBulkImport
from fpdb_3_legacy.interlocks import ImportLockLease


@pytest.mark.parametrize("with_lease", [False, True])
@pytest.mark.parametrize("widget", [GuiAutoImport, GuiBulkImport])
def test_detached_cleanup_releases_only_an_existing_lease(widget, with_lease):
    lock = Mock()
    lease = ImportLockLease(lock) if with_lease else None
    importer = Mock()
    tab = SimpleNamespace(importer=importer, _auto_lease=lease, _bulk_lease=lease, pipe_to_hud=None)

    cleanup = widget._detached_cleanup(tab)
    cleanup()
    cleanup()

    assert importer.close.call_count == 2
    assert lock.release.call_count == int(with_lease)
