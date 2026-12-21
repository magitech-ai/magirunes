"""Executable probes for PARITY row 26: lock, watcher, and comment-safe edits."""

from __future__ import annotations

import sys
import threading
import time
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from animas import Context
from magimoire.credentials import CredentialService

from magirunes.credentials_local import document as document_module
from magirunes.credentials_local import lock as lock_module
from magirunes.credentials_local import provider as provider_module
from magirunes.credentials_local.component import apply
from magirunes.credentials_local.document import (
    parse_document,
    patch_record,
    patch_ref,
)
from magirunes.credentials_local.lock import document_lock
from magirunes.credentials_local.provider import (
    LocalCredentialProvider,
    resolve_spec,
)
from magirunes.credentials_local.watch import DocumentWatcher

_BOOT_RECORDS = (
    "version: 1\nrefs: {}\nrecords:\n  keep/one:\n    kind: api-key\n    key: boot\n"
)


def _spec(path: Path, **overrides: Any) -> dict[str, Any]:
    return resolve_spec({"path": str(path), **overrides})


def _write(path: Path, text: str) -> None:
    path.write_text(text, encoding="utf-8")
    path.chmod(0o600)


# --- Gap 3: comment-preserving edits ---------------------------------------


def test_ref_edit_patches_only_the_target_entry(tmp_path: Path) -> None:
    document = tmp_path / "creds.yaml"
    original = (
        "version: 1\n"
        "refs:\n"
        "  # deployment notes\n"
        "  DSH_CRED_OTHER: keep\n"
        "\n"
        "  # the one under edit\n"
        "  DSH_CRED_TEST: old\n"
    )
    _write(document, original)
    provider = LocalCredentialProvider(_spec(document))
    provider.set_ref("DSH_CRED_TEST", "new value!")  # type: ignore[arg-type]
    assert document.read_text(encoding="utf-8") == original.replace(
        "DSH_CRED_TEST: old", "DSH_CRED_TEST: new value!"
    )


def test_unset_removes_its_own_annotation_only(tmp_path: Path) -> None:
    document = tmp_path / "creds.yaml"
    _write(
        document,
        "version: 1\nrefs:\n"
        "  # about the doomed one\n  DSH_CRED_TEST: gone\n"
        "  # about the survivor\n  DSH_CRED_OTHER: stays\n",
    )
    provider = LocalCredentialProvider(_spec(document))
    provider.unset_ref("DSH_CRED_TEST")  # type: ignore[arg-type]
    assert document.read_text(encoding="utf-8") == (
        "version: 1\nrefs:\n  # about the survivor\n  DSH_CRED_OTHER: stays\n"
    )


def test_scalar_values_round_trip_and_last_entry_leaves_empty_map(
    tmp_path: Path,
) -> None:
    document = tmp_path / "creds.yaml"
    _write(document, "version: 1\nrefs: {}\n")
    provider = LocalCredentialProvider(_spec(document))
    multiline = "line one\nline two"
    mixed = "both ' and \""
    provider.set_ref("MULTI", multiline)  # type: ignore[arg-type]
    provider.set_ref("MIXED", mixed)  # type: ignore[arg-type]
    reread = LocalCredentialProvider(_spec(document))
    assert reread.resolve("MULTI") == {"value": multiline, "source": "stored"}  # type: ignore[arg-type]
    assert reread.resolve("MIXED") == {"value": mixed, "source": "stored"}  # type: ignore[arg-type]
    reread.unset_ref("MULTI")  # type: ignore[arg-type]
    reread.unset_ref("MIXED")  # type: ignore[arg-type]
    assert document.read_text(encoding="utf-8") == "version: 1\nrefs: {}\n"


def test_record_edit_and_delete_preserve_other_records(tmp_path: Path) -> None:
    document = tmp_path / "creds.yaml"
    _write(
        document,
        "version: 1\n"
        "refs:\n  KEEP: kept\n"
        "# a foreign key\nforeign: kept\n"
        "records:\n"
        "  # keep this annotation\n"
        "  keep/one:\n    kind: api-key\n    key: first\n",
    )
    provider = LocalCredentialProvider(_spec(document))
    provider.save_record("new/two", {"kind": "grant", "payload": {"n": 2}})
    text = document.read_text(encoding="utf-8")
    assert "# a foreign key\nforeign: kept" in text
    assert "# keep this annotation\n  keep/one:" in text
    assert parse_document(text, "creds.yaml")["records"]["new/two"] == {
        "kind": "grant",
        "payload": {"n": 2},
    }
    provider.save_record("keep/one", None)
    text = document.read_text(encoding="utf-8")
    assert "keep this annotation" not in text
    assert "new/two" in text
    assert "KEEP: kept" in text


# --- Gap 1: cross-process writer lock --------------------------------------


def test_document_lock_excludes_a_second_writer(tmp_path: Path) -> None:
    path = tmp_path / "creds.yaml"
    entered = threading.Event()
    release = threading.Event()
    errors: list[BaseException] = []

    def holder() -> None:
        try:
            with document_lock(path):
                entered.set()
                release.wait(2)
        except BaseException as error:  # pragma: no cover - reported below
            errors.append(error)

    thread = threading.Thread(target=holder, daemon=True)
    thread.start()
    assert entered.wait(2)
    try:
        with (
            pytest.raises(TimeoutError, match="writer lock"),
            document_lock(path, wait_s=0),
        ):
            pass
    finally:
        release.set()
        thread.join(timeout=2)
    assert not errors
    if sys.platform != "win32":  # Windows has no POSIX permission bits
        assert oct((tmp_path / "creds.yaml.lock").stat().st_mode & 0o777) == "0o600"
    with document_lock(path, wait_s=0):
        pass  # the lock is available again after release


def test_two_providers_do_not_lose_each_others_writes(tmp_path: Path) -> None:
    document = tmp_path / "creds.yaml"
    _write(document, "version: 1\nrefs: {}\n")
    first = LocalCredentialProvider(_spec(document))
    second = LocalCredentialProvider(_spec(document))
    barrier = threading.Barrier(2)

    def writer(provider: LocalCredentialProvider, prefix: str) -> None:
        barrier.wait()
        for index in range(6):
            provider.set_ref(f"{prefix}{index}", f"v{index}")  # type: ignore[arg-type]

    threads = [
        threading.Thread(target=writer, args=(first, "A"), daemon=True),
        threading.Thread(target=writer, args=(second, "B"), daemon=True),
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=10)
        assert not thread.is_alive()
    refs = parse_document(document.read_text(encoding="utf-8"), "creds.yaml")["refs"]
    assert all(f"A{index}" in refs for index in range(6))
    assert all(f"B{index}" in refs for index in range(6))


def test_write_folds_an_unobserved_external_edit(tmp_path: Path) -> None:
    document = tmp_path / "creds.yaml"
    _write(document, "version: 1\nrefs:\n  ALPHA: one\n")
    provider = LocalCredentialProvider(_spec(document))
    seen: list[str] = []
    provider._on_change = lambda refs, _records: seen.extend(sorted(refs))
    provider.set_ref("ALPHA", "one")  # type: ignore[arg-type]
    # No watcher reported this edit: the write must re-read under the lock.
    _write(document, "version: 1\nrefs:\n  ALPHA: one\n  BETA: external\n")
    provider.set_ref("ALPHA", "two")  # type: ignore[arg-type]
    text = document.read_text(encoding="utf-8")
    assert "BETA: external" in text
    assert "ALPHA: two" in text
    assert seen == ["ALPHA", "BETA", "ALPHA"]
    assert provider.resolve("BETA") == {"value": "external", "source": "stored"}  # type: ignore[arg-type]


def test_lock_windows_peer_is_exercised(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[str] = []
    fake = ModuleType("msvcrt")
    fake.LK_NBLCK = 1  # type: ignore[attr-defined]
    fake.LK_UNLCK = 2  # type: ignore[attr-defined]

    def locking(fd: int, mode: int, length: int) -> None:
        calls.append(f"lock:{mode}")

    fake.locking = locking  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "msvcrt", fake)
    monkeypatch.setattr(lock_module.os, "name", "nt")
    with document_lock(tmp_path / "creds.yaml", wait_s=0):
        pass
    assert calls == ["lock:1", "lock:2"]

    def busy(fd: int, mode: int, length: int) -> None:
        if mode == 1:
            raise OSError("locked")
        calls.append("unlock")

    fake.locking = busy  # type: ignore[attr-defined]
    with (
        pytest.raises(TimeoutError, match="writer lock"),
        document_lock(tmp_path / "creds.yaml", wait_s=0),
    ):
        pass


def test_lock_posix_peer_is_exercised(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[int] = []
    fake = ModuleType("fcntl")
    fake.LOCK_EX = 2  # type: ignore[attr-defined]
    fake.LOCK_NB = 4  # type: ignore[attr-defined]
    fake.LOCK_UN = 8  # type: ignore[attr-defined]

    def flock(_fd: int, operation: int) -> None:
        calls.append(operation)

    fake.flock = flock  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "fcntl", fake)
    monkeypatch.setattr(lock_module.os, "name", "posix")
    with document_lock(tmp_path / "creds.yaml", wait_s=0):
        pass
    assert calls == [2 | 4, 8]

    def busy(_fd: int, operation: int) -> None:
        if operation & 4:
            raise BlockingIOError("locked")
        calls.append(operation)

    fake.flock = busy  # type: ignore[attr-defined]
    with (
        pytest.raises(TimeoutError, match="writer lock"),
        document_lock(tmp_path / "creds.yaml", wait_s=0),
    ):
        pass


# --- Gap 2: hot-reload watcher ---------------------------------------------


def test_watcher_debounces_publishes_and_suppresses_self_writes(tmp_path: Path) -> None:
    document = tmp_path / "creds.yaml"
    _write(document, "version: 1\nrefs:\n  A: one\n")
    published: list[int] = []
    watcher = DocumentWatcher(document, 0, lambda: published.append(1), lambda _e: None)
    assert watcher.poll_once() is False  # unchanged
    _write(document, "version: 1\nrefs:\n  A: two\n")
    assert watcher.poll_once() is False  # candidate, not settled yet
    assert watcher.poll_once() is True  # settled change
    assert watcher.poll_once() is False  # self-write suppression
    assert published == [1]
    document.unlink()
    assert watcher._sample() is None
    assert watcher.poll_once() is False  # absence is a candidate
    assert watcher.poll_once() is True  # published absence
    assert published == [1, 1]
    watcher.start()
    watcher.start()  # idempotent
    assert watcher._thread is not None
    watcher.stop()
    assert watcher._thread is None


def test_watcher_contains_observer_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    document = tmp_path / "creds.yaml"
    _write(document, "version: 1\nrefs: {}\n")
    errors: list[Exception] = []
    watcher = DocumentWatcher(document, 0, lambda: None, errors.append)
    calls = 0

    def poll_once() -> bool:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise RuntimeError("watcher boom")
        watcher._stop.set()
        return False

    monkeypatch.setattr(watcher, "poll_once", poll_once)
    watcher._run()
    assert calls == 2
    assert len(errors) == 1
    assert isinstance(errors[0], RuntimeError)


def _await(predicate: Any, timeout_s: float = 3.0) -> None:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.005)
    raise AssertionError("condition was not published before the deadline")


@pytest.mark.asyncio
async def test_hot_reload_publishes_external_edits_and_stops_on_cleanup(
    tmp_path: Path,
) -> None:
    document = tmp_path / "creds.yaml"
    _write(document, "version: 1\nrefs:\n  OLD: boot\n")
    ctx = Context()
    CredentialService(ctx)
    await ctx.flush()
    await apply(ctx, path=str(document), debounce_ms=5)
    credentials = ctx.credentials
    seen: list[str] = []
    ctx.on("credentials/reference-updated", lambda ref: seen.append(str(ref)))
    ref = credentials.credential_ref("OLD")

    _write(document, "version: 1\nrefs:\n  OLD: live\n  EXTRA: added\n")
    _await(lambda: credentials.resolve(ref) == {"value": "live", "source": "stored"})
    extra = credentials.credential_ref("EXTRA")
    assert credentials.resolve(extra) == {"value": "added", "source": "stored"}

    _write(document, "version: 1\nrefs:\n  OLD: live\n")
    _await(lambda: credentials.resolve(extra) is None)

    before = len(seen)
    credentials.set(credentials.credential_ref("SELF"), "written")
    _await(lambda: "SELF" in seen)
    time.sleep(0.15)
    assert len(seen) == before + 1  # watcher echo of the self-write is suppressed

    await ctx.fiber.dispose()
    _write(document, "version: 1\nrefs:\n  OLD: after-dispose\n")
    time.sleep(0.15)
    assert credentials.resolve(ref) == {"value": "live", "source": "stored"}


@pytest.mark.asyncio
async def test_watch_disabled_and_missing_document(tmp_path: Path) -> None:
    ctx = Context()
    CredentialService(ctx)
    await ctx.flush()
    await apply(
        ctx,
        path=str(tmp_path / "absent.yaml"),
        home=str(tmp_path / "home"),
        watch=False,
    )
    credentials = ctx.credentials
    credentials.set(credentials.credential_ref("KEY"), "value")
    assert "KEY: value" in (tmp_path / "absent.yaml").read_text(encoding="utf-8")
    await ctx.fiber.dispose()

    provider = LocalCredentialProvider(_spec(tmp_path / "absent.yaml"))
    provider.start_watching()
    provider.stop_watching()
    provider.stop_watching()
    assert provider._watcher is None


def test_refresh_keeps_last_good_snapshot_and_reports_errors(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    document = tmp_path / "creds.yaml"
    _write(document, "version: 1\nrefs:\n  KEEP: good\n")
    provider = LocalCredentialProvider(_spec(document))
    _write(document, 'KEEP: "unterminated\n')
    provider.refresh()
    assert provider.refs == {"KEEP": "good"}
    assert "keeping the last good document" in caplog.text
    provider._watch_error(RuntimeError("observer down"))
    assert "watcher error" in caplog.text


def test_provider_module_exposes_lock_wait_bound() -> None:
    assert provider_module.DOCUMENT_LOCK_WAIT_S == 30.0
    assert lock_module.DEFAULT_WAIT_S == 30.0


# --- Edge paths kept at 100% coverage -------------------------------------


def test_patcher_edge_paths(tmp_path: Path) -> None:
    # A document with records but no refs grows a refs section before records.
    records_only = "version: 1\nrecords:\n  keep/one:\n    kind: api-key\n"
    assert patch_ref(records_only, "NEW", "v") == (
        "version: 1\nrefs:\n  NEW: v\nrecords:\n  keep/one:\n    kind: api-key\n"
    )
    # An existing section with only comments keeps them when an entry is added.
    assert patch_ref("version: 1\nrefs:\n  # note\n", "NEW", "v") == (
        "version: 1\nrefs:\n  # note\n  NEW: v\n"
    )
    # An absent ref with no refs section is a no-op, as is an absent record.
    assert patch_ref("version: 1\nrecords: {}\n", "MISSING", None) == (
        "version: 1\nrecords: {}\n"
    )
    assert patch_ref("version: 1\nrefs:\n  A: x\n", "MISSING", None) == (
        "version: 1\nrefs:\n  A: x\n"
    )
    assert patch_record("version: 1\nrefs: {}\n", "missing/one", None) == (
        "version: 1\nrefs: {}\n"
    )
    # A malformed inline header is skipped by the section locator, and an
    # explicit document marker ends a section body.
    assert document_module._section(["refs: []", "refs:", "  A: x"], "refs") == (
        1,
        2,
        3,
    )
    assert document_module._body_end(["  A: x", "---", "next: 1"], 0) == 1


def test_publish_failure_cleans_temp_and_unset_absent_is_silent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    document = tmp_path / "creds.yaml"
    _write(document, "version: 1\nrefs: {}\n")
    provider = LocalCredentialProvider(_spec(document))
    provider.unset_ref("ABSENT")  # type: ignore[arg-type]
    assert document.read_text(encoding="utf-8") == "version: 1\nrefs: {}\n"

    def fail_fsync(fd: int) -> None:
        raise OSError("fsync failed")

    monkeypatch.setattr(provider_module.os, "fsync", fail_fsync)
    with pytest.raises(OSError, match="fsync failed"):
        provider.set_ref("KEY", "value")  # type: ignore[arg-type]
    assert not list(tmp_path.glob(".*.tmp"))


def test_watcher_stop_without_start(tmp_path: Path) -> None:
    document = tmp_path / "creds.yaml"
    _write(document, "version: 1\nrefs: {}\n")
    watcher = DocumentWatcher(document, 0, lambda: None, lambda _e: None)
    watcher.stop()
    assert watcher._thread is None


@pytest.mark.asyncio
async def test_hot_reload_publishes_external_record_edits(tmp_path: Path) -> None:
    document = tmp_path / "creds.yaml"
    _write(document, _BOOT_RECORDS)
    ctx = Context()
    CredentialService(ctx)
    await ctx.flush()
    await apply(ctx, path=str(document), debounce_ms=5)
    credentials = ctx.credentials
    key = credentials.credential_key("new", "two")

    _write(
        document,
        _BOOT_RECORDS + "  new/two:\n    kind: grant\n    payload:\n      n: 2\n",
    )

    def has_new_record() -> bool:
        return credentials.read_record(key) == {"kind": "grant", "payload": {"n": 2}}

    _await(has_new_record)
    _write(document, _BOOT_RECORDS)
    _await(lambda: credentials.read_record(key) is None)
    # A service-originated record edit still lands on disk (guard does not
    # suppress writes that actually change the document).
    credentials.modify_record(
        credentials.credential_key("keep", "one"),
        lambda _current: {"kind": "api-key", "key": "written"},
    )
    assert "key: written" in document.read_text(encoding="utf-8")
    await ctx.fiber.dispose()
