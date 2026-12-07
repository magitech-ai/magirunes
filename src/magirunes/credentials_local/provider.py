"""Core file-backed credential provider over a versioned YAML document.

Ports the three deferred behaviors of the pinned provider: every mutation is a
read-modify-write under a cross-process writer lock, a debounced watcher
hot-publishes external edits through the seam, and each edit patches the
document text in place so comments and untouched entries survive. The document
is still published atomically at mode ``0600`` inside a ``0700`` directory.
"""

from __future__ import annotations

import logging
import os
import sys
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any, cast

from magimoire.credentials import CredentialRef, ResolvedCredential

from magirunes.credentials_local.document import (
    _assert_key,
    _assert_ref,
    _parse_record,
    parse_document,
    patch_record,
    patch_ref,
)
from magirunes.credentials_local.lock import document_lock
from magirunes.credentials_local.watch import DocumentWatcher

CREDENTIALS_FILENAME = ".credentials.yaml"
GROUP_OTHER_BITS = 0o077
# A record mutation may run an owner's token refresh, including a network round
# trip, while holding the document lock; every writer of this file waits that
# long rather than failing at the file-work default.
DOCUMENT_LOCK_WAIT_S = 30.0
_LOGGER = logging.getLogger(__name__)


def _parse_env_file(path: Path) -> dict[str, str]:
    """Read a dotenv file without ever writing to it."""
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return {}
    values: dict[str, str] = {}
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        name, value = stripped.split("=", 1)
        name = name.strip()
        if name:
            values[name] = value.strip().strip('"').strip("'")
    return values


def resolve_spec(config: dict[str, Any]) -> dict[str, Any]:
    """Resolve file location and watch settings from plugin config."""
    home = Path(
        config.get("home")
        or config.get("dsh_home")
        or os.environ.get("MAGIMOIRE_HOME")
        or os.environ.get("MTH_HOME")
        or os.environ.get("MAGITECH_HOME")
        or Path.home() / ".magimoire"
    )
    path = Path(config["path"]) if config.get("path") else home / CREDENTIALS_FILENAME
    return {
        "filename": path.resolve(strict=False),
        "home": home,
        "watch": bool(config.get("watch", True)),
        "debounce_ms": int(config.get("debounce_ms", 100)),
    }


def assert_owner_only(path: Path) -> None:
    """Refuse a document readable beyond its owner (POSIX only)."""
    try:
        mode = path.stat().st_mode
    except FileNotFoundError:
        return
    if sys.platform == "win32":
        return
    offending = mode & GROUP_OTHER_BITS
    if offending:
        raise PermissionError(
            f"credentials-local: {path} is readable beyond its owner "
            f'(mode {mode & 0o777:o}); run "chmod 600 {path}" before starting again'
        )


class LocalCredentialProvider:
    """Managed store plus environment layers, resolvable through the seam."""

    def __init__(self, spec: dict[str, Any]) -> None:
        self.spec = spec
        self.refs: dict[str, str] = {}
        self.records: dict[str, dict[str, Any]] = {}
        self.ignored: dict[str, Any] = {}
        self.env_layers: list[dict[str, str]] = []
        self._text: str | None = None
        self._on_change: Callable[[set[str], set[str]], None] | None = None
        self._watcher: DocumentWatcher | None = None
        self.load()

    @property
    def filename(self) -> Path:
        return cast(Path, self.spec["filename"])

    def load(self) -> None:
        """Replace the in-memory snapshot from the document and environment."""
        self._reconcile()
        layers: list[dict[str, str]] = [dict(os.environ)]
        layers.append(_parse_env_file(Path.cwd() / ".env"))
        layers.append(_parse_env_file(self.spec["home"] / ".env"))
        self.env_layers = layers

    def resolve(self, ref: CredentialRef) -> ResolvedCredential | None:
        """Resolve from managed store, then process, cwd and home environments."""
        name = str(ref)
        if name in self.refs:
            return ResolvedCredential(value=self.refs[name], source="stored")
        for layer in self.env_layers:
            value = layer.get(name)
            if value is not None and value != "":
                return ResolvedCredential(value=value, source="environment")
        return None

    def _read_text(self) -> str | None:
        assert_owner_only(self.filename)
        try:
            return self.filename.read_text(encoding="utf-8")
        except FileNotFoundError:
            return None

    def _reconcile(self) -> tuple[set[str], set[str]]:
        """Fold the on-disk document into memory, reporting changed entries."""
        text = self._read_text()
        if text == self._text:
            return set(), set()
        document = parse_document(text or "", str(self.filename))
        refs = dict(document["refs"])
        records = dict(document["records"])
        changed_refs = {
            name
            for name in set(self.refs) | set(refs)
            if self.refs.get(name) != refs.get(name)
        }
        changed_records = {
            key
            for key in set(self.records) | set(records)
            if self.records.get(key) != records.get(key)
        }
        self._text = text
        self.refs = refs
        self.records = records
        self.ignored = dict(document["ignored_keys"])
        return changed_refs, changed_records

    def _publish(self, text: str) -> None:
        """Atomically replace the document at 0600 inside a 0700 directory."""
        self.filename.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        tmp = self.filename.parent / f".{uuid.uuid4().hex}.tmp"

        def publish() -> None:
            try:
                descriptor = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
                    handle.write(text)
                    handle.flush()
                    os.fsync(handle.fileno())
            except BaseException:
                tmp.unlink(missing_ok=True)
                raise
            try:
                tmp.replace(self.filename)
                if sys.platform != "win32":
                    directory = os.open(self.filename.parent, os.O_RDONLY)
                    try:
                        os.fsync(directory)
                    finally:
                        os.close(directory)
            except BaseException:
                tmp.unlink(missing_ok=True)
                raise

        publish()
        self._text = text

    def _notify(self, refs: set[str], records: set[str]) -> None:
        """Publish folded-in changes to the seam, outside the writer lock."""
        if self._on_change is not None:
            self._on_change(refs, records)

    def _apply_ref(self, ref: str, value: str | None) -> None:
        skip = False
        with document_lock(self.filename, wait_s=DOCUMENT_LOCK_WAIT_S):
            changed_refs, changed_records = self._reconcile()
            if value is None and ref not in self.refs:
                skip = True
            else:
                if value is None:
                    self.refs.pop(ref, None)
                else:
                    self.refs[ref] = value
                self._publish(patch_ref(self._text, ref, value))
        self._notify(changed_refs, changed_records)
        if not skip:
            # The fold and the committed write are two distinct publications.
            self._notify({ref}, set())

    def _apply_record(self, key: str, record: dict[str, Any] | None) -> None:
        with document_lock(self.filename, wait_s=DOCUMENT_LOCK_WAIT_S):
            changed_refs, changed_records = self._reconcile()
            if record is None:
                self.records.pop(key, None)
            else:
                self.records[key] = record
            self._publish(patch_record(self._text, key, record))
        self._notify(changed_refs, changed_records)
        self._notify(set(), {key})

    def set_ref(self, ref: CredentialRef, value: str) -> None:
        """Store a reference and republish the document."""
        if not value:
            return
        self._apply_ref(_assert_ref(str(ref)), value)

    def unset_ref(self, ref: CredentialRef) -> None:
        """Remove a stored reference and republish the document."""
        self._apply_ref(_assert_ref(str(ref)), None)

    def save_record(self, key: str, record: dict[str, Any] | None) -> None:
        """Write or remove a durable record and republish the document."""
        validated_key = _assert_key(key)
        if record is None:
            self._apply_record(validated_key, None)
        else:
            self._apply_record(
                validated_key,
                _parse_record(validated_key, dict(record), str(self.filename)),
            )

    def refresh(self) -> None:
        """Hot-publish an external edit, keeping the last good snapshot on error."""
        try:
            with document_lock(self.filename, wait_s=DOCUMENT_LOCK_WAIT_S):
                changed_refs, changed_records = self._reconcile()
        except Exception as error:
            _LOGGER.warning(
                "credentials-local: reload failed at %s; keeping the last "
                "good document",
                self.filename,
            )
            _LOGGER.warning(error)
            return
        self._notify(changed_refs, changed_records)

    def _watch_error(self, error: Exception) -> None:
        _LOGGER.warning("credentials-local: watcher error on %s", self.filename)
        _LOGGER.warning(error)

    def start_watching(self) -> None:
        """Start the debounced hot-reload watcher when config asks for it."""
        if self._watcher is not None or not self.spec.get("watch", True):
            return
        watcher = DocumentWatcher(
            self.filename,
            int(self.spec.get("debounce_ms", 100)),
            self.refresh,
            self._watch_error,
        )
        self._watcher = watcher
        watcher.start()

    def stop_watching(self) -> None:
        """Stop the watcher so nothing publishes after the component unmounts."""
        if self._watcher is None:
            return
        self._watcher.stop()
        self._watcher = None


__all__ = [
    "CREDENTIALS_FILENAME",
    "LocalCredentialProvider",
    "assert_owner_only",
    "resolve_spec",
]
