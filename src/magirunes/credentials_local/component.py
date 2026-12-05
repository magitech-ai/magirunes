"""Animas component entry point for the local credential provider."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

from animas import Context

from magirunes.credentials_local.provider import (
    LocalCredentialProvider,
    resolve_spec,
)


def _publish_changes(
    provider: LocalCredentialProvider,
    credentials: Any,
    refs: set[str],
    records: set[str],
) -> None:
    """Hot-publish folded-in disk state into the service's own tables."""
    for name in refs:
        value = provider.refs.get(name)
        if credentials._stored.get(name) == value:
            continue  # the service already published this value
        if value is None:
            credentials._stored.pop(name, None)
        else:
            credentials._stored[name] = value
        credentials.ctx.emit("credentials/reference-updated", name)
    for key in records:
        stored = credentials._records.get(key)
        record_value = provider.records.get(key)
        if stored == record_value:
            continue
        if record_value is None:
            credentials._records.pop(key, None)
        else:
            credentials._records[key] = dict(record_value)
        credentials.ctx.emit("credentials/record-updated", key)


async def apply(
    ctx: Context, config: Mapping[str, Any] | None = None, **kwargs: Any
) -> None:
    """Mount a file-backed provider on the existing credential service.

    Animas passes a fiber's config as the second positional argument; direct
    callers may still pass keyword arguments.
    """
    options = dict(config) if isinstance(config, Mapping) else dict(kwargs)
    credentials = ctx.get("credentials", None, strict=False)
    if credentials is None:
        raise RuntimeError("credentials-local: the credentials service is not mounted")
    provider = LocalCredentialProvider(resolve_spec(options))
    provider._on_change = lambda refs, records: _publish_changes(
        provider, credentials, refs, records
    )

    def on_reference(ref: Any) -> None:
        name = str(ref)
        value = credentials._stored.get(name)
        if provider.refs.get(name) == value:
            return
        if value is None:
            provider.unset_ref(ref)
        else:
            provider.set_ref(ref, value)

    def on_record(key: Any) -> None:
        name = str(key)
        value = credentials._records.get(name)
        if provider.records.get(name) == value:
            return
        provider.save_record(name, value)

    def setup() -> Callable[[], None]:
        # Hydrate the service's own tables so unset/delete_record emit their
        # events for credentials that came from the document.
        credentials._stored.update(provider.refs)
        credentials._records.update(
            {key: dict(value) for key, value in provider.records.items()}
        )
        release = credentials.set_provider(provider)  # type: ignore[arg-type]
        ref_disposer = ctx.on("credentials/reference-updated", on_reference)
        record_disposer = ctx.on("credentials/record-updated", on_record)
        provider.start_watching()

        def cleanup() -> None:
            provider.stop_watching()
            ref_disposer()
            record_disposer()
            release()

        return cleanup

    ctx.effect(setup)


apply.inject = ["credentials"]  # type: ignore[attr-defined]
