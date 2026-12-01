"""Liveshare wire protocol primitives (PARITY row 129).

The mock identity provider is deliberately not re-exported: the pinned package
keeps it out of its published entry point.
"""

from __future__ import annotations

from mth_components.liveshare_protocol.identity import (
    IDENTITY_TENANT_PLACEHOLDER,
    IdentityActor,
    IdentityProvider,
    IdentityTriple,
    identity_from_key,
    identity_key_of,
    normalize_identity,
    require_identity_tenant,
)
from mth_components.liveshare_protocol.share_access import (
    ShareAccessStateFrame,
    ShareRpcActor,
    ShareRpcActorBase,
    parse_share_access_state,
)
from mth_components.liveshare_protocol.viewer_states import VIEWER_STATE_REACH

__all__ = [
    "IDENTITY_TENANT_PLACEHOLDER",
    "VIEWER_STATE_REACH",
    "IdentityActor",
    "IdentityProvider",
    "IdentityTriple",
    "ShareAccessStateFrame",
    "ShareRpcActor",
    "ShareRpcActorBase",
    "identity_from_key",
    "identity_key_of",
    "normalize_identity",
    "parse_share_access_state",
    "require_identity_tenant",
]
