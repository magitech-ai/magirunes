"""Python/uv package installation runner for third-party profile plugins.

Replaces Node/pnpm operations with `uv pip install --target` for PyPI and git
specs, plus direct validation for local component directories.
"""

from __future__ import annotations

import asyncio
import json
import re
import shutil
from pathlib import Path

from magimoire.components.manifest import ComponentManifest
from magimoire.subprocess.service import child_env, scrubbed_parent_env

from magirunes.plugin_manager.types import (
    InvalidInstallSpecError,
    PackageResultDict,
)

DEFAULT_UV_COMMAND = "uv"
DEFAULT_TIMEOUT_SECONDS = 120.0
_PYPI_SPEC = re.compile(
    r"^[A-Za-z0-9][A-Za-z0-9._-]*(?:\[[A-Za-z0-9._,-]+\])?(?:[<>=!~]=?[^;\s]+)?$"
)
_GIT_SPEC = re.compile(r"^(?:git\+)?(?:https?|ssh)://\S+$")
_WINDOWS_PATH = re.compile(r"^(?:[A-Za-z]:[\\/]|\\\\|\.{1,2}\\)")


def classify_spec(spec: str) -> str:
    """Validate and classify an install spec as 'path', 'git', or 'pypi'."""
    cleaned = spec.strip()
    if not cleaned or any(ch.isspace() for ch in cleaned):
        raise InvalidInstallSpecError(
            spec, "install spec must be non-empty without spaces"
        )
    if (
        cleaned.startswith(("/", "./", "../", "~"))
        or _WINDOWS_PATH.match(cleaned)
        or Path(cleaned).exists()
    ):
        return "path"
    if _GIT_SPEC.match(cleaned):
        return "git"
    if _PYPI_SPEC.match(cleaned):
        return "pypi"
    raise InvalidInstallSpecError(spec, "unsupported Python plugin spec")


def load_component_manifest(directory: Path) -> ComponentManifest | None:
    """Find and validate the first component manifest.json inside directory."""
    direct = directory / "manifest.json"
    candidates = (
        [direct] if direct.is_file() else sorted(directory.glob("**/manifest.json"))
    )
    for manifest_file in candidates:
        try:
            data = json.loads(manifest_file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if not isinstance(data, dict):
            continue
        data["path"] = manifest_file.parent
        try:
            return ComponentManifest.model_validate(data)
        except Exception:
            continue
    return None


def classify_uv_failure(output: str, *, timed_out: bool, missing: bool) -> str:
    """Map uv stderr/stdout and process failure to a stable failure kind."""
    if missing:
        return "uv-missing"
    if timed_out:
        return "timeout"
    lowered = output.lower()
    if "no solution found" in lowered or "not found" in lowered:
        return "not-found"
    if "permission denied" in lowered:
        return "permission"
    if "failed to download" in lowered or "connection" in lowered or "dns" in lowered:
        return "network"
    return "operation-error"


async def run_uv_install(
    spec: str,
    target_dir: Path,
    *,
    uv_command: str = DEFAULT_UV_COMMAND,
    index_url: str | None = None,
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
) -> PackageResultDict:
    """Install a Python plugin package into target_dir using `uv pip install`."""
    resolved_uv = shutil.which(uv_command) or (
        uv_command if Path(uv_command).is_file() else None
    )
    if resolved_uv is None:
        return {
            "exitCode": 127,
            "output": f"{uv_command} executable not found on PATH",
            "kind": "uv-missing",
            "timedOut": False,
        }
    target_dir.mkdir(parents=True, exist_ok=True)
    cmd = [resolved_uv, "pip", "install", "--target", str(target_dir)]
    if index_url:
        cmd.extend(["--index-url", index_url])
    cmd.append(spec)
    env = child_env(scrubbed_parent_env())
    proc = await asyncio.create_subprocess_exec(
        *cmd,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
        env=env,
    )
    timed_out = False
    try:
        raw_out, _ = await asyncio.wait_for(proc.communicate(), timeout=timeout_seconds)
    except TimeoutError:
        timed_out = True
        proc.kill()
        raw_out, _ = await proc.communicate()
    output = raw_out.decode("utf-8", errors="replace")
    exit_code = 1 if timed_out else int(proc.returncode or 0)
    result: PackageResultDict = {
        "exitCode": exit_code,
        "output": output,
        "timedOut": timed_out,
    }
    if exit_code != 0:
        result["kind"] = classify_uv_failure(output, timed_out=timed_out, missing=False)
    return result


__all__ = [
    "DEFAULT_TIMEOUT_SECONDS",
    "DEFAULT_UV_COMMAND",
    "classify_spec",
    "classify_uv_failure",
    "load_component_manifest",
    "run_uv_install",
]
