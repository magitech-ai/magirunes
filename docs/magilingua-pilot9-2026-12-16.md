# Magilingua pilot soak — round 9 (scale-up) (2026-12-16)

Last ranked follow-up from rounds 7–8: scale the end-to-end task's
**input** from 7 to 120 JSON objects and require a third file (a
second imported module), to probe whether volume or multi-module
composition creates a first-submission failure.

## Task

`--set round9`, `agent-report-large`: same pipeline as rounds 7–8
(parse JSON array → skip non-integer scores → clamp via contracted
`lib.normalize` → filter ≥50 → sort by score desc/name asc via
`sort_by` → JSON object via constructors → write `out.txt` with
trailing newline → read back and print), but the fixture has 120
objects and the program must import both `logic.magilingua` (record
type + contract) and `format.magilingua` (`fmt.render` wraps
`to_json`). Prompt was spec-only: no fixture or expected output.
Grading enforces stdout and `out.txt` byte-exactly against the same
independent Python oracle.

## Result

**First submission passed, 0 repair rounds.** Output and outfile
matched the 60-entry canonical JSON result exactly. The solution
is 93 lines across three files (15 + 3 + 75); the reply again had a
prose prefix before the `FILE:` blocks, and was graded unchanged via
`--from-response` (the hardened parser from PR #190).

Trace: 33 read-only tool calls (21 file reads, 8 grep searches, 4 read-only shell listings),
zero program executions, zero file edits. The agent read the
builtins reference, module/contracts examples, and more of the
source tree before writing.

## Interpretation

Scaling JSON input from 7 to 120 objects (~16×) and adding a second
module did **not** produce a first-submission failure on this model.
The program stayed at ~93 lines — the task's complexity was in data
volume and module wiring, not source length — so this does **not**
establish a ~200-line ceiling. What it does show: budgets, JSON
accessor loops, and namespaced imports hold up at 120 objects under
the default policy, with an agent that grounds itself in the shipped
docs/examples.

Combined with rounds 7–8 (both first-try passes at ~100 lines), the
pilot program ends without finding a language-surface cliff on
OpenCode Go models. The round-5 failure remains the only broad
first-submission failure, tied to that specific free provider/model
and its weaker prompt context (round 8's weaker OpenCode Go flash
model passed the same task).

## Caveats

- One task, one model, one run — no statistical claim about scale.
- The agent's source did not grow to the ~150–200-line target; a
  true long-program test would need a task the model cannot compress.
- Traces are delegate-activity records, per PR #190's harness path.

## Recommended follow-ups

1. **Stop expanding the pilot** — nine rounds plus A/B have mapped
   first-submission behavior, two repair classes, grounding, model
   and scale effects. Further rounds would add little information.
2. **Cut the next release** if language work resumes: crates.io
   0.3.0 predates the docs fixes in magilingua PR #77–#79; bundle
   them with any future code change rather than a docs-only publish.
3. **Archive the pilot corpus** as a golden dataset (`tests/pilot/`
   in magirunes) for future regression checks of the check/run stack.
