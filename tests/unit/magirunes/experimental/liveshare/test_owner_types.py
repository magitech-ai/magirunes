"""The owner share record stays importable and complete."""

from __future__ import annotations

from magirunes.experimental.liveshare.owner_types import (
    OwnerShare,
    ShareAccessSelection,
    ShareAccessSummary,
)


def test_owner_share_record() -> None:
    selection: ShareAccessSelection = {
        "provider_id": "prov",
        "tenant_id": "tenant",
        "subject_id": "sub",
        "identity_key": "prov:tenant:sub",
    }
    access: ShareAccessSummary = {
        "mode": "selected",
        "selected": [selection],
        "deployment_allowed_subject_ids": [],
        "share_allowed_subject_ids": [selection["identity_key"]],
        "broadened_by_deployment_subjects": False,
        "identity_key_acl": True,
    }
    share: OwnerShare = {
        "share_id": "share-1",
        "session_ids": ["session-1"],
        "session_title": "Title",
        "access_mode": "selected",
        "link": "https://relay/share-1",
        "relay": "https://relay",
        "gateway_token": "token-1",
        "allowed_subject_ids": [selection["identity_key"]],
        "access": access,
        "revision": 1,
        "created_at": "2026-01-01T00:00:00Z",
        "expires_at": None,
        "allows_fork": False,
        "session_mode": "view",
        "viewer_plugins": None,
        "viewer_plugin_access": None,
        "online": True,
    }
    assert share["share_id"] == "share-1"
    assert share["access"]["selected"] == [selection]  # type: ignore[index]
