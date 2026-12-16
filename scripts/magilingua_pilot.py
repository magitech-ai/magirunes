#!/usr/bin/env python3
"""Magilingua pilot soak: grade agent-written programs against oracles.

Each task has a fixture input (written to input.txt in a fresh
temp dir), a Python oracle computing the expected stdout, and
the agent's Magilingua solution (one .magilingua file per task
in the solutions dir). Grading mirrors the corpus-grading
aspects of the magilingua_run tool policy: tree engine,
--allow io,fs, --fs-root at the temp dir, default budgets
(harness timeouts/caps differ from the tool's and are not
part of the mirror claim). The oracle is independent of any
Magilingua code, so expected outputs cannot drift with the
solutions.

Usage:
    magilingua_pilot.py --solutions DIR [--binary PATH]
        [--json-out FILE] [--only id,...]

Exit code 0 iff every selected task passes (check error-clean
— warnings allowed — and exact stdout match). Per-task
results are printed as JSON lines.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
from collections import Counter
from pathlib import Path


def _oracle_wordcount(text: str) -> str:
    counts = Counter(text.split())
    top = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[:3]
    return "".join(f"{word} {n}\n" for word, n in top)


def _oracle_log_levels(text: str) -> str:
    counts = Counter(
        line.split(" ", 1)[0] for line in text.splitlines() if line.strip()
    )
    return "".join(f"{lvl} {counts[lvl]}\n" for lvl in sorted(counts))


def _oracle_csv_sums(text: str) -> str:
    totals: dict[str, int] = {}
    for line in text.splitlines():
        if not line.strip():
            continue
        cat, amount = line.split(",", 1)
        totals[cat] = totals.get(cat, 0) + int(amount)
    return "".join(f"{cat} {totals[cat]}\n" for cat in sorted(totals))


def _oracle_retry(_text: str) -> str:
    return "attempts=3\n"


def _oracle_sort_length(text: str) -> str:
    words = text.split()
    words.sort(key=lambda w: (len(w), w))
    return " ".join(words) + "\n"


def _oracle_json_names(text: str) -> str:
    data = json.loads(text)
    return "".join(f"{item['name']}\n" for item in data)


def _oracle_roundtrip(text: str) -> str:
    return "".join(line + "\n" for line in reversed(text.splitlines()))


def _oracle_dedupe(text: str) -> str:
    seen: list[str] = []
    for tok in text.split():
        if tok not in seen:
            seen.append(tok)
    return " ".join(seen) + "\n"


def _oracle_grade_bands(text: str) -> str:
    counts: Counter[str] = Counter()
    for tok in text.split():
        n = int(tok)
        band = (
            "A"
            if n >= 90
            else "B"
            if n >= 80
            else "C"
            if n >= 70
            else "D"
            if n >= 60
            else "F"
        )
        counts[band] += 1
    return "".join(f"{b} {counts[b]}\n" for b in "ABCDF")


def _oracle_rle(text: str) -> str:
    s = text.strip()
    out: list[str] = []
    i = 0
    while i < len(s):
        j = i
        while j < len(s) and s[j] == s[i]:
            j += 1
        out.append(f"{s[i]}{j - i}")
        i = j
    return "".join(out) + "\n"


def _oracle_matrix_sums(text: str) -> str:
    rows = []
    for line in text.splitlines():
        if not line.strip():
            continue
        rows.append(str(sum(int(x) for x in line.split(","))))
    return "\n".join(rows) + "\n"


TASKS: list[dict] = [
    {
        "id": "wordcount-top3",
        "fixture": "the quick brown fox jumps over the lazy dog the fox runs\n",
        "oracle": _oracle_wordcount,
        "needs_input": True,
    },
    {
        "id": "log-levels",
        "fixture": (
            "INFO start\nWARN slow\nERROR boom\nINFO ok\nERROR again\n"
            "DEBUG trace\nWARN slow2\n"
        ),
        "oracle": _oracle_log_levels,
        "needs_input": True,
    },
    {
        "id": "csv-category-sums",
        "fixture": "books,12\nfood,7\nbooks,3\ntravel,20\nfood,8\n",
        "oracle": _oracle_csv_sums,
        "needs_input": True,
    },
    {
        "id": "fib15",
        "fixture": "",
        "oracle": lambda _t: "0 1 1 2 3 5 8 13 21 34 55 89 144 233 377\n",
        "needs_input": False,
    },
    {
        "id": "retry-handler",
        "fixture": "",
        "oracle": _oracle_retry,
        "needs_input": False,
    },
    {
        "id": "sort-by-length",
        "fixture": "banana fig cherry apple kiwi plum\n",
        "oracle": _oracle_sort_length,
        "needs_input": True,
    },
    {
        "id": "json-names",
        "fixture": (
            '[{"name": "ada", "age": 36}, {"name": "alan", "age": 41},'
            ' {"name": "grace", "age": 85}]\n'
        ),
        "oracle": _oracle_json_names,
        "needs_input": True,
    },
    {
        "id": "file-roundtrip",
        "fixture": "first\nsecond\nthird\n",
        "oracle": _oracle_roundtrip,
        "needs_input": True,
    },
    {
        "id": "dedupe-order",
        "fixture": "3 1 4 1 5 9 2 6 5 3\n",
        "oracle": _oracle_dedupe,
        "needs_input": True,
    },
    {
        "id": "grade-bands",
        "fixture": "95 82 77 61 40 88 73 59 100 64\n",
        "oracle": _oracle_grade_bands,
        "needs_input": True,
    },
    {
        "id": "run-length",
        "fixture": "aaabbbccaa\n",
        "oracle": _oracle_rle,
        "needs_input": True,
    },
    {
        "id": "matrix-rowsums",
        "fixture": "1,2,3\n4,5\n6,7,8,9\n",
        "oracle": _oracle_matrix_sums,
        "needs_input": True,
    },
]


def _run(binary: str, args: list[str], cwd: Path) -> tuple[int, dict]:
    try:
        proc = subprocess.run(
            [binary, *args],
            check=False,
            cwd=str(cwd),
            capture_output=True,
            text=True,
            timeout=30,
        )
    except subprocess.TimeoutExpired:
        return 124, {"ok": False, "timeout": True}
    try:
        return proc.returncode, json.loads(proc.stdout)
    except json.JSONDecodeError:
        return proc.returncode, {"unparsed_stdout": proc.stdout, "stderr": proc.stderr}


def grade_task(binary: str, task: dict, source: str, root: Path) -> dict:
    result: dict = {"id": task["id"]}
    with tempfile.TemporaryDirectory(prefix="magilingua-pilot-") as td:
        work = Path(td)
        program = work / "prog.magilingua"
        program.write_text(source)
        if task["needs_input"]:
            (work / "input.txt").write_text(task["fixture"])
        _, check = _run(binary, ["check", str(program), "--json"], work)
        result["check_ok"] = check.get("ok") is True
        result["check_codes"] = [
            d.get("code") for d in check.get("diagnostics", []) if isinstance(d, dict)
        ]
        if not result["check_ok"]:
            result["passed"] = False
            result["stage"] = "check"
            return result
        _, run = _run(
            binary,
            [
                "run",
                str(program),
                "--allow",
                "io,fs",
                "--fs-root",
                str(work),
                "--engine",
                "tree",
                "--json",
            ],
            work,
        )
        result["run_ok"] = run.get("ok") is True
        trap = run.get("trap") or {}
        result["trap_code"] = trap.get("code") if isinstance(trap, dict) else None
        result["output"] = run.get("output", "")
        expected = task["oracle"](task["fixture"])
        result["expected"] = expected
        result["passed"] = result["run_ok"] and result["output"] == expected
        result["stage"] = "run" if result["run_ok"] else "trap"
        # The written file from file-roundtrip must also match;
        # a wrong or missing out.txt fails the task even when
        # stdout is exact.
        if task["id"] == "file-roundtrip":
            written = work / "out.txt"
            matches = written.is_file() and written.read_text() == expected
            result["outfile_matches"] = matches
            result["passed"] = bool(result["passed"] and matches)
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--solutions", required=True, help="Dir of <task-id>.magilingua"
    )
    parser.add_argument("--binary", default="magilingua")
    parser.add_argument("--json-out", default=None)
    parser.add_argument("--only", default=None, help="Comma-separated task ids")
    args = parser.parse_args()

    only = set(args.only.split(",")) if args.only else None
    if only is not None:
        unknown = only - {task["id"] for task in TASKS}
        if unknown:
            print(f"unknown task id(s): {sorted(unknown)}", file=sys.stderr)
            return 2
    root = Path.cwd()
    results: list[dict] = []
    for task in TASKS:
        if only is not None and task["id"] not in only:
            continue
        sol = Path(args.solutions) / f"{task['id']}.magilingua"
        if not sol.is_file():
            results.append({"id": task["id"], "passed": False, "stage": "missing"})
            continue
        results.append(grade_task(args.binary, task, sol.read_text(), root))
    for r in results:
        print(json.dumps(r))
    if args.json_out:
        Path(args.json_out).write_text(json.dumps(results, indent=2) + "\n")
    passed = sum(1 for r in results if r.get("passed"))
    print(f"# {passed}/{len(results)} passed", file=sys.stderr)
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
