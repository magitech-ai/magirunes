"""Debounced hot-reload watcher for the credentials document.

The pinned provider watches the file with chokidar's ``awaitWriteFinish``
settle window and hot-publishes external edits. A polling watcher with the same
settle rule keeps this component dependency-free: a change is published only
after its stat signature has been stable for the configured debounce, and the
provider's own writes are suppressed by its cached document text.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from pathlib import Path


class DocumentWatcher:
    """Poll a file and call back once an on-disk change has settled."""

    def __init__(
        self,
        path: Path,
        debounce_ms: int,
        on_change: Callable[[], None],
        on_error: Callable[[Exception], None],
    ) -> None:
        self.path = path
        self.debounce_s = debounce_ms / 1000.0
        self._poll_s = max(0.001, min(self.debounce_s, 0.01))
        self._on_change = on_change
        self._on_error = on_error
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._candidate = self._sample()
        self._candidate_at: float | None = None
        self._published = self._candidate

    def _sample(self) -> tuple[int, int] | None:
        try:
            stat = self.path.stat()
        except FileNotFoundError:
            return None
        return stat.st_mtime_ns, stat.st_size

    def poll_once(self) -> bool:
        """Check once; return True only when a settled change was published."""
        signature = self._sample()
        if signature != self._candidate:
            self._candidate = signature
            self._candidate_at = time.monotonic()
            return False
        if signature == self._published:
            return False
        if (
            self._candidate_at is None
            or time.monotonic() - self._candidate_at < self.debounce_s
        ):
            return False
        self._published = signature
        self._candidate_at = None
        self._on_change()
        return True

    def _run(self) -> None:
        while not self._stop.is_set():
            if self._stop.wait(self._poll_s):
                return
            try:
                self.poll_once()
            except Exception as error:  # a broken observer cannot kill watching
                self._on_error(error)

    def start(self) -> None:
        """Start the background polling thread (once)."""
        if self._thread is not None:
            return
        self._thread = threading.Thread(
            target=self._run, name="credentials-local-watch", daemon=True
        )
        self._thread.start()

    def stop(self) -> None:
        """Stop the thread and wait for it to leave the document alone."""
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None


__all__ = ["DocumentWatcher"]
