"""Comprehensive unit tests for Python/uv PluginManager (100% coverage)."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest
from animas import Context
from magimoire import create_harness
from magimoire.components.service import ComponentService

from magirunes.plugin_manager import (
    BundleRecord,
    InvalidInstallSpecError,
    ManagementFailure,
    PluginManager,
    PluginManagerError,
    RemoteError,
    bundle_catalog_entry,
    classify_spec,
    classify_uv_failure,
    human_title,
    load_component_manifest,
    official_bundles,
    run_uv_install,
)
from magirunes.plugin_manager import service as svc_mod
from magirunes.plugin_manager.component import apply as apply_plugin_manager
from magirunes.plugin_manager.types import management_error


def _write_plugin(
    directory: Path,
    name: str,
    *,
    readme: str | None = None,
    broken: bool = False,
) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "manifest.json").write_text(
        json.dumps(
            {
                "name": name,
                "version": "1.2.3",
                "description": f"{name} plugin",
                "entry_point": "component.py:apply",
                "types": ["Tool"],
            }
        ),
        encoding="utf-8",
    )
    body = (
        "def apply(ctx):\n    raise RuntimeError('boom')\n"
        if broken
        else "def apply(ctx):\n    ctx.provide('demo_mounted', True)\n"
    )
    (directory / "component.py").write_text(body, encoding="utf-8")
    if readme is not None:
        (directory / "README.md").write_text(readme, encoding="utf-8")
    return directory


def test_types_and_catalog_helpers(tmp_path: Path) -> None:
    err = PluginManagerError("bad", "PLUGIN_MANAGER_UNAVAILABLE")
    assert err.code == "PLUGIN_MANAGER_UNAVAILABLE"
    remote = RemoteError("code", "msg", extra=1)
    assert remote.details == {"extra": 1}
    assert management_error(ManagementFailure("not-bundle")) == {"code": "not-bundle"}
    assert management_error(ManagementFailure("not-bundle", "detail")) == {
        "code": "not-bundle",
        "diagnostic": "detail",
    }
    assert management_error(RuntimeError("oops")) == {
        "code": "operation-error",
        "diagnostic": "oops",
    }
    assert human_title("mcp-manager") == "MCP Manager"
    row = bundle_catalog_entry({"name": "demo-tool", "enabled": True})
    assert row == {
        "name": "demo-tool",
        "title": "Demo Tool",
        "description": "",
        "enabled": True,
    }
    assert classify_spec("my-pkg==1.0.0") == "pypi"
    assert classify_spec("git+https://example.com/repo.git") == "git"
    assert classify_spec("./local") == "path"
    assert classify_spec(r"C:\plugins\local") == "path"
    assert classify_spec("C:/plugins/local") == "path"
    assert classify_spec(r"\\server\share\local") == "path"
    assert classify_spec(r".\local") == "path"
    assert classify_spec(r"..\local") == "path"
    with pytest.raises(InvalidInstallSpecError):
        classify_spec("   ")
    with pytest.raises(InvalidInstallSpecError):
        classify_spec("bad spec with spaces")
    with pytest.raises(InvalidInstallSpecError):
        classify_spec("@@@invalid")

    assert classify_uv_failure("", timed_out=False, missing=True) == "uv-missing"
    assert classify_uv_failure("", timed_out=True, missing=False) == "timeout"
    assert (
        classify_uv_failure("No solution found", timed_out=False, missing=False)
        == "not-found"
    )
    assert (
        classify_uv_failure("Permission denied", timed_out=False, missing=False)
        == "permission"
    )
    assert (
        classify_uv_failure("failed to download", timed_out=False, missing=False)
        == "network"
    )
    assert (
        classify_uv_failure("weird error", timed_out=False, missing=False)
        == "operation-error"
    )

    # load_component_manifest skips invalid JSON, non-dict, invalid schema
    bad_dir = tmp_path / "bad"
    (bad_dir / "a").mkdir(parents=True)
    (bad_dir / "a" / "manifest.json").write_text("{bad", encoding="utf-8")
    (bad_dir / "b").mkdir(parents=True)
    (bad_dir / "b" / "manifest.json").write_text("[]", encoding="utf-8")
    (bad_dir / "c").mkdir(parents=True)
    (bad_dir / "c" / "manifest.json").write_text('{"name": 1}', encoding="utf-8")
    assert load_component_manifest(bad_dir) is None
    _write_plugin(bad_dir / "d", "valid-one")
    found = load_component_manifest(bad_dir)
    assert found is not None and found.name == "valid-one"


@pytest.mark.asyncio
async def test_run_uv_install_branches(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    res_missing = await run_uv_install(
        "pkg", tmp_path / "t", uv_command="definitely-missing-uv-bin"
    )
    assert res_missing["kind"] == "uv-missing"

    fake_uv = tmp_path / "fake-uv"
    fake_uv.write_text("#!/bin/sh\necho ok\n", encoding="utf-8")
    fake_uv.chmod(0o755)

    class _Proc:
        def __init__(self, code: int, out: bytes, slow: bool = False) -> None:
            self.returncode = code
            self._out = out
            self._slow = slow
            self.killed = False

        async def communicate(self) -> tuple[bytes, bytes]:
            if self._slow and not self.killed:
                await asyncio.sleep(5)
            return self._out, b""

        def kill(self) -> None:
            self.killed = True
            self.returncode = -9

    async def fake_exec_ok(*_a: Any, **_k: Any) -> _Proc:
        return _Proc(0, b"installed")

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_exec_ok)
    ok = await run_uv_install(
        "pkg",
        tmp_path / "t1",
        uv_command=str(fake_uv),
        index_url="https://pypi.org/simple",
    )
    assert ok["exitCode"] == 0 and "kind" not in ok

    async def fake_exec_fail(*_a: Any, **_k: Any) -> _Proc:
        return _Proc(1, b"No solution found")

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_exec_fail)
    fail = await run_uv_install("pkg", tmp_path / "t2", uv_command=str(fake_uv))
    assert fail["kind"] == "not-found"

    async def fake_exec_timeout(*_a: Any, **_k: Any) -> _Proc:
        return _Proc(0, b"", slow=True)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_exec_timeout)
    to = await run_uv_install(
        "pkg", tmp_path / "t3", uv_command=str(fake_uv), timeout_seconds=0.01
    )
    assert to["timedOut"] is True and to["kind"] == "timeout"


@pytest.mark.asyncio
async def test_live_official_bundles_enable_disable_and_restart(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Enabling kilo-cli & liveshare bundles mounts live and persists."""
    monkeypatch.setenv("MAGIMOIRE_HOME", str(tmp_path))
    monkeypatch.setenv("MAGI_LIVESHARE_OWNER_TOKEN", "owner-tok-1")
    monkeypatch.setenv("MAGI_LIVESHARE_RELAY_URL", "http://127.0.0.1:9")
    ctx = create_harness(storage_dir=tmp_path / "sessions")
    await ctx.flush()
    profile_root = tmp_path / "profile"
    await apply_plugin_manager(ctx, root=str(profile_root))
    pm: PluginManager = ctx.pluginManager

    # Starts empty: zero mounted model providers, zero liveshare!
    assert ctx.llm.list_providers() == []
    assert ctx.get("liveshareOwner", None, strict=False) is None
    bundles = await pm.list_bundles()
    by_name = {b["name"]: b for b in bundles}
    assert by_name["kilo-cli"]["enabled"] is False
    assert by_name["kilo-cli"]["listedByDefault"] is True
    # Liveshare is 1 multi-component Bundle with listedByDefault=False
    assert by_name["liveshare"]["listedByDefault"] is False
    assert by_name["liveshare"]["components"] == ["liveshare-owner"]
    assert "liveshare-owner" not in by_name

    # Enable kilo-cli -> mounts live onto ctx.llm + writes pyproject.toml!
    en = await pm.set_bundle_enabled("kilo-cli", True)
    assert en["changed"] is True and en["application"] == "applied"
    assert any(p["id"] == "kilo-cli" for p in ctx.llm.list_providers())
    assert (profile_root / "pyproject.toml").is_file()
    # Live state reported in list_bundles & idempotent init() when already mounted
    live_by_name = {b["name"]: b for b in await pm.list_bundles()}
    assert live_by_name["kilo-cli"]["state"] == "active"
    await pm.init()

    # Enable default-hidden liveshare bundle -> mounts ctx.liveshareOwner live!
    ls_en = await pm.install_bundle("liveshare", enabled=True)
    assert ls_en["enabled"] is True and ls_en["bundle"] == "liveshare"
    assert ctx.get("liveshareOwner", None, strict=False) is not None
    # Disabling liveshare unmounts it cleanly
    await pm.set_bundle_enabled("liveshare", False)

    # Idempotent re-enable
    en2 = await pm.set_bundle_enabled("kilo-cli", True)
    assert en2["changed"] is False

    # Restart restores enabled bundles from pyproject.toml!
    ctx2 = create_harness(storage_dir=tmp_path / "sessions2")
    await ctx2.flush()
    await apply_plugin_manager(ctx2, root=str(profile_root))
    assert any(p["id"] == "kilo-cli" for p in ctx2.llm.list_providers())

    # Disable kilo-cli -> unmounts live from ctx.llm!
    dis = await pm.set_bundle_enabled("kilo-cli", False)
    assert dis["changed"] is True and dis["application"] == "applied"
    assert ctx.llm.list_providers() == []

    # Idempotent re-disable
    dis2 = await pm.set_bundle_enabled("kilo-cli", False)
    assert dis2["changed"] is False

    # Install official bundle by name (no uv run) with enabled=False and enabled=True
    off_no_en = await pm.install_bundle("kilo-cli", enabled=False)
    assert off_no_en["enabled"] is False and off_no_en["bundle"] == "kilo-cli"
    off_en = await pm.install_bundle("kilo-cli", enabled=True)
    assert off_en["enabled"] is True and any(
        p["id"] == "kilo-cli" for p in ctx.llm.list_providers()
    )
    await pm.set_bundle_enabled("kilo-cli", False)

    # Cannot remove official bundle
    rem_official = await pm.remove_bundle("kilo-cli")
    assert rem_official["error"]["code"] == "not-removable"


@pytest.mark.asyncio
async def test_local_uv_install_remove_plugin_toggle_and_edge_cases(  # noqa: PLR0915
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ctx = create_harness(storage_dir=tmp_path / "sessions")
    await ctx.flush()
    with pytest.raises(PluginManagerError):
        PluginManager(ctx, {})

    profile_root = tmp_path / "profile"
    pm = PluginManager(
        ctx, {"root": str(profile_root), "catalogRoot": str(tmp_path / "empty_cat")}
    )
    await pm.init()

    # Empty / invalid spec
    assert (await pm.install_bundle("   "))["error"]["code"] == "invalid-spec"
    assert (await pm.install_bundle("bad spec"))["error"]["code"] == "invalid-spec"
    # Unknown bundle enable & remove & detail
    assert (await pm.set_bundle_enabled("ghost", True))["error"][
        "code"
    ] == "unknown-plugin"
    assert (await pm.remove_bundle("ghost"))["error"]["code"] == "unknown-plugin"
    with pytest.raises(RemoteError):
        await pm.read_bundle_detail("ghost")

    # Local missing dir & dir without manifest
    assert (await pm.install_bundle(str(tmp_path / "nope")))["error"][
        "code"
    ] == "not-bundle"
    empty_src = tmp_path / "empty_src"
    empty_src.mkdir()
    assert (await pm.install_bundle(str(empty_src)))["error"]["code"] == "not-bundle"

    # Local valid plugin install, detail (readme + no readme), duplicate refusal, remove
    src = _write_plugin(tmp_path / "local_plug", "local-plug", readme="# Local Plug\n")
    inst = await pm.install_bundle(str(src), enabled=True)
    assert inst["application"] == "applied" and inst["bundle"] == "local-plug"
    assert ctx.get("demo_mounted", None, strict=False) is True
    assert (await pm.install_bundle(str(src)))["error"]["code"] == "already-installed"
    detail = await pm.read_bundle_detail("local-plug")
    assert detail["status"] == "ok" and "Local Plug" in detail["markdown"]
    assert (await pm.remove_bundle("local-plug"))["removed"] is True

    # Install local without enabling + no README detail
    src2 = _write_plugin(tmp_path / "local_plug2", "local-plug2")
    inst2 = await pm.install_bundle(str(src2), enabled=False)
    assert inst2["enabled"] is False
    detail2 = await pm.read_bundle_detail("local-plug2")
    assert detail2["status"] == "none"

    # Broken component fails cleanly on enable
    broken_src = _write_plugin(tmp_path / "broken_plug", "broken-plug", broken=True)
    await pm.install_bundle(str(broken_src), enabled=False)

    def _boom(_self: Any, *_a: Any, **_k: Any) -> Any:
        raise RuntimeError("mount exploded")

    monkeypatch.setattr(ComponentService, "mount_component", _boom)
    broken_en = await pm.set_bundle_enabled("broken-plug", True)
    assert broken_en["application"] == "failed"
    monkeypatch.undo()

    # uv install path: failure, no-manifest rollback, success, duplicate

    async def fake_uv_fail(*_a: Any, **_k: Any) -> dict[str, Any]:
        return {
            "exitCode": 1,
            "output": "No solution found",
            "kind": "not-found",
            "timedOut": False,
        }

    monkeypatch.setattr(svc_mod, "run_uv_install", fake_uv_fail)
    assert (await pm.install_bundle("missing-pypi-pkg"))["application"] == "failed"

    async def fake_uv_no_manifest(
        _spec: str, target: Path, **_k: Any
    ) -> dict[str, Any]:
        (target / "plain.py").write_text("x = 1\n", encoding="utf-8")
        return {"exitCode": 0, "output": "ok", "timedOut": False}

    monkeypatch.setattr(svc_mod, "run_uv_install", fake_uv_no_manifest)
    assert (await pm.install_bundle("plain-pkg"))["error"]["code"] == "not-bundle"

    async def fake_uv_ok(_spec: str, target: Path, **_k: Any) -> dict[str, Any]:
        _write_plugin(target / "pkg", "uv-plug")
        return {"exitCode": 0, "output": "ok", "timedOut": False}

    monkeypatch.setattr(svc_mod, "run_uv_install", fake_uv_ok)
    uv_res = await pm.install_bundle("uv-plug-pkg", {"enabled": True})
    assert uv_res["application"] == "applied" and uv_res["bundle"] == "uv-plug"
    assert (await pm.install_bundle("uv-plug-pkg"))["error"][
        "code"
    ] == "already-installed"
    assert (await pm.remove_bundle("uv-plug"))["removed"] is True
    uv_res_off = await pm.install_bundle("uv-plug-pkg", {"enabled": False})
    assert uv_res_off["application"] == "applied" and uv_res_off["enabled"] is False
    assert (await pm.remove_bundle("uv-plug"))["removed"] is True

    # Plugin row toggle: protected refused, unknown refused, non-protected toggled live
    plugins = await pm.list_plugins()
    assert any(
        p["entryId"] == "llm" and p.get("readOnlyReason") == "management-required"
        for p in plugins
    )
    assert (await pm.set_plugin_enabled("llm", False))["error"][
        "code"
    ] == "management-required"
    assert (await pm.set_plugin_enabled("does-not-exist", False))["error"][
        "code"
    ] == "unknown-plugin"
    toggled_off = await pm.set_plugin_enabled("tool-todo", False)
    assert toggled_off["application"] == "applied" and toggled_off["enabled"] is False
    toggled_on = await pm.set_plugin_enabled("tool-todo", True)
    assert toggled_on["application"] == "applied" and toggled_on["enabled"] is True

    # Version exemptions grant/revoke/refusal/corrupt file
    assert (await pm.set_version_exemption("a@1.0", "0.3.0", True, False))[
        "application"
    ] == "failed"
    assert (await pm.set_version_exemption("a@1.0", "0.3.0", True, True))[
        "changed"
    ] is True
    assert (await pm.set_version_exemption("a@1.0", "0.3.0", True, True))[
        "changed"
    ] is False
    assert (await pm.set_version_exemption("a@1.0", "0.3.0", True, True))[
        "application"
    ] == "applied"
    await pm.set_version_exemption("a@1.0", "0.4.0", True, True)
    assert (await pm.set_version_exemption("a@1.0", "0.3.0", False))["changed"] is True
    assert (await pm.set_version_exemption("a@1.0", "0.4.0", False))["changed"] is True
    assert (await pm.set_version_exemption("a@1.0", "0.4.0", False))["changed"] is False
    (profile_root / "compatibility.json").write_text("{corrupt", encoding="utf-8")
    assert pm.list_version_exemptions()["exemptions"] == {}

    # Corrupt sources.json & pyproject.toml + missing selected bundle
    pm._sources_file.write_text("{bad", encoding="utf-8")
    assert pm._read_sources() == {}
    (profile_root / "pyproject.toml").write_text("", encoding="utf-8")
    assert pm._read_enabled_bundles() == []
    (profile_root / "pyproject.toml").write_text(
        '[tool.magi.profile]\nbundles = ["missing-selected"]\n', encoding="utf-8"
    )
    listed_missing = await pm.list_bundles()
    assert any(
        b["name"] == "missing-selected" and b["error"]["code"] == "unknown-plugin"
        for b in listed_missing
    )
    await pm.init()  # skips missing-selected cleanly
    (profile_root / "pyproject.toml").write_text("not valid toml [[[", encoding="utf-8")
    with pytest.raises(PluginManagerError):
        pm._read_enabled_bundles()
    pm._write_enabled_bundles([])
    assert pm._read_enabled_bundles() == []
    # Non-dir file and empty dir inside installed/ are ignored
    (profile_root / "installed" / "stray.txt").write_text("hi", encoding="utf-8")
    (profile_root / "installed" / "empty-sub").mkdir(exist_ok=True)
    assert "stray.txt" not in pm._installed_bundles()
    # Re-enabling missing-selected exercises record is None branch
    (profile_root / "pyproject.toml").write_text(
        '[tool.magi.profile]\nbundles = ["missing-selected"]\n', encoding="utf-8"
    )
    assert (await pm.set_bundle_enabled("missing-selected", True))["changed"] is False
    # Unmounting unmounted bundle with components service present is a no-op
    await pm._unmount_bundle(None, "not-currently-mounted")
    # Removing an installed component that has no entry in .sources.json
    pm._sources_file.unlink(missing_ok=True)
    assert (await pm.remove_bundle("local-plug2"))["removed"] is True
    # Revoking a non-present version exercises elif False branch
    assert (await pm.set_version_exemption("a@1.0", "9.9.9", False))["changed"] is False
    # Missing loader/components context branches
    bare = Context()
    pm_bare = PluginManager(
        bare,
        {"root": str(tmp_path / "bare"), "catalogRoot": str(tmp_path / "empty_cat")},
    )
    await pm_bare.init()
    assert await pm_bare.list_plugins() == []
    assert (await pm_bare.set_plugin_enabled("x", True))["error"]["code"] == (
        "unknown-plugin"
    )
    dummy_rec = BundleRecord(
        name="d",
        title="D",
        version="0.1.0",
        description="",
        kind="tool",
        experimental=False,
        listed_by_default=True,
        components=(load_component_manifest(src),),  # type: ignore[arg-type]
    )
    await pm_bare._mount_bundle(dummy_rec)
    await pm_bare._unmount_bundle(dummy_rec, "d")
    # Scan hidden/malformed bundle.yaml directories cleanly
    cat = tmp_path / "cat_edge"
    (cat / ".hidden").mkdir(parents=True)
    (cat / ".hidden" / "bundle.yaml").write_text("name: hidden\n", encoding="utf-8")
    (cat / "bad").mkdir(parents=True)
    (cat / "bad" / "bundle.yaml").write_text("not_a_dict\n", encoding="utf-8")
    assert official_bundles(cat) == {}


@pytest.mark.asyncio
async def test_official_bundle_python_deps_auto_install(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Official bundles declaring python_deps auto-install missing specs via uv."""
    cat = tmp_path / "cat"
    plug = cat / "voice"
    plug.mkdir(parents=True)
    (plug / "manifest.json").write_text(
        json.dumps(
            {
                "name": "voice-demo",
                "version": "0.1.0",
                "description": "Voice demo",
                "entry_point": "component.py:apply",
                "types": ["Service"],
                "python_deps": [
                    "git+https://github.com/magitech-ai/fake_dep.git",
                    "already-installed-pkg",
                ],
            }
        ),
        encoding="utf-8",
    )
    (plug / "component.py").write_text(
        "def apply(ctx):\n    ctx.provide('voice_demo_ok', True)\n",
        encoding="utf-8",
    )

    ctx = create_harness(storage_dir=tmp_path / "sessions")
    await ctx.flush()
    profile_root = tmp_path / "profile"
    pm = PluginManager(ctx, {"root": str(profile_root), "catalogRoot": str(cat)})

    # 1. Invalid spec or missing dep check unit coverage
    assert pm._dep_installed("!!!") is False
    monkeypatch.setattr(
        pm,
        "_dep_installed",
        staticmethod(lambda s: s == "already-installed-pkg"),
    )

    # 2. Failed uv install fails closed without mounting
    async def fake_uv_fail(*_a: Any, **_k: Any) -> dict[str, Any]:
        return {
            "exitCode": 1,
            "output": "network error",
            "kind": "network",
            "timedOut": False,
        }

    monkeypatch.setattr(svc_mod, "run_uv_install", fake_uv_fail)
    failed = await pm.set_bundle_enabled("voice-demo", True)
    assert failed["application"] == "failed"
    assert ctx.get("voice_demo_ok", None, strict=False) is None

    # 3. Successful uv install writes into installed/_deps, adds to sys.path, mounts
    installed_specs: list[tuple[str, Path]] = []

    async def fake_uv_ok(spec: str, target: Path, **_k: Any) -> dict[str, Any]:
        installed_specs.append((spec, target))
        target.mkdir(parents=True, exist_ok=True)
        (target / "fake_dep.py").write_text("OK = True\n", encoding="utf-8")
        return {"exitCode": 0, "output": "ok", "timedOut": False}

    monkeypatch.setattr(svc_mod, "run_uv_install", fake_uv_ok)
    ok = await pm.set_bundle_enabled("voice-demo", True)
    assert ok["application"] == "applied"
    assert ctx.get("voice_demo_ok", None, strict=False) is True
    assert len(installed_specs) == 1
    assert installed_specs[0][1].name == "_deps"
    assert str(installed_specs[0][1]) in svc_mod.sys.path

    # _deps directory is never treated as a bundle; pythonDeps is listed
    listed = {b["name"]: b for b in await pm.list_bundles()}
    assert "_deps" not in listed
    assert listed["voice-demo"]["pythonDeps"] == [
        "git+https://github.com/magitech-ai/fake_dep.git",
        "already-installed-pkg",
    ]
    await pm.init()

    # autoInstallDeps=False skips uv install cleanly
    pm_no_auto = PluginManager(
        ctx,
        {
            "root": str(tmp_path / "profile2"),
            "catalogRoot": str(cat),
            "autoInstallDeps": False,
        },
    )
    assert (
        await pm_no_auto._ensure_bundle_python_deps(pm._resolve_bundle("voice-demo"))
        is None
    )  # type: ignore[arg-type]

    # Empty python_deps string is ignored; real _dep_installed works for pytest
    assert PluginManager._dep_installed("pytest>=1.0") is True
    assert PluginManager._dep_installed("definitely_missing_pkg_xyz") is False
    assert (
        PluginManager._dep_installed(
            "git+https://github.com/org/definitely_missing_xyz.git"
        )
        is False
    )
    empty_rec = BundleRecord(
        name="e",
        title="E",
        version="0.1",
        description="",
        kind="tool",
        experimental=False,
        listed_by_default=True,
        components=(
            load_component_manifest(plug),  # type: ignore[arg-type]
        ),
    )
    empty_rec.components[0].python_deps = ["   "]
    assert pm._missing_python_deps(empty_rec) == []


@pytest.mark.asyncio
async def test_dep_installed_egg_no_match_and_list_bundles_source_branch(
    tmp_path: Path,
) -> None:
    """Cover _dep_installed #egg= no-match branch and list_bundles name in sources."""
    ctx = create_harness(storage_dir=tmp_path / "sessions")
    await ctx.flush()
    pm = PluginManager(ctx, {"root": str(tmp_path / "profile")})
    await pm.init()

    # _dep_installed with #egg= but regex no-match -> falls through to line 154
    # URL with #egg= that doesn't match _REQ_NAME_RE (starts with non-alphanumeric)
    assert pm._dep_installed("https://example.com/pkg#egg=!invalid") is False
    assert pm._dep_installed("https://example.com/pkg#egg=-invalid") is False
    assert pm._dep_installed("https://example.com/pkg#egg=.invalid") is False
    # URL with #egg= that matches
    assert (
        pm._dep_installed("https://example.com/pkg#egg=valid_pkg") is False
    )  # not installed

    # list_bundles with name in sources -> covers branch 387
    # Enable a bundle via pyproject.toml (so it's in enabled_set) and add to sources
    pm._write_enabled_bundles(["test-bundle"])
    pm._write_sources({"test-bundle": "git+https://example.com/test.git"})
    bundles = await pm.list_bundles()
    # The test-bundle should appear in the list with source
    found = [b for b in bundles if b["name"] == "test-bundle"]
    assert len(found) == 1
    assert found[0]["source"] == "git+https://example.com/test.git"
    # State should be "inactive" (not installed, not mounted)
    assert found[0]["state"] == "inactive"
