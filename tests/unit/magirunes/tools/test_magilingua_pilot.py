"""Regression tests for the pilot harness's file-roundtrip grading.

The harness must fail the file-roundtrip task when out.txt is wrong
or missing, even if stdout is exact (review blocker B1 on PR #178):
`passed` previously ignored `outfile_matches`.
"""

from __future__ import annotations

import importlib.util
import stat
import sys
from pathlib import Path
from types import ModuleType

import pytest


def _load_harness() -> ModuleType:
    for parent in Path(__file__).resolve().parents:
        candidate = parent / "scripts" / "magilingua_pilot.py"
        if candidate.is_file():
            break
    else:  # pragma: no cover - repo layout guard
        raise AssertionError("scripts/magilingua_pilot.py not found")
    spec = importlib.util.spec_from_file_location("magilingua_pilot", candidate)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _fake_binary(tmp_path: Path, *, output: str, out_txt: str | None) -> list[str]:
    script = tmp_path / "fake_magilingua"
    body = (
        "#!/usr/bin/env python3\n"
        "import json, sys\n"
        f"out_txt = {out_txt!r}\n"
        f"output = {output!r}\n"
        "cmd = sys.argv[1]\n"
        'if cmd == "check":\n'
        '    print(json.dumps({"ok": True, "diagnostics": []}))\n'
        'elif cmd == "run":\n'
        "    if out_txt is not None:\n"
        '        open("out.txt", "w").write(out_txt)\n'
        '    print(json.dumps({"ok": True, "output": output, "trap": None}))\n'
    )
    script.write_text(body)
    script.chmod(script.stat().st_mode | stat.S_IXUSR)
    # Windows cannot exec a shebang script; run it via the interpreter.
    return [sys.executable, str(script)]


@pytest.fixture(scope="module")
def harness() -> ModuleType:
    return _load_harness()


def test_file_roundtrip_wrong_outfile_fails(
    harness: ModuleType, tmp_path: Path
) -> None:
    task = next(t for t in harness.TASKS if t["id"] == "file-roundtrip")
    expected = task["oracle"](task["fixture"])
    binary = _fake_binary(tmp_path, output=expected, out_txt="WRONG\n")
    result = harness.grade_task(binary, task, "fn main() {}", tmp_path)
    assert result["run_ok"] is True
    assert result["output"] == expected
    assert result["outfile_matches"] is False
    assert result["passed"] is False


def test_file_roundtrip_missing_outfile_fails(
    harness: ModuleType, tmp_path: Path
) -> None:
    task = next(t for t in harness.TASKS if t["id"] == "file-roundtrip")
    expected = task["oracle"](task["fixture"])
    binary = _fake_binary(tmp_path, output=expected, out_txt=None)
    result = harness.grade_task(binary, task, "fn main() {}", tmp_path)
    assert result["outfile_matches"] is False
    assert result["passed"] is False


def test_file_roundtrip_correct_outfile_passes(
    harness: ModuleType, tmp_path: Path
) -> None:
    task = next(t for t in harness.TASKS if t["id"] == "file-roundtrip")
    expected = task["oracle"](task["fixture"])
    binary = _fake_binary(tmp_path, output=expected, out_txt=expected)
    result = harness.grade_task(binary, task, "fn main() {}", tmp_path)
    assert result["outfile_matches"] is True
    assert result["passed"] is True


def test_parse_file_response_ignores_prose(harness: ModuleType) -> None:
    # Agents sometimes prepend commentary despite a code-only
    # instruction; grading the raw reply would fail for the wrong
    # reason. FILE:-labelled fenced blocks must be extracted.
    text = (
        "I reviewed the docs. Here is the solution.\n\n"
        "FILE: logic.magilingua\n```magilingua\nfn f() -> Int { 1 }\n```\n\n"
        "Some prose between files.\n\n"
        "FILE: main.magilingua\n```magilingua\nfn main() {}\n```\n"
    )
    blocks = harness.parse_file_response(text)
    assert set(blocks) == {"logic.magilingua", "main.magilingua"}
    assert "fn f() -> Int { 1 }" in blocks["logic.magilingua"]
    assert blocks["main.magilingua"] == "fn main() {}\n"


def test_prose_file_token_not_parsed_as_block(harness: ModuleType) -> None:
    text = (
        "I will use FILE: labels below.\n\n"
        "```magilingua\nfn main(){}\n```\n"
        "FILE: main.magilingua\n```magilingua\nfn main() {}\n```\n"
    )
    blocks = harness.parse_file_response(text)
    assert list(blocks) == ["main.magilingua"]


def test_unsafe_response_paths_rejected(harness: ModuleType, tmp_path: Path) -> None:
    for path in ["/tmp/opencode/escape.magilingua", "../../opencode/escape.magilingua"]:
        response = tmp_path / "reply.md"
        response.write_text(
            f"FILE: {path}\n```magilingua\nfn main() {{}}\n```\n"
            "FILE: other.magilingua\n```magilingua\nfn f() {}\n```\n"
        )
        assert harness.materialize_response(response, ["agent-report"]) is None
    assert not Path("/tmp/opencode/escape.magilingua").exists()


def test_solution_dir_planted_outfile_not_copied(
    harness: ModuleType, tmp_path: Path
) -> None:
    # PR #182 latent note: a multi-file solution dir must not be
    # able to plant the declared outfile; the run must produce it.
    task = next(t for t in harness.TASKS if t["id"] == "file-roundtrip")
    expected = task["oracle"](task["fixture"])
    sol_dir = tmp_path / "sol"
    sol_dir.mkdir()
    (sol_dir / "main.magilingua").write_text("fn main() {}")
    (sol_dir / "out.txt").write_text(expected)
    binary = _fake_binary(tmp_path, output=expected, out_txt=None)
    result = harness.grade_task(binary, task, sol_dir, tmp_path)
    assert result["outfile_matches"] is False
    assert result["passed"] is False
