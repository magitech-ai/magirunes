"""Animas component entry point for the Kilo Code CLI model provider."""

from __future__ import annotations

from typing import Any

from animas import Context

from magirunes.providers.kilo.provider import (
    DEFAULT_AGENT,
    DEFAULT_MODEL,
    KiloAdapter,
    KiloProvider,
)


def apply(
    ctx: Context,
    config: dict[str, Any] | None = None,
    **kwargs: Any,
) -> None:
    """Mount the keyless Kilo provider onto ``ctx.llm``.

    ``kilo-auto/free`` routes to a free model with no API key. A deployment may
    pin any of Kilo's 404 published model ids instead.

    Accepts a config dict (passed positionally by Animas on fiber mount) merged
    with keyword arguments, so ``apply(ctx, {"model": "..."})`` and
    ``apply(ctx, model="...")`` behave identically.
    """
    cfg = {**(config or {}), **kwargs}
    model = cfg.get("model", DEFAULT_MODEL)
    binary = cfg.get("binary", "kilo")
    timeout_seconds = cfg.get("timeout_seconds", 120.0)
    agent = cfg.get("agent", DEFAULT_AGENT)
    release_provider = ctx.llm.register_provider(
        "kilo",
        KiloProvider(
            model=model,
            binary=binary,
            timeout_seconds=timeout_seconds,
            agent=agent,
        ),
    )
    # The unified turn engine dispatches through an adapter, not the legacy
    # provider object; both are registered under the same provider id.
    release_adapter = ctx.llm.register_adapter(
        ["kilo"],
        KiloAdapter(binary=binary, timeout_seconds=timeout_seconds, agent=agent),
    )

    def _teardown() -> None:
        release_adapter()
        release_provider()

    ctx.effect(lambda: _teardown)


apply.inject = ["llm"]  # type: ignore[attr-defined]
