"""Python/uv profile plugin and bundle management service.

Manages `~/.magimoire/profiles/<name>/{pyproject.toml, animas.patch.yaml, installed/,
compatibility.json}` with first-class multi-component Bundles, live Animas
fiber mounting via `ctx.components` and `ctx.loader`, and third-party installs
via `uv pip install` (zero npm/pnpm).
"""

from __future__ import annotations

import importlib
import importlib.metadata
import importlib.util
import json
import re
import shutil
import sys
import tempfile
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from animas import Context, Service
from magimoire import __version__
from magimoire.profiles.launcher import (
    MANIFEST_FILE,
    PROFILE_FILE,
    read_profile_manifest,
    upsert_profile_row,
    write_profile_manifest,
)

from magirunes.plugin_manager.catalog import (
    FEATURED_BUNDLES,
    PROTECTED_ENTRY_IDS,
    BundleRecord,
    human_title,
    official_bundles,
)
from magirunes.plugin_manager.types import (
    ChangeResultDict,
    InvalidInstallSpecError,
    ManagementFailure,
    PluginManagerError,
    RemoteError,
    Stage,
    management_error,
)
from magirunes.plugin_manager.uv_runner import (
    DEFAULT_TIMEOUT_SECONDS,
    DEFAULT_UV_COMMAND,
    classify_spec,
    load_component_manifest,
    run_uv_install,
)

COMPATIBILITY_FILE = "compatibility.json"
INSTALLED_DIR = "installed"
DEPS_DIR = "_deps"
CHANGED_EVENT = "plugin-manager/changed"
OPERATION_EVENT = "plugin-manager/operation"
_REQ_NAME_RE = re.compile(r"^\s*([A-Za-z0-9][A-Za-z0-9._-]*)")


def _atomic_write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


class PluginManager(Service):
    """Profile-backed plugin manager (`ctx.pluginManager`) using Python + uv."""

    def __init__(self, ctx: Context, config: Mapping[str, Any] | None = None) -> None:
        super().__init__(ctx, "pluginManager")
        cfg = dict(config or {})
        raw_root = cfg.get("root")
        if not raw_root:
            raise PluginManagerError(
                "plugin-manager requires a profile root directory",
                "PLUGIN_MANAGER_UNAVAILABLE",
            )
        self.root = Path(str(raw_root))
        self._profile_name = str(cfg.get("profileName", self.root.name or "default"))
        self._uv_command = str(cfg.get("uvCommand", DEFAULT_UV_COMMAND))
        self._index_url: str | None = (
            str(cfg["indexUrl"]) if cfg.get("indexUrl") else None
        )
        self._timeout_seconds = float(
            cfg.get("timeoutSeconds", DEFAULT_TIMEOUT_SECONDS)
        )
        self._catalog_root: Path | None = (
            Path(str(cfg["catalogRoot"])) if cfg.get("catalogRoot") else None
        )
        self._runtime_version = str(cfg.get("runtimeVersion", __version__))
        self._protected = set(PROTECTED_ENTRY_IDS) | {
            str(item) for item in cfg.get("protected", ())
        }
        self._sources_file = self.root / INSTALLED_DIR / ".sources.json"
        self._auto_install_deps = bool(cfg.get("autoInstallDeps", True))

    async def init(self) -> None:
        """Mount every bundle enabled in this profile's pyproject.toml."""
        self._ensure_deps_on_sys_path()
        components = self.ctx.get("components", None, strict=False)
        if components is None:
            return
        for name in self._read_enabled_bundles():
            record = self._resolve_bundle(name)
            if record is None:
                continue
            for manifest in record.components:
                if components.get_component(manifest.name) is None:
                    components.mount_component(manifest)

    def _manifest_path(self) -> Path:
        return self.root / MANIFEST_FILE

    def _profile_path(self) -> Path:
        return self.root / PROFILE_FILE

    def _installed_root(self) -> Path:
        return self.root / INSTALLED_DIR

    def _deps_root(self) -> Path:
        return self._installed_root() / DEPS_DIR

    def _ensure_deps_on_sys_path(self) -> None:
        deps_dir = self._deps_root()
        if deps_dir.is_dir():
            deps_str = str(deps_dir)
            if deps_str not in sys.path:
                sys.path.insert(0, deps_str)

    @staticmethod
    def _dep_installed(spec: str) -> bool:
        cleaned = spec.strip()
        pkg_name = ""
        if "://" in cleaned:
            tail = (
                cleaned.split("#egg=")[-1]
                if "#egg=" in cleaned
                else cleaned.rstrip("/").rsplit("/", 1)[-1]
            )
            tail = tail.split("@", 1)[0].removesuffix(".git")
            match = _REQ_NAME_RE.match(tail)
            if match is not None:
                pkg_name = match.group(1)
        else:
            match = _REQ_NAME_RE.match(cleaned)
            if match is not None:
                pkg_name = match.group(1)
        if not pkg_name:
            return False
        try:
            importlib.metadata.distribution(pkg_name)
            return True
        except importlib.metadata.PackageNotFoundError:
            mod_name = pkg_name.replace("-", "_")
            return importlib.util.find_spec(mod_name) is not None

    def _missing_python_deps(self, record: BundleRecord) -> list[str]:
        missing: list[str] = []
        seen: set[str] = set()
        for manifest in record.components:
            for dep in manifest.python_deps:
                cleaned = dep.strip()
                if not cleaned or cleaned in seen:
                    continue
                seen.add(cleaned)
                if not self._dep_installed(cleaned):
                    missing.append(cleaned)
        return missing

    async def _ensure_bundle_python_deps(
        self, record: BundleRecord
    ) -> ChangeResultDict | None:
        self._ensure_deps_on_sys_path()
        missing = self._missing_python_deps(record)
        if not missing or not self._auto_install_deps:
            return None
        deps_dir = self._deps_root()
        for spec in missing:
            pkg_result = await run_uv_install(
                spec,
                deps_dir,
                uv_command=self._uv_command,
                index_url=self._index_url,
                timeout_seconds=self._timeout_seconds,
            )
            if pkg_result.get("exitCode", 1) != 0:
                return {
                    "changed": False,
                    "application": "failed",
                    "stage": "enable",
                    "target": record.name,
                    "enabled": True,
                    "packageResult": pkg_result,
                    "error": management_error(
                        ManagementFailure(
                            "operation-error",
                            pkg_result.get("output") or f"uv install failed for {spec}",
                        )
                    ),
                }
        self._ensure_deps_on_sys_path()
        importlib.invalidate_caches()
        return None

    def _compatibility_path(self) -> Path:
        return self.root / COMPATIBILITY_FILE

    def _read_enabled_bundles(self) -> list[str]:
        try:
            bundles, _ = read_profile_manifest(self._manifest_path())
        except Exception as exc:
            raise PluginManagerError(
                f"failed reading {self._manifest_path()}: {exc}",
                "PLUGIN_MANAGER_PROFILE_READ_FAILED",
                cause=exc,
            ) from exc
        return bundles

    def _write_enabled_bundles(self, names: list[str]) -> None:
        path = self._manifest_path()
        try:
            _, deps = read_profile_manifest(path)
        except Exception:
            deps = []
        write_profile_manifest(path, self._profile_name, names, deps)

    def _read_sources(self) -> dict[str, str]:
        if not self._sources_file.is_file():
            return {}
        try:
            raw = json.loads(self._sources_file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {}
        return {str(k): str(v) for k, v in raw.items()} if isinstance(raw, dict) else {}

    def _write_sources(self, sources: Mapping[str, str]) -> None:
        _atomic_write_json(self._sources_file, dict(sources))

    def _installed_bundles(self) -> dict[str, BundleRecord]:
        root = self._installed_root()
        if not root.is_dir():
            return {}
        found: dict[str, BundleRecord] = {}
        for child in sorted(root.iterdir()):
            if not child.is_dir() or child.name == DEPS_DIR:
                continue
            manifest = load_component_manifest(child)
            if manifest is not None:
                kind = manifest.types[0].lower() if manifest.types else "extension"
                found[manifest.name] = BundleRecord(
                    name=manifest.name,
                    title=human_title(manifest.name),
                    version=manifest.version,
                    description=manifest.description,
                    kind=kind,
                    experimental=False,
                    listed_by_default=True,
                    components=(manifest,),
                    path=manifest.path,
                )
        return found

    def _resolve_bundle(self, name: str) -> BundleRecord | None:
        installed = self._installed_bundles()
        if name in installed:
            return installed[name]
        return official_bundles(self._catalog_root).get(name)

    async def _mount_bundle(self, record: BundleRecord) -> None:
        components = self.ctx.get("components", None, strict=False)
        if components is None:
            return
        mounted_any = False
        for manifest in record.components:
            if components.get_component(manifest.name) is None:
                components.mount_component(manifest)
                mounted_any = True
        if mounted_any:
            await self.ctx.root.flush()

    async def _unmount_bundle(self, record: BundleRecord | None, name: str) -> None:
        components = self.ctx.get("components", None, strict=False)
        if components is None:
            return
        names = [m.name for m in record.components] if record is not None else [name]
        unmounted_any = False
        for comp_name in names:
            if components.get_component(comp_name) is not None:
                await components.unmount_component(comp_name)
                unmounted_any = True
        if unmounted_any:
            await self.ctx.root.flush()

    def _emit_change(self, stage: Stage, target: str, result: ChangeResultDict) -> None:
        self.ctx.emit(
            OPERATION_EVENT, {"stage": stage, "target": target, "result": result}
        )
        if result.get("changed"):
            self.ctx.emit(CHANGED_EVENT, {"stage": stage, "target": target})

    async def list_plugins(self) -> list[dict[str, Any]]:
        """List live Loader profile rows with protection metadata."""
        loader = self.ctx.get("loader", None, strict=False)
        if loader is None:
            return []
        rows: list[dict[str, Any]] = []
        for entry in loader.entries():
            entry_id = str(getattr(entry, "id", ""))
            module_name = str(getattr(entry, "name", ""))
            fiber = getattr(entry, "fiber", None)
            raw_phase = fiber.state.value.lower() if fiber is not None else None
            phase = None if raw_phase == "disposed" else raw_phase
            item: dict[str, Any] = {
                "entryId": entry_id,
                "moduleName": module_name,
                "enabled": not bool(getattr(entry, "disabled", False)),
                "phase": phase,
            }
            if entry_id in self._protected:
                item["readOnlyReason"] = "management-required"
            else:
                item["patchId"] = entry_id
            rows.append(item)
        return rows

    async def list_bundles(self) -> list[dict[str, Any]]:
        """List official shipped Bundles plus profile-installed third-party bundles."""
        enabled = self._read_enabled_bundles()
        enabled_set = set(enabled)
        official = official_bundles(self._catalog_root)
        installed = self._installed_bundles()
        sources = self._read_sources()
        components = self.ctx.get("components", None, strict=False)

        featured_rank = {name: idx for idx, name in enumerate(FEATURED_BUNDLES)}
        all_names = sorted(
            {*official, *installed, *enabled_set},
            key=lambda n: (featured_rank.get(n, 999), n),
        )
        bundles: list[dict[str, Any]] = []
        for name in all_names:
            is_official = name in official
            is_installed = name in installed
            is_enabled = name in enabled_set
            record = installed.get(name) or official.get(name)
            state = "inactive"
            if (
                record is not None
                and components is not None
                and hasattr(components, "get_component")
            ):
                states = [
                    mounted[1].state.value.lower()
                    for m in record.components
                    if (mounted := components.get_component(m.name)) is not None
                ]
                if states:
                    state = "failed" if "failed" in states else states[0]
            bundle: dict[str, Any] = {
                "name": name,
                "title": record.title if record else human_title(name),
                "version": record.version if record else "",
                "description": record.description if record else "",
                "kind": record.kind if record else "extension",
                "official": is_official,
                "optional": is_official,
                "experimental": record.experimental if record else False,
                "listedByDefault": record.listed_by_default if record else True,
                "installed": is_installed,
                "enabled": is_enabled,
                "removable": is_installed and not is_official,
                "availability": (
                    "profile"
                    if is_installed
                    else ("installation" if is_official else "missing")
                ),
                "state": state,
                "components": [m.name for m in record.components] if record else [],
            }
            if name in sources:
                bundle["source"] = sources[name]
            if record is not None:
                python_deps = [
                    dep
                    for manifest in record.components
                    for dep in manifest.python_deps
                ]
                if python_deps:
                    bundle["pythonDeps"] = python_deps
            if record is None:
                bundle["error"] = {
                    "code": "unknown-plugin",
                    "diagnostic": f"bundle {name} is selected but not installed",
                }
            bundles.append(bundle)
        return bundles

    async def set_plugin_enabled(
        self, entry_id: str, enabled: bool
    ) -> ChangeResultDict:
        """Enable or disable a Loader row live and persist to animas.patch.yaml."""
        loader = self.ctx.get("loader", None, strict=False)
        if loader is None:
            result: ChangeResultDict = {
                "changed": False,
                "application": "failed",
                "stage": "enable",
                "target": entry_id,
                "enabled": enabled,
                "error": management_error(ManagementFailure("unknown-plugin")),
            }
            self._emit_change("enable", entry_id, result)
            return result
        if entry_id in self._protected:
            result = {
                "changed": False,
                "application": "failed",
                "stage": "enable",
                "target": entry_id,
                "enabled": enabled,
                "error": management_error(ManagementFailure("management-required")),
            }
            self._emit_change("enable", entry_id, result)
            return result
        target_entry = next(
            (e for e in loader.entries() if getattr(e, "id", None) == entry_id), None
        )
        if target_entry is None:
            result = {
                "changed": False,
                "application": "failed",
                "stage": "enable",
                "target": entry_id,
                "enabled": enabled,
                "error": management_error(ManagementFailure("unknown-plugin")),
            }
            self._emit_change("enable", entry_id, result)
            return result
        if enabled:
            await loader.enable(entry_id)
        else:
            await loader.disable(entry_id)
        upsert_profile_row(self._profile_path(), entry_id, disabled=not enabled)
        result = {
            "changed": True,
            "application": "applied",
            "stage": "enable",
            "target": entry_id,
            "enabled": bool(enabled),
        }
        self._emit_change("enable", entry_id, result)
        return result

    async def set_bundle_enabled(self, name: str, enabled: bool) -> ChangeResultDict:
        """Enable or disable a bundle live and persist to pyproject.toml."""
        current = self._read_enabled_bundles()
        record = self._resolve_bundle(name)
        if enabled and name in current:
            if record is not None:
                await self._mount_bundle(record)
            return {
                "changed": False,
                "application": "applied",
                "stage": "enable",
                "target": name,
                "enabled": True,
            }
        if not enabled and name not in current:
            return {
                "changed": False,
                "application": "applied",
                "stage": "enable",
                "target": name,
                "enabled": False,
            }
        if enabled:
            if record is None:
                result: ChangeResultDict = {
                    "changed": False,
                    "application": "failed",
                    "stage": "enable",
                    "target": name,
                    "enabled": True,
                    "error": management_error(
                        ManagementFailure("unknown-plugin", f"unknown bundle: {name}")
                    ),
                }
                self._emit_change("enable", name, result)
                return result
            dep_err = await self._ensure_bundle_python_deps(record)
            if dep_err is not None:
                self._emit_change("enable", name, dep_err)
                return dep_err
            try:
                await self._mount_bundle(record)
            except Exception as exc:
                result = {
                    "changed": False,
                    "application": "failed",
                    "stage": "enable",
                    "target": name,
                    "enabled": True,
                    "error": management_error(exc),
                }
                self._emit_change("enable", name, result)
                return result
            self._write_enabled_bundles([*current, name])
        else:
            await self._unmount_bundle(record, name)
            self._write_enabled_bundles([item for item in current if item != name])
        result = {
            "changed": True,
            "application": "applied",
            "stage": "enable",
            "target": name,
            "enabled": bool(enabled),
        }
        self._emit_change("enable", name, result)
        return result

    async def install_bundle(
        self,
        spec: str,
        options: Mapping[str, Any] | None = None,
        *,
        enabled: bool | None = None,
    ) -> ChangeResultDict:
        """Install an official bundle, local directory, or PyPI/git spec via uv."""
        opts = dict(options or {})
        should_enable = bool(opts.get("enabled", True) if enabled is None else enabled)
        cleaned = spec.strip()
        if not cleaned:
            result: ChangeResultDict = {
                "changed": False,
                "application": "failed",
                "stage": "install",
                "target": spec,
                "error": management_error(
                    ManagementFailure("invalid-spec", "plugin spec must not be empty")
                ),
            }
            self._emit_change("install", spec, result)
            return result

        official = official_bundles(self._catalog_root)
        if cleaned in official:
            rec = official[cleaned]
            if should_enable:
                enable_res = await self.set_bundle_enabled(cleaned, True)
                return {
                    **enable_res,
                    "stage": "install",
                    "bundle": cleaned,
                    "version": rec.version,
                }
            return {
                "changed": False,
                "application": "applied",
                "stage": "install",
                "target": cleaned,
                "bundle": cleaned,
                "version": rec.version,
                "enabled": False,
            }

        try:
            kind = classify_spec(cleaned)
        except InvalidInstallSpecError as exc:
            result = {
                "changed": False,
                "application": "failed",
                "stage": "install",
                "target": cleaned,
                "error": management_error(ManagementFailure("invalid-spec", str(exc))),
            }
            self._emit_change("install", cleaned, result)
            return result

        if kind == "path":
            return await self._install_local(
                Path(cleaned).expanduser(), cleaned, should_enable
            )

        index_url = str(opts["registry"]) if opts.get("registry") else self._index_url
        return await self._install_via_uv(cleaned, index_url, should_enable)

    async def _install_local(
        self, source_dir: Path, raw_spec: str, should_enable: bool
    ) -> ChangeResultDict:
        if not source_dir.is_dir():
            result: ChangeResultDict = {
                "changed": False,
                "application": "failed",
                "stage": "install",
                "target": raw_spec,
                "error": management_error(
                    ManagementFailure(
                        "not-bundle", f"directory not found: {source_dir}"
                    )
                ),
            }
            self._emit_change("install", raw_spec, result)
            return result
        manifest = load_component_manifest(source_dir)
        if manifest is None:
            result = {
                "changed": False,
                "application": "failed",
                "stage": "install",
                "target": raw_spec,
                "error": management_error(
                    ManagementFailure("not-bundle", "no valid manifest.json found")
                ),
            }
            self._emit_change("install", raw_spec, result)
            return result
        dest = self._installed_root() / manifest.name
        if dest.exists():
            result = {
                "changed": False,
                "application": "failed",
                "stage": "install",
                "target": manifest.name,
                "error": management_error(ManagementFailure("already-installed")),
            }
            self._emit_change("install", manifest.name, result)
            return result
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(source_dir, dest)
        sources = self._read_sources()
        sources[manifest.name] = str(source_dir.resolve())
        self._write_sources(sources)
        if should_enable:
            await self.set_bundle_enabled(manifest.name, True)
        result = {
            "changed": True,
            "application": "applied",
            "stage": "install",
            "target": manifest.name,
            "bundle": manifest.name,
            "version": manifest.version,
            "enabled": should_enable,
        }
        self._emit_change("install", manifest.name, result)
        return result

    async def _install_via_uv(
        self, spec: str, index_url: str | None, should_enable: bool
    ) -> ChangeResultDict:
        self._installed_root().mkdir(parents=True, exist_ok=True)
        staging = Path(
            tempfile.mkdtemp(prefix=".uv-stage-", dir=str(self._installed_root()))
        )
        try:
            pkg_result = await run_uv_install(
                spec,
                staging,
                uv_command=self._uv_command,
                index_url=index_url,
                timeout_seconds=self._timeout_seconds,
            )
            if pkg_result.get("exitCode", 1) != 0:
                result: ChangeResultDict = {
                    "changed": False,
                    "application": "failed",
                    "stage": "install",
                    "target": spec,
                    "packageResult": pkg_result,
                    "error": management_error(
                        ManagementFailure(
                            "operation-error",
                            pkg_result.get("output") or "uv install failed",
                        )
                    ),
                }
                self._emit_change("install", spec, result)
                return result
            manifest = load_component_manifest(staging)
            if manifest is None:
                result = {
                    "changed": False,
                    "application": "failed",
                    "stage": "install",
                    "target": spec,
                    "packageResult": pkg_result,
                    "error": management_error(
                        ManagementFailure(
                            "not-bundle",
                            "installed Python package contains no manifest.json",
                        )
                    ),
                }
                self._emit_change("install", spec, result)
                return result
            dest = self._installed_root() / manifest.name
            if dest.exists():
                result = {
                    "changed": False,
                    "application": "failed",
                    "stage": "install",
                    "target": manifest.name,
                    "error": management_error(ManagementFailure("already-installed")),
                }
                self._emit_change("install", manifest.name, result)
                return result
            staging.rename(dest)
            sources = self._read_sources()
            sources[manifest.name] = spec
            self._write_sources(sources)
            if should_enable:
                await self.set_bundle_enabled(manifest.name, True)
            result = {
                "changed": True,
                "application": "applied",
                "stage": "install",
                "target": manifest.name,
                "bundle": manifest.name,
                "version": manifest.version,
                "enabled": should_enable,
                "packageResult": pkg_result,
            }
            self._emit_change("install", manifest.name, result)
            return result
        finally:
            if staging.exists():
                shutil.rmtree(staging, ignore_errors=True)

    async def remove_bundle(self, name: str) -> ChangeResultDict:
        """Disable and uninstall a third-party profile bundle."""
        official = official_bundles(self._catalog_root)
        installed = self._installed_bundles()
        if name in official or name not in installed:
            code = "not-removable" if name in official else "unknown-plugin"
            result: ChangeResultDict = {
                "changed": False,
                "application": "failed",
                "stage": "remove",
                "target": name,
                "error": management_error(ManagementFailure(code)),
            }
            self._emit_change("remove", name, result)
            return result
        await self._unmount_bundle(installed[name], name)
        remaining = [item for item in self._read_enabled_bundles() if item != name]
        self._write_enabled_bundles(remaining)
        shutil.rmtree(self._installed_root() / name, ignore_errors=True)
        sources = self._read_sources()
        if name in sources:
            sources.pop(name, None)
            self._write_sources(sources)
        result = {
            "changed": True,
            "application": "applied",
            "stage": "remove",
            "target": name,
            "removed": True,
        }
        self._emit_change("remove", name, result)
        return result

    async def read_bundle_detail(self, name: str) -> dict[str, Any]:
        """Read README.md or metadata for a listed bundle."""
        record = self._resolve_bundle(name)
        if record is None:
            raise RemoteError(
                "plugin-manager/unknown-bundle", f"unknown bundle: {name}"
            )
        readme = record.path / "README.md" if record.path else None
        if readme is not None and readme.is_file():
            return {
                "status": "ok",
                "name": record.name,
                "version": record.version,
                "origin": "readme",
                "markdown": readme.read_text(encoding="utf-8"),
            }
        return {
            "status": "none",
            "name": record.name,
            "version": record.version,
            "description": record.description,
        }

    def list_version_exemptions(self) -> dict[str, Any]:
        """Read saved runtime version exemptions for this profile."""
        path = self._compatibility_path()
        if not path.is_file():
            return {"runtimeVersion": self._runtime_version, "exemptions": {}}
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {"runtimeVersion": self._runtime_version, "exemptions": {}}
        exemptions = raw.get("exemptions") if isinstance(raw, dict) else {}
        return {
            "runtimeVersion": self._runtime_version,
            "exemptions": dict(exemptions) if isinstance(exemptions, dict) else {},
        }

    async def set_version_exemption(
        self,
        target: str,
        runtime_version: str,
        enabled: bool,
        accept_risk: bool = False,
    ) -> ChangeResultDict:
        """Grant or revoke an exact package@version runtime exemption."""
        if enabled and not accept_risk:
            return {
                "changed": False,
                "application": "failed",
                "stage": "enable",
                "target": target,
                "enabled": enabled,
                "error": management_error(
                    ManagementFailure(
                        "incompatible-version",
                        "granting a version exemption requires acceptRisk=true",
                    )
                ),
            }
        data = self.list_version_exemptions()["exemptions"]
        versions: list[str] = list(data.get(target, []))
        changed = False
        if enabled and runtime_version not in versions:
            versions.append(runtime_version)
            data[target] = versions
            changed = True
        elif not enabled and runtime_version in versions:
            versions = [v for v in versions if v != runtime_version]
            if versions:
                data[target] = versions
            else:
                data.pop(target, None)
            changed = True
        if changed:
            _atomic_write_json(self._compatibility_path(), {"exemptions": data})
        result: ChangeResultDict = {
            "changed": changed,
            "application": "applied",
            "stage": "enable",
            "target": target,
            "enabled": bool(enabled),
        }
        self._emit_change("enable", target, result)
        return result


__all__ = [
    "CHANGED_EVENT",
    "COMPATIBILITY_FILE",
    "INSTALLED_DIR",
    "OPERATION_EVENT",
    "PluginManager",
]
