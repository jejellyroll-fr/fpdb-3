"""Exclusive publication for local Study JSON stores."""

import errno
import os
from contextlib import contextmanager


@contextmanager
def study_store_lock(path):
    """Fail closed if another process is updating the same store."""
    path.parent.mkdir(parents=True, exist_ok=True)
    lock = path.with_name("." + path.name + ".write-lock")
    fd = os.open(lock, os.O_CREAT | os.O_RDWR | getattr(os, "O_BINARY", 0), 0o600)
    with os.fdopen(fd, "r+b") as stream:
        try:
            if os.name == "nt":
                import msvcrt

                if os.fstat(fd).st_size == 0:
                    stream.write(b"0")
                    stream.flush()
                stream.seek(0)
                msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            if exc.errno in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                raise ValueError("Another instance is updating this Study store. Retry after it finishes.") from None
            raise
        # Closing the descriptor releases the OS lock, including after a crash.
        # Keep the lock file so concurrent processes always lock the same inode.
        yield
