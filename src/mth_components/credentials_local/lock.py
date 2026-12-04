"""Cross-process advisory writer lock for the credentials document.

The pinned provider wraps every mutation of ``.credentials.yaml`` in
``withFileLock``: read-modify-write under an exclusive lock, with a wait sized
for the slowest holder it can meet (an owner refreshing an expired token across
a network round trip). This is the portable equivalent — an advisory lock on a
sibling ``.lock`` file, taken by every writer of the document. Refs and records
share one file, so they share one lock.
"""

from __future__ import annotations

import importlib
import os
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

LOCK_SUFFIX = ".lock"
DEFAULT_WAIT_S = 30.0
_RETRY_S = 0.01


def _locked_path(path: Path) -> Path:
    return path.with_name(path.name + LOCK_SUFFIX)


def _acquire(descriptor: int) -> bool:
    if os.name == "nt":
        msvcrt = importlib.import_module("msvcrt")
        os.lseek(descriptor, 0, os.SEEK_SET)
        try:
            msvcrt.locking(descriptor, msvcrt.LK_NBLCK, 1)
        except OSError:
            return False
        return True
    fcntl = importlib.import_module("fcntl")
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return False
    return True


def _release(descriptor: int) -> None:
    if os.name == "nt":
        msvcrt = importlib.import_module("msvcrt")
        os.lseek(descriptor, 0, os.SEEK_SET)
        msvcrt.locking(descriptor, msvcrt.LK_UNLCK, 1)
    else:
        fcntl = importlib.import_module("fcntl")
        fcntl.flock(descriptor, fcntl.LOCK_UN)


@contextmanager
def document_lock(path: Path, wait_s: float = DEFAULT_WAIT_S) -> Iterator[None]:
    """Hold the exclusive document lock while the caller edits *path*."""
    lock_path = _locked_path(path)
    lock_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    descriptor = os.open(lock_path, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        if os.name == "nt":
            # msvcrt.locking locks byte ranges; the file must have a byte.
            os.ftruncate(descriptor, 1)
        deadline = time.monotonic() + wait_s
        while not _acquire(descriptor):
            if time.monotonic() >= deadline:
                raise TimeoutError(
                    "credentials-local: timed out waiting for the writer "
                    f"lock on {path}"
                )
            time.sleep(_RETRY_S)
        try:
            yield
        finally:
            _release(descriptor)
    finally:
        os.close(descriptor)


__all__ = ["document_lock"]
