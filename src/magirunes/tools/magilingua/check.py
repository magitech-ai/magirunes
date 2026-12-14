"""Run the Magilingua checker as a bounded, read-only host subprocess."""

from __future__ import annotations

import asyncio
import json
import tempfile
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from animas import Context
from magimoire.agent.cancellation import AbortSignal
from magimoire.subprocess.service import SubprocessExecutableNotFoundError
from magimoire.subprocess.types import SubprocessSpawnSpec

MAX_SOURCE_BYTES = 32 * 1024
MAX_STDOUT_BYTES = 256 * 1024
MAX_STDERR_BYTES = 16 * 1024
CHECK_TIMEOUT_SECONDS = 5.0
TERMINATION_GRACE_MS = 250


def _error(code: str, message: str) -> str:
    return json.dumps(
        {"ok": False, "error": {"code": code, "message": message}},
        ensure_ascii=False,
        separators=(",", ":"),
    )


def _collected(handle: Any, stream: str) -> dict[str, Any]:
    reader = handle.collected.get(stream)
    if reader is None:
        raise ValueError(f"subprocess did not collect {stream}")
    result = reader.finalize()
    if not isinstance(result, dict) or not isinstance(result.get("text"), str):
        raise ValueError(f"subprocess returned invalid collected {stream}")
    return result


def _parse_cli_result(stdout: str, exit_code: int | None) -> str:
    try:
        result = json.loads(stdout)
    except json.JSONDecodeError:
        return _error(
            "invalid_runner_response",
            "Magilingua returned invalid JSON; check the configured executable.",
        )
    if (
        not isinstance(result, dict)
        or type(result.get("ok")) is not bool
        or not isinstance(result.get("diagnostics"), list)
        or not all(isinstance(item, dict) for item in result["diagnostics"])
    ):
        return _error(
            "invalid_runner_response",
            "Magilingua JSON must contain boolean `ok` and diagnostic objects.",
        )
    expected_exit = 0 if result["ok"] else 1
    if exit_code != expected_exit:
        return _error(
            "invalid_runner_response",
            "Magilingua's exit code did not match its JSON `ok` value.",
        )
    return json.dumps(result, ensure_ascii=False, separators=(",", ":"))


def _source_bytes(args: dict[str, Any]) -> tuple[bytes | None, str | None]:
    if set(args) != {"source"}:
        return None, _error("invalid_request", "Provide exactly one field: `source`.")
    source = args.get("source")
    if not isinstance(source, str):
        return None, _error("invalid_source", "Provide Magilingua source as a string.")
    try:
        encoded = source.encode("utf-8")
    except UnicodeEncodeError:
        return None, _error("invalid_source", "Source must contain valid UTF-8 text.")
    if len(encoded) > MAX_SOURCE_BYTES:
        return None, _error(
            "source_too_large",
            f"Source is {len(encoded)} bytes; the limit is {MAX_SOURCE_BYTES} bytes.",
        )
    return encoded, None


class MagilinguaChecker:
    """Host adapter for the Magilingua `check --json` command."""

    def __init__(
        self,
        ctx: Context,
        *,
        config: Mapping[str, Any] | None = None,
    ) -> None:
        self._ctx = ctx
        self._config = dict(config or {})
        executable = self._config.get("executable", "magilingua")
        if not isinstance(executable, str) or not executable.strip():
            raise ValueError("magilingua-check: executable must be a non-empty string")
        self._executable = executable.strip()

    async def check(
        self,
        args: dict[str, Any],
        run_ctx: Mapping[str, Any] | None = None,
    ) -> str:
        """Check source and return either Magilingua diagnostics or a host error."""
        source_bytes, input_error = _source_bytes(args)
        if input_error is not None:
            return input_error
        assert source_bytes is not None

        signal = run_ctx.get("signal") if run_ctx is not None else None
        if signal is not None and not isinstance(signal, AbortSignal):
            return _error(
                "invalid_call_context",
                "Tool call has an invalid abort signal.",
            )

        executable, resolution_error = await self._resolve_executable(signal)
        if resolution_error is not None:
            return resolution_error
        assert executable is not None

        with tempfile.TemporaryDirectory(prefix="magilingua-check-") as temp_dir:
            source_path = Path(temp_dir) / "agent_input.magilingua"
            try:
                source_path.write_bytes(source_bytes)
            except OSError as exc:
                return _error("temporary_source_failed", str(exc))
            return await self._check_file(executable, source_path, temp_dir, signal)

    async def _resolve_executable(
        self,
        signal: AbortSignal | None,
    ) -> tuple[str | None, str | None]:
        try:
            executable = await self._ctx.subprocess.resolve_executable(
                self._executable,
                signal=signal,
            )
        except SubprocessExecutableNotFoundError:
            return None, _error(
                "executable_not_found",
                f"Cannot find `{self._executable}`; install Magilingua or configure "
                "its executable path.",
            )
        except Exception as exc:
            return None, _error("executable_resolution_failed", str(exc))
        return executable, None

    async def _check_file(
        self,
        executable: str,
        source_path: Path,
        temp_dir: str,
        signal: AbortSignal | None,
    ) -> str:
        command = [executable, "check", str(source_path), "--json"]
        try:
            confined = self._ctx.sandbox.confine(
                command,
                {"mode": "read-only"},
                signal,
            )
        except Exception as exc:
            return _error(
                "sandbox_unavailable",
                f"Magilingua checking requires an enforcing read-only sandbox: {exc}",
            )
        if getattr(confined, "enforcement", None) != "full":
            return _error(
                "sandbox_not_enforcing",
                "Magilingua checking requires full read-only sandbox enforcement.",
            )

        spec: SubprocessSpawnSpec = {
            "argv": confined.argv,
            "cwd": temp_dir,
            "stdio": {
                "stdin": "ignore",
                "stdout": {"kind": "collect", "maxBytes": MAX_STDOUT_BYTES},
                "stderr": {"kind": "collect", "maxBytes": MAX_STDERR_BYTES},
            },
            "graceMs": TERMINATION_GRACE_MS,
            "signal": signal,
        }
        try:
            handle = self._ctx.subprocess.spawn(spec)
        except Exception as exc:
            return _error("process_start_failed", str(exc))
        return await self._wait_and_parse(handle)

    async def _wait_and_parse(self, handle: Any) -> str:
        try:
            outcome = await asyncio.wait_for(
                handle.done,
                timeout=CHECK_TIMEOUT_SECONDS,
            )
        except TimeoutError:
            handle.terminate()
            try:
                await asyncio.wait_for(
                    handle.wait_for_exit(signal=None),
                    timeout=TERMINATION_GRACE_MS / 1000 + 0.5,
                )
            except TimeoutError:
                pass
            return _error(
                "check_timed_out",
                "Magilingua checking exceeded the five-second deadline.",
            )
        except asyncio.CancelledError:
            handle.terminate()
            raise
        except Exception as exc:
            return _error("process_failed", str(exc))

        try:
            stdout = _collected(handle, "stdout")
            stderr = _collected(handle, "stderr")
        except Exception as exc:
            return _error("invalid_process_output", str(exc))
        if stdout.get("truncated") or stderr.get("truncated"):
            return _error(
                "runner_output_too_large",
                "Magilingua output exceeded the host's bounded collection limit.",
            )
        if outcome.get("signal") is not None:
            return _error(
                "process_signaled",
                f"Magilingua checker exited from signal {outcome['signal']}.",
            )
        return _parse_cli_result(stdout["text"], outcome.get("exitCode"))


__all__ = [
    "CHECK_TIMEOUT_SECONDS",
    "MAX_SOURCE_BYTES",
    "MAX_STDERR_BYTES",
    "MAX_STDOUT_BYTES",
    "MagilinguaChecker",
]
