"""Behavioral equivalence with the pinned relay authority."""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from magirunes.experimental.liveshare.fork_registry import ForkRegistry
from magirunes.experimental.liveshare.owner_types import OwnerShare
from magirunes.experimental.liveshare.relay_authority import (
    RelayAuthority,
    RelayAuthorityDeps,
    RelayAuthorityError,
    access_summary_for_acl,
    admission_narrowed,
    create_relay_authority,
    identity_for_granted_subject,
    relay_authority_read,
    relay_requests,
    requester_still_admitted,
    same_string_set,
)
from magirunes.experimental.liveshare_protocol import (
    IdentityActor,
    IdentityTriple,
    ShareAccessStateFrame,
    identity_key_of,
)

NOW = 1_700_000_000_000


class Recorder:
    """Callable that records every invocation for assertions."""

    def __init__(self) -> None:
        self.calls: list[tuple[Any, ...]] = []

    def __call__(self, *args: Any) -> None:
        self.calls.append(args)


class FakeViewerRead:
    """Synchronous stand-in for the lifecycle the authority releases."""

    def __init__(self) -> None:
        self.closed: list[str] = []
        self.rechecked: list[str] = []
        self.cancelled: list[str] = []
        self.streams: list[tuple[str, Any]] = []

    def close_share(self, share_id: str) -> None:
        self.closed.append(share_id)

    def recheck_admission(self, share_id: str) -> None:
        self.rechecked.append(share_id)

    def cancel_pending_calls(self, share_id: str) -> None:
        self.cancelled.append(share_id)

    def close_viewer_streams(self, share_id: str, viewer: Any) -> int:
        self.streams.append((share_id, viewer))
        return 1


def actor(**overrides: Any) -> dict[str, str]:
    base: dict[str, str] = {
        "provider_id": "prov",
        "tenant_id": "tenant",
        "subject_id": "sub",
    }
    base.update(overrides)
    return base


def owner_identity() -> IdentityActor:
    return IdentityActor("prov", "tenant", "owner", "Owner")


def make_share(**overrides: Any) -> OwnerShare:
    base: dict[str, Any] = {
        "share_id": "share-1",
        "session_ids": ["session-1"],
        "session_title": "Title",
        "access_mode": "open",
        "link": "https://relay/share-1",
        "relay": "https://relay",
        "gateway_token": "token-1",
        "allowed_subject_ids": [],
        "access": None,
        "revision": 1,
        "created_at": "2026-01-01T00:00:00Z",
        "expires_at": None,
        "allows_fork": False,
        "session_mode": "view",
        "viewer_plugins": None,
        "viewer_plugin_access": None,
        "online": True,
    }
    base.update(overrides)
    return base  # type: ignore[return-value]


def state(**overrides: Any) -> ShareAccessStateFrame:
    base: dict[str, Any] = {
        "type": "share-access-state",
        "version": 2,
        "access_mode": "open",
        "allowed_subject_ids": [],
        "session_mode": "view",
    }
    base.update(overrides)
    return base  # type: ignore[return-value]


def make_fork_record() -> dict[str, Any]:
    return {
        "child_session_id": "child-1",
        "share_id": "share-1",
        "source_session_id": "session-1",
        "boundary": 0,
        "creator": actor(),
        "created_at": "2026-01-01T00:00:00Z",
        "revoked_at": None,
    }


def fake_fetch(response: httpx.Response) -> Any:
    async def fetch(url: str, init: dict[str, Any] | None = None) -> httpx.Response:
        return response

    return fetch


def make_authority(
    share: OwnerShare | None = None,
    *,
    owner_shares: dict[str, OwnerShare] | None = None,
    forks: ForkRegistry | None = None,
    fetch: Any = None,
    viewer_read: FakeViewerRead | None = None,
    owner: IdentityActor | None = None,
    allowed: list[str] | None = None,
    now: int = NOW,
) -> tuple[RelayAuthority, RelayAuthorityDeps, FakeViewerRead]:
    shares = (
        owner_shares if owner_shares is not None else {"share-1": share or make_share()}
    )
    viewer = viewer_read or FakeViewerRead()
    deps = RelayAuthorityDeps(
        owner_shares=shares,
        disposed=lambda: False,
        forks=forks or ForkRegistry(),
        owner_identity=owner if owner is not None else owner_identity(),
        allowed_subject_ids=allowed or [],
        viewer_read=lambda: viewer,
        access_changed=Recorder(),
        cancel_share_turn=Recorder(),
        cancel_child_turns=Recorder(),
        schedule_share_expiry=Recorder(),
        reconcile_source_access=Recorder(),
        relay_fetch=fetch,
        relay_timeout=1.0,
        now=lambda: now,
    )
    return create_relay_authority(deps), deps, viewer


# -- Pure rules -----------------------------------------------------------


def test_same_string_set() -> None:
    assert same_string_set([], []) is True
    assert same_string_set(["a"], ["a"]) is True
    assert same_string_set(["a", "b"], ["b", "a"]) is True
    assert same_string_set(["a"], ["b"]) is False
    assert same_string_set(["a"], ["a", "b"]) is False


def test_requester_still_admitted() -> None:
    assert (
        requester_still_admitted(
            {"access_mode": "open", "allowed_subject_ids": []}, actor()
        )
        is True
    )
    assert (
        requester_still_admitted(
            {"access_mode": "selected", "allowed_subject_ids": []}, actor()
        )
        is False
    )
    assert (
        requester_still_admitted(
            {"access_mode": "selected", "allowed_subject_ids": ["sub"]}, actor()
        )
        is True
    )
    key = identity_key_of(IdentityTriple("prov", "tenant", "sub"))
    assert (
        requester_still_admitted(
            {"access_mode": "selected", "allowed_subject_ids": [key]}, actor()
        )
        is True
    )
    assert (
        requester_still_admitted(
            {"access_mode": "selected", "allowed_subject_ids": ["other"]}, actor()
        )
        is False
    )


def test_admission_narrowed() -> None:
    opened: ShareAccessStateFrame = state()
    selected: ShareAccessStateFrame = state(
        access_mode="selected", allowed_subject_ids=["a"]
    )
    assert admission_narrowed(opened, selected) is True
    assert (
        admission_narrowed(
            state(allowed_subject_ids=["a", "b"]), state(allowed_subject_ids=["a"])
        )
        is True
    )
    assert admission_narrowed(selected, selected) is False
    # A named subject the next frame no longer names is a grant that ended, even
    # when the next frame opens the share to the whole organization.
    assert admission_narrowed(selected, opened) is True


def test_identity_for_granted_subject() -> None:
    assert identity_for_granted_subject("prov:tenant:sub", None) == IdentityTriple(
        "prov", "tenant", "sub"
    )
    assert identity_for_granted_subject("bare", owner_identity()) == IdentityTriple(
        "prov", "tenant", "bare"
    )
    assert identity_for_granted_subject("bare", None) is None


def test_access_summary_keeps_selected_and_drops_unlisted() -> None:
    kept = {
        "provider_id": "prov",
        "tenant_id": "tenant",
        "subject_id": "sub",
        "identity_key": "prov:tenant:sub",
    }
    dropped = {
        "provider_id": "other",
        "tenant_id": "tenant",
        "subject_id": "sub",
        "identity_key": "other:tenant:sub",
    }
    access = {
        "mode": "selected",
        "selected": [kept, dropped],
        "deployment_allowed_subject_ids": [],
        "share_allowed_subject_ids": [],
        "broadened_by_deployment_subjects": False,
        "identity_key_acl": True,
    }
    share = make_share(access_mode="selected", access=access)
    summary = access_summary_for_acl(share, ["prov:tenant:sub"], [], owner_identity())
    assert summary["selected"] == [kept]
    assert summary["mode"] == "selected"
    assert summary["share_allowed_subject_ids"] == ["prov:tenant:sub"]


def test_access_summary_resolves_acl_entries() -> None:
    summary = access_summary_for_acl(
        make_share(access_mode="selected"),
        ["prov:tenant:sub", "deployment", "bare"],
        ["deployment"],
        owner_identity(),
    )
    keys = [person["identity_key"] for person in summary["selected"]]
    assert "prov:tenant:sub" in keys
    assert "prov:tenant:bare" in keys
    assert "deployment" not in keys
    assert summary["broadened_by_deployment_subjects"] is True
    # Without this host's identity, a bare subject id names no identity at all.
    assert (
        access_summary_for_acl(make_share(access_mode="selected"), ["bare"], [], None)[
            "selected"
        ]
        == []
    )


# -- Adoption and release --------------------------------------------------


def test_viewer_admitted() -> None:
    authority, deps, _ = make_authority()
    assert authority.viewer_admitted("share-1", actor()) is False
    authority.apply_relay_access("share-1", state())
    assert authority.viewer_admitted("share-1", actor()) is True
    deps.disposed = lambda: True
    assert authority.viewer_admitted("share-1", actor()) is False


def test_viewer_admitted_expired() -> None:
    authority, _deps, _ = make_authority()
    authority.apply_relay_access("share-1", state(expires_at="2020-01-01T00:00:00Z"))
    assert authority.viewer_admitted("share-1", actor()) is False


def test_forget_relay_access() -> None:
    authority, deps, _ = make_authority()
    authority.apply_relay_access("share-1", state())
    authority.forget_relay_access("share-1")
    assert authority.viewer_admitted("share-1", actor()) is False
    assert deps.access_changed.calls != []


def test_invalidate_relay_access_stops_turn() -> None:
    authority, deps, viewer = make_authority()
    authority.apply_relay_access("share-1", state())
    authority.invalidate_relay_access("share-1")
    assert deps.cancel_share_turn.calls == [("share-1", None)]
    assert deps.cancel_child_turns.calls == [("share-1", None)]
    assert viewer.closed == ["share-1"]


def test_invalidate_relay_access_online_share_stops_turn() -> None:
    authority, deps, _ = make_authority()
    authority.invalidate_relay_access("share-1")
    assert deps.cancel_share_turn.calls == [("share-1", None)]


def test_invalidate_relay_access_missing_share() -> None:
    authority, deps, viewer = make_authority(owner_shares={})
    authority.invalidate_relay_access("missing")
    assert deps.cancel_share_turn.calls == []
    assert viewer.closed == ["missing"]


def test_invalidate_relay_access_without_stopping_turn() -> None:
    authority, deps, viewer = make_authority()
    authority.invalidate_relay_access("share-1", stop_turn=False)
    assert deps.cancel_share_turn.calls == []
    assert deps.cancel_child_turns.calls == []
    assert viewer.closed == ["share-1"]


def test_apply_relay_access_ignores_disposed_host() -> None:
    authority, deps, _ = make_authority()
    deps.disposed = lambda: True
    authority.apply_relay_access("share-1", state())
    assert deps.owner_shares["share-1"]["revision"] == 1


def test_apply_relay_access_ignores_superseded_version() -> None:
    authority, deps, _ = make_authority()
    authority.apply_relay_access("share-1", state(version=5))
    authority.apply_relay_access("share-1", state(version=5, access_mode="selected"))
    assert deps.owner_shares["share-1"]["access_mode"] == "open"
    authority.apply_relay_access("share-1", state(version=4, access_mode="selected"))
    assert deps.owner_shares["share-1"]["access_mode"] == "open"


def test_apply_relay_access_with_unknown_share() -> None:
    authority, deps, _ = make_authority(owner_shares={})
    authority.apply_relay_access("share-1", state())
    assert deps.owner_shares == {}


def test_apply_relay_access_first_frame() -> None:
    authority, deps, viewer = make_authority()
    authority.apply_relay_access("share-1", state())
    assert viewer.rechecked == []
    assert deps.reconcile_source_access.calls == []
    assert deps.owner_shares["share-1"]["revision"] == 2
    assert deps.owner_shares["share-1"]["access_mode"] == "open"
    assert deps.schedule_share_expiry.calls != []


def test_apply_relay_access_tier_narrowing() -> None:
    authority, deps, viewer = make_authority()
    authority.apply_relay_access("share-1", state(version=1, session_mode="write"))
    authority.apply_relay_access("share-1", state(version=2, session_mode="view"))
    assert viewer.cancelled == ["share-1"]
    assert viewer.rechecked == ["share-1"]
    assert deps.reconcile_source_access.calls == [("session-1",)]
    assert deps.cancel_share_turn.calls == []


async def test_apply_relay_access_cancels_fork_when_switch_off() -> None:
    forks = ForkRegistry()
    await forks.record(make_fork_record())  # type: ignore[arg-type]
    authority, deps, viewer = make_authority(forks=forks)
    authority.apply_relay_access("share-1", state(version=1, allows_fork=True))
    authority.apply_relay_access("share-1", state(version=2, allows_fork=False))
    assert deps.cancel_child_turns.calls == [("share-1", actor())]
    assert viewer.streams == [("share-1", actor())]


async def test_apply_relay_access_cancels_fork_when_admission_ends() -> None:
    forks = ForkRegistry()
    await forks.record(make_fork_record())  # type: ignore[arg-type]
    authority, deps, viewer = make_authority(forks=forks)
    authority.apply_relay_access("share-1", state(version=1, allows_fork=True))
    authority.apply_relay_access(
        "share-1",
        state(
            version=2,
            access_mode="selected",
            allowed_subject_ids=["someone-else"],
            allows_fork=True,
        ),
    )
    assert deps.cancel_child_turns.calls == [("share-1", actor())]
    assert viewer.streams == [("share-1", actor())]
    assert deps.cancel_share_turn.calls == [("share-1", None)]


async def test_apply_relay_access_keeps_fork_when_admission_holds() -> None:
    forks = ForkRegistry()
    await forks.record(make_fork_record())  # type: ignore[arg-type]
    authority, deps, viewer = make_authority(forks=forks)
    authority.apply_relay_access("share-1", state(version=1, allows_fork=True))
    authority.apply_relay_access(
        "share-1",
        state(version=2, allows_fork=True, expires_at="2030-01-01T00:00:00Z"),
    )
    assert deps.cancel_child_turns.calls == []
    assert viewer.streams == []


def test_apply_relay_access_keeps_owner_fork_switch_when_unstated() -> None:
    authority, deps, _ = make_authority(share=make_share(allows_fork=True))
    authority.apply_relay_access("share-1", state())
    assert deps.owner_shares["share-1"]["allows_fork"] is True


def test_apply_relay_access_replaces_expiry() -> None:
    authority, deps, _ = make_authority(
        share=make_share(expires_at="2099-01-01T00:00:00Z")
    )
    authority.apply_relay_access("share-1", state())
    assert deps.owner_shares["share-1"]["expires_at"] is None
    authority.apply_relay_access(
        "share-1", state(version=3, expires_at="2030-01-01T00:00:00Z")
    )
    assert deps.owner_shares["share-1"]["expires_at"] == "2030-01-01T00:00:00Z"


def test_apply_relay_access_rebuilds_access_summary() -> None:
    authority, deps, _ = make_authority()
    authority.apply_relay_access(
        "share-1", state(allowed_subject_ids=["prov:tenant:sub"])
    )
    access = deps.owner_shares["share-1"]["access"]
    assert access is not None
    assert access["identity_key_acl"] is True
    assert access["share_allowed_subject_ids"] == ["prov:tenant:sub"]


# -- Relay reads -----------------------------------------------------------


async def test_relay_requests_builds_authenticated_url() -> None:
    captured: dict[str, Any] = {}

    async def fetch(url: str, init: dict[str, Any] | None = None) -> httpx.Response:
        captured["url"] = url
        captured["init"] = init
        return httpx.Response(200)

    response = await relay_requests("https://relay", make_share(), fetch, 2.0)
    assert response.status_code == 200
    assert captured["url"] == "https://relay/__liveshare/requests?shareId=share-1"
    assert captured["init"] == {
        "headers": {"authorization": "Bearer token-1"},
        "timeout": 2.0,
    }


async def test_relay_requests_transport_failure_is_unavailable() -> None:
    async def fetch(url: str, init: dict[str, Any] | None = None) -> httpx.Response:
        raise RuntimeError("down")

    response = await relay_requests("https://relay", make_share(), fetch, 2.0)
    assert response.status_code == 502


async def test_relay_authority_read_classifies_unavailable() -> None:
    async def fetch(url: str, init: dict[str, Any] | None = None) -> httpx.Response:
        raise RuntimeError("down")

    answer = await relay_authority_read("https://relay", make_share(), fetch, 1.0)
    assert answer.kind == "unavailable"


async def test_read_relay_authority_success() -> None:
    payload = {
        "version": 2,
        "accessMode": "selected",
        "allowedSubjectIds": ["prov:tenant:sub"],
        "sessionMode": "write",
        "allowsFork": True,
    }
    authority, deps, _ = make_authority(
        fetch=fake_fetch(httpx.Response(200, json=payload))
    )
    result = await authority.read_relay_authority(make_share())
    assert result.ok is True
    assert result.access_state is not None
    assert result.access_state["version"] == 2
    assert deps.owner_shares["share-1"]["revision"] == 2
    # The Relay's reported tier is held in the adopted frame; the owner's own
    # configured tier is left standing.
    assert deps.owner_shares["share-1"]["session_mode"] == "view"
    assert authority.drivable_mode_of("share-1") == "view"


@pytest.mark.parametrize("status", [404, 410])
async def test_read_relay_authority_missing(status: int) -> None:
    authority, deps, _ = make_authority(fetch=fake_fetch(httpx.Response(status)))
    result = await authority.read_relay_authority(make_share())
    assert result.ok is False
    assert deps.cancel_share_turn.calls == [("share-1", None)]


@pytest.mark.parametrize("status", [401, 403])
async def test_read_relay_authority_refused(status: int) -> None:
    forks = ForkRegistry()
    await forks.record(make_fork_record())  # type: ignore[arg-type]
    authority, deps, viewer = make_authority(
        forks=forks, fetch=fake_fetch(httpx.Response(status))
    )
    result = await authority.read_relay_authority(make_share())
    assert result.ok is False
    assert deps.cancel_share_turn.calls == []
    assert viewer.streams == [("share-1", actor())]


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(500),
        httpx.Response(200, content=b"not json"),
        httpx.Response(200, json=[]),
        httpx.Response(200, json={"version": 1}),
    ],
)
async def test_read_relay_authority_unavailable(response: httpx.Response) -> None:
    authority, _deps, viewer = make_authority(fetch=fake_fetch(response))
    result = await authority.read_relay_authority(make_share())
    assert result.ok is False
    assert viewer.closed == []


async def test_read_relay_authority_fenced_by_generation() -> None:
    holder: list[RelayAuthority] = []

    async def fetch(url: str, init: dict[str, Any] | None = None) -> httpx.Response:
        holder[0].invalidate_relay_access("share-1")
        return httpx.Response(200, json={"version": 2})

    authority, _deps, _ = make_authority(fetch=fetch)
    holder.append(authority)
    result = await authority.read_relay_authority(make_share())
    assert result.ok is False


async def test_read_relay_authority_fenced_by_token() -> None:
    authority, deps, _ = make_authority()
    deps.owner_shares["share-1"] = make_share(gateway_token="token-2")
    result = await authority.read_relay_authority(make_share(gateway_token="token-1"))
    assert result.ok is False


async def test_read_relay_authority_fenced_by_relay() -> None:
    authority, deps, _ = make_authority()
    deps.owner_shares["share-1"] = make_share(relay="https://other-relay")
    result = await authority.read_relay_authority(make_share(relay="https://relay"))
    assert result.ok is False


async def test_read_relay_authority_fenced_by_removed_share() -> None:
    authority, deps, _ = make_authority()
    deps.owner_shares.pop("share-1")
    result = await authority.read_relay_authority(make_share())
    assert result.ok is False


async def test_read_relay_authority_fenced_by_disposal() -> None:
    authority, deps, _ = make_authority()
    deps.disposed = lambda: True
    result = await authority.read_relay_authority(make_share())
    assert result.ok is False


async def test_refresh_relay_access() -> None:
    authority, deps, _ = make_authority(owner_shares={})
    with pytest.raises(RelayAuthorityError, match="share-not-found"):
        await authority.refresh_relay_access("share-1")

    authority, deps, _ = make_authority()
    deps.disposed = lambda: True
    with pytest.raises(RelayAuthorityError, match="share-not-found"):
        await authority.refresh_relay_access("share-1")

    authority, deps, _ = make_authority(fetch=fake_fetch(httpx.Response(500)))
    with pytest.raises(RelayAuthorityError, match="unavailable"):
        await authority.refresh_relay_access("share-1")

    payload = {
        "version": 2,
        "accessMode": "open",
        "allowedSubjectIds": [],
        "sessionMode": "view",
    }
    authority, deps, _ = make_authority(
        fetch=fake_fetch(httpx.Response(200, json=payload))
    )
    await authority.refresh_relay_access("share-1")


def test_drivable_mode_of() -> None:
    authority, deps, _ = make_authority(share=make_share(session_mode="write"))
    assert authority.drivable_mode_of("share-1") is None
    authority.apply_relay_access("share-1", state(session_mode="write"))
    assert authority.drivable_mode_of("share-1") == "write"
    deps.owner_shares["share-1"]["session_mode"] = "view"
    assert authority.drivable_mode_of("share-1") == "view"
    authority.apply_relay_access("share-1", state(version=3, session_mode="view"))
    assert authority.drivable_mode_of("share-1") == "view"
    deps.owner_shares["share-1"]["expires_at"] = "2020-01-01T00:00:00Z"
    assert authority.drivable_mode_of("share-1") is None
    assert authority.drivable_mode_of("missing") is None
    deps.disposed = lambda: True
    assert authority.drivable_mode_of("share-1") is None


def test_default_clock() -> None:
    deps = RelayAuthorityDeps(
        owner_shares={"share-1": make_share()},
        disposed=lambda: False,
        forks=ForkRegistry(),
        owner_identity=owner_identity(),
        allowed_subject_ids=[],
        viewer_read=FakeViewerRead,
        access_changed=Recorder(),
        cancel_share_turn=Recorder(),
        cancel_child_turns=Recorder(),
        schedule_share_expiry=Recorder(),
        reconcile_source_access=Recorder(),
    )
    assert deps.now() > 0
