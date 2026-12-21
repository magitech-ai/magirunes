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
        [--set round1|round2|round3|round4|round7]

Exit code 0 iff every selected task passes (check error-clean
— warnings allowed — and exact stdout match). Per-task
results are printed as JSON lines.
"""

from __future__ import annotations

import argparse
import json
import re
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


# --- Round 2 (adversarial fixtures; spec-only prompts, external
# repair loop — see docs/magilingua-pilot2-2026-12-16.md) ---


def _oracle_json_ages(text: str) -> str:
    data = json.loads(text)
    total = 0
    best_name = ""
    best_age = -1
    for item in data:
        age = item.get("age")
        if not isinstance(age, int) or isinstance(age, bool):
            age = 0
        total += age
        if age > best_age:
            best_age = age
            best_name = item["name"]
    return f"total={total}\noldest={best_name}\n"


def _oracle_json_malformed(text: str) -> str:
    try:
        json.loads(text)
    except Exception:
        return "parse error\n"
    return "ok\n"


def _oracle_unicode_words(text: str) -> str:
    words = sorted(set(text.split()), key=lambda w: (len(w), w))
    return "".join(f"{w} {len(w)}\n" for w in words)


def _oracle_big_sum(text: str) -> str:
    return f"{sum(int(x) for x in text.split())}\n"


def _oracle_csv_to_json(text: str) -> str:
    totals: dict[str, int] = {}
    for line in text.splitlines():
        if not line.strip():
            continue
        cat, amount = line.split(",", 1)
        totals[cat] = totals.get(cat, 0) + int(amount)
    return json.dumps(totals, sort_keys=True, separators=(",", ":")) + "\n"


_BIG_FIXTURE = "".join(f"{i}\n" for i in range(1, 20001))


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
        "outfile": "out.txt",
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

TASKS_ROUND2: list[dict] = [
    {
        "id": "json-ages",
        "fixture": (
            '[{"name": "ada", "age": 36}, {"name": "alan"},'
            ' {"name": "grace", "age": 85}, {"name": "edsger", "age": "x"},'
            ' {"name": "barbara", "age": 85}]\n'
        ),
        "oracle": _oracle_json_ages,
        "needs_input": True,
    },
    {
        "id": "json-malformed",
        "fixture": '[{"name": "ada",}, {"name": "alan"}]\n',
        "oracle": _oracle_json_malformed,
        "needs_input": True,
    },
    {
        "id": "missing-input",
        "fixture": "",
        "oracle": lambda _t: "no input\n",
        "needs_input": False,
    },
    {
        "id": "unicode-words",
        "fixture": "café thé résumé naïve über café\n",
        "oracle": _oracle_unicode_words,
        "needs_input": True,
    },
    {
        "id": "big-sum",
        "fixture": _BIG_FIXTURE,
        "oracle": _oracle_big_sum,
        "needs_input": True,
    },
    {
        "id": "csv-to-json",
        "fixture": "books,12\nfood,7\nbooks,3\ntravel,20\nfood,8\n",
        "oracle": _oracle_csv_to_json,
        "needs_input": True,
    },
]


# --- Round 3 (forced external repair loop; seeded-broken draft
# for repair-draft — see docs/magilingua-pilot3-2026-12-16.md) ---


def _oracle_json_build(text: str) -> str:
    totals: dict[str, int] = {}
    for line in text.splitlines():
        if not line.strip():
            continue
        cat, amount = line.split(",", 1)
        totals[cat] = totals.get(cat, 0) + int(amount)
    return json.dumps(totals, sort_keys=True, separators=(",", ":")) + "\n"


def _oracle_sort_records(text: str) -> str:
    rows = []
    for line in text.splitlines():
        if not line.strip():
            continue
        name, score = line.split(" ", 1)
        rows.append((name, int(score)))
    rows.sort(key=lambda r: (-r[1], r[0]))
    return "".join(f"{name} {score}\n" for name, score in rows)


def _oracle_repair_draft(text: str) -> str:
    evens = [int(t) for t in text.split() if _is_int(t) and int(t) % 2 == 0]
    return f"count={len(evens)}\nsum={sum(evens)}\n"


def _is_int(tok: str) -> bool:
    try:
        int(tok)
    except ValueError:
        return False
    return True


def _oracle_json_lines(text: str) -> str:
    values = []
    for line in text.splitlines():
        if not line.strip():
            continue
        try:
            values.append(json.loads(line))
        except Exception:
            continue
    return json.dumps(values, separators=(",", ":")) + "\n"


TASKS_ROUND3: list[dict] = [
    {
        "id": "json-build",
        "fixture": "books,12\nfood,7\nbooks,3\ntravel,20\nfood,8\n",
        "oracle": _oracle_json_build,
        "needs_input": True,
    },
    {
        "id": "sort-records",
        "fixture": "ada 36\nalan 41\ngrace 85\nedsger 41\n",
        "oracle": _oracle_sort_records,
        "needs_input": True,
    },
    {
        "id": "repair-draft",
        "fixture": "3 -4 7 0 12 x 8\n",
        "oracle": _oracle_repair_draft,
        "needs_input": True,
    },
    {
        "id": "json-lines-array",
        "fixture": '1\n"x"\nnotjson\n[2, 3]\n\ntrue\n',
        "oracle": _oracle_json_lines,
        "needs_input": True,
    },
]


# --- Round 4 (capability edge: modules, contracts, balanced BST,
# file transform — see docs/magilingua-pilot4-2026-12-16.md) ---


def _oracle_module_stats(text: str) -> str:
    evens = [int(t) for t in text.split() if _is_int(t) and int(t) % 2 == 0]
    return f"count={len(evens)}\nsum={sum(evens)}\n"


def _oracle_contracts_clamp(text: str) -> str:
    out = []
    for line in text.splitlines():
        if not line.strip():
            continue
        parts = line.split(" ")
        try:
            x, lo, hi = (int(p) for p in parts)
        except ValueError:
            out.append("skip")
            continue
        if lo > hi:
            out.append("skip")
        else:
            out.append(str(min(max(x, lo), hi)))
    return "".join(s + "\n" for s in out)


def _oracle_balanced_tree(text: str) -> str:
    xs = [int(t) for t in text.split()]

    def build(lo: int, hi: int) -> tuple[int, tuple | None, tuple | None] | None:
        if lo >= hi:
            return None
        mid = (lo + hi) // 2
        return (xs[mid], build(lo, mid), build(mid + 1, hi))

    def level_order(node: tuple | None) -> list[int]:
        if node is None:
            return []
        out: list[int] = []
        queue = [node]
        head = 0
        while head < len(queue):
            val, left, right = queue[head]
            head += 1
            out.append(val)
            if left is not None:
                queue.append(left)
            if right is not None:
                queue.append(right)
        return out

    def height(node: tuple | None) -> int:
        if node is None:
            return 0
        return 1 + max(height(node[1]), height(node[2]))

    tree = build(0, len(xs))
    return " ".join(str(v) for v in level_order(tree)) + f"\n{height(tree)}\n"


def _oracle_file_transform(text: str) -> str:
    words = text.split()
    words.sort(key=lambda w: (len(w), w))
    return "".join(w + "\n" for w in words)


# --- Round 7 (one larger end-to-end program: modules + contracts +
# Json IO + sort_by + file round-trip) ---


def _oracle_agent_report(text: str) -> str:
    data = json.loads(text)
    kept: dict[str, int] = {}
    for item in data:
        score = item.get("score")
        if not isinstance(score, int) or isinstance(score, bool):
            continue
        norm = min(max(score, 0), 100)
        if norm < 50:
            continue
        kept[item["name"]] = norm
    return json.dumps(kept, sort_keys=True, separators=(",", ":")) + "\n"


_AGENT_REPORT_FIXTURE = (
    '[{"name": "ada", "score": 36, "group": "a"},'
    ' {"name": "alan", "score": 41, "group": "b"},'
    ' {"name": "grace", "score": 85, "group": "a"},'
    ' {"name": "edsger", "score": -5, "group": "b"},'
    ' {"name": "barbara", "score": 85, "group": "a"},'
    ' {"name": "nobody", "score": "x", "group": "c"},'
    ' {"name": "linus", "score": 49, "group": "c"}]\n'
)

TASKS_ROUND7: list[dict] = [
    {
        "id": "agent-report",
        "fixture": _AGENT_REPORT_FIXTURE,
        "oracle": _oracle_agent_report,
        "needs_input": True,
        "outfile": "out.txt",
    },
]

# --- Round 9 (scale-up: 120 JSON objects + a second module) ---

_LARGE_FIXTURE = (
    json.dumps(
        [
            {
                "name": f"agent-{i:03d}",
                "score": (i * 7) % 140 - 20,
                "group": f"g{i % 5}",
            }
            for i in range(120)
        ],
        separators=(",", ":"),
    )
    + "\n"
)

TASKS_ROUND9: list[dict] = [
    {
        "id": "agent-report-large",
        "fixture": _LARGE_FIXTURE,
        "oracle": _oracle_agent_report,
        "needs_input": True,
        "outfile": "out.txt",
    },
]

TASKS_ROUND4: list[dict] = [
    {
        "id": "module-stats",
        "fixture": "3 -4 7 0 12 x 8\n",
        "oracle": _oracle_module_stats,
        "needs_input": True,
    },
    {
        "id": "contracts-clamp",
        "fixture": "5 0 10\n-3 0 10\n15 0 10\n7 10 0\n",
        "oracle": _oracle_contracts_clamp,
        "needs_input": True,
    },
    {
        "id": "balanced-tree",
        "fixture": "1 2 3 4 5 6 7 8 9 10 11 12 13 14 15\n",
        "oracle": _oracle_balanced_tree,
        "needs_input": True,
    },
    {
        "id": "file-transform",
        "fixture": "banana fig cherry apple kiwi plum\n",
        "oracle": _oracle_file_transform,
        "needs_input": True,
        "outfile": "out.txt",
    },
]


def _run(binary: str | list[str], args: list[str], cwd: Path) -> tuple[int, dict]:
    prefix = [binary] if isinstance(binary, str) else list(binary)
    try:
        proc = subprocess.run(
            [*prefix, *args],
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


def grade_task(
    binary: str | list[str], task: dict, source: str | Path, root: Path
) -> dict:
    result: dict = {"id": task["id"]}
    with tempfile.TemporaryDirectory(prefix="magilingua-pilot-") as td:
        work = Path(td)
        if isinstance(source, Path):
            # Multi-file solution directory: copy every file into
            # the work dir; main.magilingua is the entry point
            # (round-4 module tasks).
            for path in sorted(source.rglob("*")):
                if path.is_file():
                    rel = path.relative_to(source)
                    # A declared outfile must be produced by the
                    # run, never planted by the solution dir
                    # (PR #182 review latent note).
                    if task.get("outfile") and rel == Path(task["outfile"]):
                        continue
                    dest = work / rel
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    dest.write_bytes(path.read_bytes())
            program = work / "main.magilingua"
        else:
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
        # A declared outfile must also match byte-exactly; a
        # wrong or missing file fails the task even when stdout
        # is exact (round-1 B1 enforcement, generalized).
        if task.get("outfile"):
            written = work / task["outfile"]
            matches = written.is_file() and written.read_text() == expected
            result["outfile_matches"] = matches
            result["passed"] = bool(result["passed"] and matches)
    return result


_FILE_BLOCK = re.compile(
    r"^[ \t]*FILE:[ \t]*(?P<path>[^\s`]+)[ \t]*\r?\n"
    r"```[a-zA-Z0-9_]*\r?\n(?P<body>.*?)```",
    re.MULTILINE | re.DOTALL,
)


def parse_file_response(text: str) -> dict[str, str]:
    """Extract `FILE: path` + fenced blocks from an agent response.

    Prose before/between blocks is ignored. Agents sometimes add
    commentary despite a code-only instruction; grading the response
    as-is would fail such a submission for the wrong reason.
    """
    blocks: dict[str, str] = {}
    for match in _FILE_BLOCK.finditer(text):
        path = match.group("path").strip()
        if path and path not in blocks:
            blocks[path] = match.group("body")
    return blocks


def materialize_response(response_path: Path, task_ids: list[str]) -> Path | None:
    """Write a response's FILE: blocks into a fresh solutions dir."""
    blocks = parse_file_response(response_path.read_text())
    if not blocks:
        print("no FILE: blocks found in response", file=sys.stderr)
        return None
    if len(task_ids) != 1:
        print(
            "--from-response supports exactly one selected task; use --only",
            file=sys.stderr,
        )
        return None
    dest = Path(tempfile.mkdtemp(prefix="magilingua-response-"))
    if len(blocks) > 1 or any("/" in p for p in blocks):
        base = dest / task_ids[0]
        for path, body in blocks.items():
            rel = Path(path)
            # Agent-controlled paths must stay inside the temp dir:
            # no absolute paths and no `..` traversal (review blocker).
            if rel.is_absolute() or ".." in rel.parts:
                print(f"unsafe FILE: path {path!r}", file=sys.stderr)
                return None
            target = base / rel
            if not target.resolve().is_relative_to(base.resolve()):
                print(f"unsafe FILE: path {path!r}", file=sys.stderr)
                return None
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(body)
    else:
        path, body = next(iter(blocks.items()))
        (dest / f"{task_ids[0]}.magilingua").write_text(body)
    return dest


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--solutions", help="Dir of <task-id>.magilingua (or <task-id>/ dirs)"
    )
    parser.add_argument(
        "--from-response",
        help="File holding an agent reply with FILE: <path> + fenced blocks",
    )
    parser.add_argument("--binary", default="magilingua")
    parser.add_argument("--json-out", default=None)
    parser.add_argument("--only", default=None, help="Comma-separated task ids")
    parser.add_argument(
        "--set",
        default="round1",
        choices=["round1", "round2", "round3", "round4", "round7", "round9"],
    )
    args = parser.parse_args()
    if not args.solutions and not args.from_response:
        parser.error("provide --solutions or --from-response")

    tasks = (
        TASKS_ROUND2
        if args.set == "round2"
        else TASKS_ROUND3
        if args.set == "round3"
        else TASKS_ROUND4
        if args.set == "round4"
        else TASKS_ROUND7
        if args.set == "round7"
        else TASKS_ROUND9
        if args.set == "round9"
        else TASKS
    )
    only = set(args.only.split(",")) if args.only else None
    if only is not None:
        unknown = only - {task["id"] for task in tasks}
        if unknown:
            print(f"unknown task id(s): {sorted(unknown)}", file=sys.stderr)
            return 2
    solutions_dir = Path(args.solutions) if args.solutions else None
    if args.from_response:
        selected_ids = [t["id"] for t in tasks if only is None or t["id"] in only]
        solutions_dir = materialize_response(Path(args.from_response), selected_ids)
        if solutions_dir is None:
            return 2
    assert solutions_dir is not None
    root = Path.cwd()
    results: list[dict] = []
    for task in tasks:
        if only is not None and task["id"] not in only:
            continue
        sol = solutions_dir / f"{task['id']}.magilingua"
        sol_dir = solutions_dir / task["id"]
        if sol_dir.is_dir():
            results.append(grade_task(args.binary, task, sol_dir, root))
        elif not sol.is_file():
            results.append({"id": task["id"], "passed": False, "stage": "missing"})
            continue
        else:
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
