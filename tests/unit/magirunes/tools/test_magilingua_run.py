from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from animas import Context
from magimoire.session.events import ToolCallData
from magimoire.subprocess.service import SubprocessExecutableNotFoundError
from magimoire.system_prompt.service import SystemPromptService
from magimoire.tools.service import ToolsService

import magirunes.tools.magilingua.run as run_module
from magirunes.tools.magilingua.component import apply


class _CollectedOutput:
    def __init__(self, text: str, truncated: bool = False) -> None:
        self.text = text
        self.truncated = truncated

    def finalize(self) -> dict[str, Any]:
        return {"text": self.text, "truncated": self.truncated}


class _Process:
    def __init__(
        self,
        stdout: str,
        stderr: str = "",
        *,
        exit_code: int | None = 0,
        stdout_truncated: bool = False,
        stderr_truncated: bool = False,
        signal_name: str | None = None,
        pending: bool = False,
        wait_pending: bool = False,
        done_error: Exception | None = None,
    ) -> None:
        loop = asyncio.get_running_loop()
        self.done: asyncio.Future[dict[str, Any]] = loop.create_future()
        if done_error is not None:
            self.done.set_exception(done_error)
        elif not pending:
            self.done.set_result({"exitCode": exit_code, "signal": signal_name})
        self.collected = {
            "stdout": _CollectedOutput(stdout, stdout_truncated),
            "stderr": _CollectedOutput(stderr, stderr_truncated),
        }
        self.terminated = False
        self.wait_pending = wait_pending

    async def wait_for_exit(self, signal: Any = None) -> bool:
        del signal
        if self.wait_pending:
            await asyncio.Future()
        return True

    def terminate(self) -> None:
        self.terminated = True


class _Subprocess:
    def __init__(
        self,
        stdout: str,
        stderr: str = "",
        *,
        exit_code: int | None = 0,
        stdout_truncated: bool = False,
        stderr_truncated: bool = False,
        signal_name: str | None = None,
        pending: bool = False,
        wait_pending: bool = False,
        done_error: Exception | None = None,
        invalid_collected: bool = False,
        invalid_collected_result: bool = False,
        resolve_error: Exception | None = None,
        spawn_error: Exception | None = None,
    ) -> None:
        self.stdout = stdout
        self.stderr = stderr
        self.exit_code = exit_code
        self.stdout_truncated = stdout_truncated
        self.stderr_truncated = stderr_truncated
        self.signal_name = signal_name
        self.pending = pending
        self.wait_pending = wait_pending
        self.done_error = done_error
        self.invalid_collected = invalid_collected
        self.invalid_collected_result = invalid_collected_result
        self.resolve_error = resolve_error
        self.spawn_error = spawn_error
        self.spec: dict[str, Any] | None = None
        self.process: _Process | None = None
        self.source_path: Path | None = None

    async def resolve_executable(
        self, command: str, env: Any = None, signal: Any = None
    ) -> str:
        del env, signal
        assert command == "magilingua"
        if self.resolve_error is not None:
            raise self.resolve_error
        return "/fake/bin/magilingua"

    def spawn(self, spec: dict[str, Any]) -> _Process:
        self.spec = spec
        self.source_path = Path(spec["cwd"], "agent_input.magilingua")
        assert self.source_path.is_file()
        if self.spawn_error is not None:
            raise self.spawn_error
        self.process = _Process(
            self.stdout,
            self.stderr,
            exit_code=self.exit_code,
            stdout_truncated=self.stdout_truncated,
            stderr_truncated=self.stderr_truncated,
            signal_name=self.signal_name,
            pending=self.pending,
            wait_pending=self.wait_pending,
            done_error=self.done_error,
        )
        if self.invalid_collected:
            self.process.collected = {}
        if self.invalid_collected_result:
            self.process.collected["stdout"] = SimpleNamespace(
                finalize=lambda: {"text": None, "truncated": False}
            )
        return self.process


class _Sandbox:
    def __init__(
        self,
        error: Exception | None = None,
        *,
        enforcement: str = "full",
    ) -> None:
        self.argv: list[str] | None = None
        self.policy: dict[str, Any] | None = None
        self.error = error
        self.enforcement = enforcement

    def confine(
        self, argv: list[str], policy: dict[str, Any], signal: Any = None
    ) -> Any:
        del signal
        if self.error is not None:
            raise self.error
        self.argv = argv
        self.policy = policy
        return SimpleNamespace(
            argv=argv,
            enforcement=self.enforcement,
            denial_signatures=(),
        )


async def _call_tool(subprocess: _Subprocess, sandbox: _Sandbox, source: str) -> Any:
    ctx = Context()
    ctx.use(SystemPromptService)
    ctx.use(ToolsService)
    ctx.provide("subprocess", subprocess)
    ctx.provide("sandbox", sandbox)
    ctx.use(apply)
    await ctx.flush()
    return await ctx.tools.execute(
        ToolCallData(
            call_id="run-1",
            name="magilingua_run",
            arguments={"source": source},
        )
    )


def _error_object(result: Any) -> dict[str, Any]:
    payload = json.loads(result.content)
    assert payload["ok"] is False
    return payload["error"]


def _runner(
    subprocess: _Subprocess,
    sandbox: _Sandbox,
    *,
    config: dict[str, Any] | None = None,
) -> run_module.MagilinguaRunner:
    ctx = Context()
    ctx.provide("subprocess", subprocess)
    ctx.provide("sandbox", sandbox)
    return run_module.MagilinguaRunner(ctx, config=config)


_OK_RESULT = {"ok": True, "output": "hello\n", "trap": None, "diagnostics": []}
_TRAP_RESULT = {
    "ok": False,
    "output": "",
    "trap": {
        "code": "E0602",
        "severity": "error",
        "message": "division by zero",
        "file": "agent_input.magilingua",
        "span": {"start": 0, "end": 1, "line": 1, "col": 1},
        "help": None,
    },
    "diagnostics": [],
}


@pytest.mark.asyncio
async def test_tool_runs_source_under_fixed_policy() -> None:
    process = _Subprocess(json.dumps(_OK_RESULT))
    sandbox = _Sandbox()

    result = await _call_tool(process, sandbox, 'fn main() { print("hello") }')

    assert json.loads(result.content) == _OK_RESULT
    assert sandbox.policy is not None
    assert sandbox.policy["mode"] == "workspace-write"
    assert Path(sandbox.policy["workspaceRoot"]).name.startswith("magilingua-run-")
    assert sandbox.argv is not None
    assert sandbox.argv[1] == "run"
    assert Path(sandbox.argv[2]).name == "agent_input.magilingua"
    assert "check" not in sandbox.argv
    allow_at = sandbox.argv.index("--allow")
    assert sandbox.argv[allow_at + 1] == "io,fs"
    root_at = sandbox.argv.index("--fs-root")
    assert Path(sandbox.argv[root_at + 1]).name == "work"
    engine_at = sandbox.argv.index("--engine")
    assert sandbox.argv[engine_at + 1] == "tree"
    steps_at = sandbox.argv.index("--max-steps")
    assert sandbox.argv[steps_at + 1] == "5000000"
    depth_at = sandbox.argv.index("--max-depth")
    assert sandbox.argv[depth_at + 1] == "256"
    memory_at = sandbox.argv.index("--max-memory")
    assert sandbox.argv[memory_at + 1] == "268435456"
    assert sandbox.argv[-1] == "--json"
    assert process.spec is not None
    assert process.spec["stdio"]["stdin"] == "ignore"
    assert process.spec["stdio"]["stdout"] == {"kind": "collect", "maxBytes": 262144}
    assert process.source_path is not None
    assert not process.source_path.exists()


@pytest.mark.asyncio
async def test_tool_preserves_trap_result() -> None:
    result = await _call_tool(
        _Subprocess(json.dumps(_TRAP_RESULT), exit_code=1),
        _Sandbox(),
        "fn main() { print(str(1 / 0)) }",
    )

    assert json.loads(result.content) == _TRAP_RESULT


@pytest.mark.asyncio
async def test_tool_rejects_source_over_32_kib_before_spawning() -> None:
    process = _Subprocess(json.dumps(_OK_RESULT))

    result = await _call_tool(
        process, _Sandbox(), "x" * (run_module.MAX_SOURCE_BYTES + 1)
    )

    error = _error_object(result)
    assert error["code"] == "source_too_large"
    assert process.spec is None


@pytest.mark.asyncio
async def test_tool_reports_missing_executable() -> None:
    process = _Subprocess(
        "",
        resolve_error=SubprocessExecutableNotFoundError("not found"),
    )

    result = await _call_tool(process, _Sandbox(), "fn main() {}")

    assert _error_object(result)["code"] == "executable_not_found"
    assert process.spec is None


@pytest.mark.asyncio
async def test_tool_reports_executable_resolution_failure() -> None:
    process = _Subprocess("", resolve_error=RuntimeError("lookup failed"))

    result = await _call_tool(process, _Sandbox(), "fn main() {}")

    assert _error_object(result)["code"] == "executable_resolution_failed"


@pytest.mark.asyncio
async def test_tool_fails_closed_when_sandbox_is_unavailable() -> None:
    process = _Subprocess(json.dumps(_OK_RESULT))

    result = await _call_tool(
        process,
        _Sandbox(RuntimeError("no enforcing backend")),
        "fn main() {}",
    )

    assert _error_object(result)["code"] == "sandbox_unavailable"
    assert process.spec is None


@pytest.mark.asyncio
async def test_tool_fails_closed_when_sandbox_enforcement_is_partial() -> None:
    process = _Subprocess(json.dumps(_OK_RESULT))

    result = await _call_tool(process, _Sandbox(enforcement="partial"), "fn main() {}")

    assert _error_object(result)["code"] == "sandbox_not_enforcing"
    assert process.spec is None


@pytest.mark.asyncio
async def test_tool_reports_process_start_failure() -> None:
    process = _Subprocess(
        "",
        spawn_error=RuntimeError("could not start"),
    )

    result = await _call_tool(process, _Sandbox(), "fn main() {}")

    assert _error_object(result)["code"] == "process_start_failed"


@pytest.mark.asyncio
async def test_tool_terminates_a_run_exceeding_its_deadline(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(run_module, "RUN_TIMEOUT_SECONDS", 0.001)
    process = _Subprocess("", pending=True)

    result = await _call_tool(process, _Sandbox(), "fn main() {}")

    assert _error_object(result)["code"] == "run_timed_out"
    assert process.process is not None
    assert process.process.terminated


@pytest.mark.asyncio
async def test_timeout_returns_even_if_termination_does_not_settle(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(run_module, "RUN_TIMEOUT_SECONDS", 0.001)
    process = _Subprocess("", pending=True, wait_pending=True)

    result = await _call_tool(process, _Sandbox(), "fn main() {}")

    assert _error_object(result)["code"] == "run_timed_out"


@pytest.mark.asyncio
async def test_cancelled_tool_terminates_the_managed_process() -> None:
    process = _Subprocess("", pending=True)
    task = asyncio.create_task(_call_tool(process, _Sandbox(), "fn main() {}"))
    while process.process is None:
        await asyncio.sleep(0)

    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert process.process.terminated


@pytest.mark.asyncio
async def test_tool_reports_process_wait_failure() -> None:
    process = _Subprocess("", done_error=RuntimeError("wait failed"))

    result = await _call_tool(process, _Sandbox(), "fn main() {}")

    assert _error_object(result)["code"] == "process_failed"


@pytest.mark.asyncio
async def test_tool_reports_invalid_collected_process_output() -> None:
    process = _Subprocess(json.dumps(_OK_RESULT), invalid_collected=True)

    result = await _call_tool(process, _Sandbox(), "fn main() {}")

    assert _error_object(result)["code"] == "invalid_process_output"


@pytest.mark.asyncio
async def test_tool_rejects_collector_result_without_text() -> None:
    process = _Subprocess(
        json.dumps(_OK_RESULT),
        invalid_collected_result=True,
    )

    result = await _call_tool(process, _Sandbox(), "fn main() {}")

    assert _error_object(result)["code"] == "invalid_process_output"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "case",
    [
        ("not json", 0, False, False, None, "invalid_runner_response"),
        ("[]", 0, False, False, None, "invalid_runner_response"),
        (
            '{"ok":"yes","output":"","trap":null,"diagnostics":[]}',
            0,
            False,
            False,
            None,
            "invalid_runner_response",
        ),
        (
            '{"ok":true,"output":7,"trap":null,"diagnostics":[]}',
            0,
            False,
            False,
            None,
            "invalid_runner_response",
        ),
        (
            '{"ok":false,"output":"","trap":"boom","diagnostics":[]}',
            1,
            False,
            False,
            None,
            "invalid_runner_response",
        ),
        (
            '{"ok":false,"output":"","trap":{"code":7,"message":"x"},"diagnostics":[]}',
            1,
            False,
            False,
            None,
            "invalid_runner_response",
        ),
        (
            '{"ok":false,"output":"","trap":{"code":"E1"},"diagnostics":[]}',
            1,
            False,
            False,
            None,
            "invalid_runner_response",
        ),
        (
            '{"ok":true,"output":"","trap":null}',
            0,
            False,
            False,
            None,
            "invalid_runner_response",
        ),
        (
            '{"ok":true,"output":"","trap":null,"diagnostics":[1]}',
            0,
            False,
            False,
            None,
            "invalid_runner_response",
        ),
        (
            '{"ok":true,"output":"","trap":null,"diagnostics":[]}',
            1,
            False,
            False,
            None,
            "invalid_runner_response",
        ),
        (
            '{"ok":true,"output":"","trap":null,"diagnostics":[]}',
            0,
            True,
            False,
            None,
            "runner_output_too_large",
        ),
        (
            '{"ok":true,"output":"","trap":null,"diagnostics":[]}',
            0,
            False,
            True,
            None,
            "runner_output_too_large",
        ),
        (
            '{"ok":true,"output":"","trap":null,"diagnostics":[]}',
            None,
            False,
            False,
            "SIGKILL",
            "process_signaled",
        ),
    ],
)
async def test_tool_maps_invalid_or_bounded_process_results(
    case: tuple[str, int | None, bool, bool, str | None, str],
) -> None:
    stdout, exit_code, stdout_truncated, stderr_truncated, signal_name, code = case
    process = _Subprocess(
        stdout,
        exit_code=exit_code,
        stdout_truncated=stdout_truncated,
        stderr_truncated=stderr_truncated,
        signal_name=signal_name,
    )

    result = await _call_tool(process, _Sandbox(), "fn main() {}")

    assert _error_object(result)["code"] == code


@pytest.mark.asyncio
async def test_runner_rejects_invalid_source_and_call_context() -> None:
    runner = _runner(_Subprocess(""), _Sandbox())

    invalid_source = await runner.run({"source": None})
    invalid_request = await runner.run({"source": "", "unexpected": True})
    invalid_context = await runner.run({"source": "fn main() {}"}, {"signal": object()})
    invalid_utf8 = await runner.run({"source": "\ud800"})

    assert json.loads(invalid_source)["error"]["code"] == "invalid_source"
    assert json.loads(invalid_request)["error"]["code"] == "invalid_request"
    assert json.loads(invalid_context)["error"]["code"] == "invalid_call_context"
    assert json.loads(invalid_utf8)["error"]["code"] == "invalid_source"


def test_runner_rejects_empty_executable_configuration() -> None:
    with pytest.raises(ValueError, match="executable must be a non-empty string"):
        _runner(_Subprocess(""), _Sandbox(), config={"executable": " "})


@pytest.mark.asyncio
async def test_runner_reports_temporary_source_write_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    runner = _runner(_Subprocess(json.dumps(_OK_RESULT)), _Sandbox())

    def fail_write(_path: Path, _data: bytes) -> int:
        raise OSError("temporary disk unavailable")

    monkeypatch.setattr(Path, "write_bytes", fail_write)
    result = await runner.run({"source": "fn main() {}"})

    assert json.loads(result)["error"]["code"] == "temporary_source_failed"


@pytest.mark.asyncio
async def test_runner_reports_work_directory_creation_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    runner = _runner(_Subprocess(json.dumps(_OK_RESULT)), _Sandbox())

    def fail_mkdir(_path: Path, *args: Any, **kwargs: Any) -> None:
        raise OSError("temporary disk unavailable")

    monkeypatch.setattr(Path, "mkdir", fail_mkdir)
    result = await runner.run({"source": "fn main() {}"})

    assert json.loads(result)["error"]["code"] == "temporary_source_failed"
