"""Co-mount probe for ctx service-name collisions between magirunes and magimoire.

Verifies that, after renaming the magirunes services to distinct names, a magimoire
base service and the renamed magirunes service can mount side-by-side in one
context, both ACTIVE and resolvable via ``has()``/``get()``.

Includes a counterfactual showing that mounting both under the *base* name loses
one service (last-wins overwrite) — the silent-dead collision this fix resolves.
"""

from __future__ import annotations

from types import SimpleNamespace

from animas import Context, FiberState
from animas.schema import Schema
from magimoire.attachments.service import (
    AttachmentStore as BaseAttachmentStore,
)
from magimoire.attachments.service import (
    apply as apply_base_attachments,
)
from magimoire.context.settings import SettingsService as BaseSettingsService
from magimoire.context.settings import apply as apply_base_settings
from magimoire.sandbox.service import (
    SandboxService as BaseSandboxService,
)
from magimoire.sandbox.service import (
    apply as apply_base_sandbox,
)

from magirunes.attachment_local.component import apply as apply_attachment_local
from magirunes.attachment_local.service import LocalAttachmentStore
from magirunes.sandbox.component import apply as apply_sandbox
from magirunes.sandbox.ladder import SandboxService as RunesSandboxService
from magirunes.settings.component import apply as apply_settings
from magirunes.settings.service import SettingsService as RunesSettingsService


def _impl_state(ctx: Context, name: str) -> FiberState | None:
    impl = ctx.reflect.store.get(name)
    if impl is None or impl.fiber is None:
        return None
    return impl.fiber.state


async def test_attachment_co_mount_both_active(tmp_path) -> None:
    base_root = tmp_path / "base"
    runes_root = tmp_path / "runes"
    ctx = Context()
    apply_base_attachments(ctx, {"root": str(base_root)})
    await apply_attachment_local(ctx, home=str(runes_root))
    assert ctx.has("attachments")
    assert ctx.has("attachmentLocal")
    assert _impl_state(ctx, "attachments") == FiberState.ACTIVE
    assert _impl_state(ctx, "attachmentLocal") == FiberState.ACTIVE
    assert isinstance(ctx.get("attachments"), BaseAttachmentStore)
    assert isinstance(ctx.get("attachmentLocal"), LocalAttachmentStore)


async def test_sandbox_co_mount_both_active(tmp_path) -> None:
    ctx = Context()
    apply_base_sandbox(ctx, {})
    apply_sandbox(ctx)
    await ctx.flush()
    assert ctx.has("sandbox")
    assert ctx.has("sandboxLadder")
    assert _impl_state(ctx, "sandbox") == FiberState.ACTIVE
    assert _impl_state(ctx, "sandboxLadder") == FiberState.ACTIVE
    assert isinstance(ctx.get("sandbox"), BaseSandboxService)
    assert isinstance(ctx.get("sandboxLadder"), RunesSandboxService)


async def test_settings_co_mount_both_active(tmp_path) -> None:
    ctx = Context()
    ctx.provide("configEditor", SimpleNamespace(entries=lambda: []))
    apply_base_settings(ctx)
    await apply_settings(ctx, schemas={"demo": Schema("object")})
    assert ctx.has("settings")
    assert ctx.has("settingsForms")
    assert _impl_state(ctx, "settings") == FiberState.ACTIVE
    assert _impl_state(ctx, "settingsForms") == FiberState.ACTIVE
    assert isinstance(ctx.get("settings"), BaseSettingsService)
    assert isinstance(ctx.get("settingsForms"), RunesSettingsService)
    assert ctx.get("settingsForms").namespaces() == ["demo"]


def test_base_names_collide_last_wins() -> None:
    """Counterfactual: two services under one base name -> last-wins, one lost."""
    ctx = Context()
    apply_base_sandbox(ctx, {})
    assert isinstance(ctx.get("sandbox"), BaseSandboxService)
    # Old behaviour: magirunes registered the same base name "sandbox" -> the
    # reflect store entry is overwritten (last-wins), so the base service is lost.
    runes = RunesSandboxService(ctx, {})  # also registers "sandboxLadder", harmless
    ctx.reflect.provide("sandbox", runes)
    assert isinstance(ctx.get("sandbox"), RunesSandboxService)
    assert not isinstance(ctx.get("sandbox"), BaseSandboxService)
