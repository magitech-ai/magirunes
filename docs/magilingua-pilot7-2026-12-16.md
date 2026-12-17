# Magilingua pilot soak — round 7 (large end-to-end program) (2026-12-16)

Follow-up to the consolidated index
(`docs/magilingua-pilot-summary.md`): one larger program combining
every capability exercised in rounds 1–6, on one of the stronger
available OpenCode Go models, to find where first-submission failure
begins under realistic agent load.

## Task and harness

- **Model**: `opencode-go/deepseek-v4-pro` (same family that needed
  one run-diff repair on `balanced-tree` in round 6).
- **Task** (`--set round7`, `agent-report`): two files — a namespaced
  library defining a record type and a `normalize` function with
  `requires`/`ensures` contracts, and a `main.magilingua` that parses
  a JSON array of objects via `parse_json` and accessors, skips
  missing/non-integer scores, clamps with the contracted library
  function, filters at 50, sorts by (score desc, name asc) with
  `sort_by`, builds a JSON object with constructors, writes it with a
  trailing newline to `out.txt`, and prints the read-back content.
  No fixture contents or expected output were given to the agent.
- **Oracle**: independent Python computation of the filtered,
  clamped, sorted name→score map, emitted as compact sorted-key JSON;
  harness enforces stdout and `out.txt` byte-exactly.
- A hand-written smoke solution verified the harness before the
  delegate ran (1/1, exit 0). Solutions: `tests/pilot/solutions7/`.
- Protocol: no local program execution by the agent, ≤2 external
  repair rounds. Trace evidence is a delegate-thread activity record.

## Result

**First submission passed: 1/1, 0 repair rounds.** Output exactly
`{"barbara":85,"grace":85}\n`; `out.txt` byte-identical. The solution
is 102 lines (15 library + 87 main) — below the ~150-line target,
but every required surface is present and used idiomatically:
namespaced qualified type/constructor (`lib.Entry`,
`lib.normalize`), all three contract clauses, nested `Option<Json>`
unwrapping before scalar accessors, a typed comparator lambda, JSON
constructors, and the write/read-back pipeline.

Trace: 16 read-only tool calls (10 file reads, 5 file searches, 1
directory listing) — the agent read the builtins reference, the
new modules example, the contracts example, and the rest of
`examples/` before writing. No program executions, no file edits,
no invented syntax forms.

## Friction / caveats

- **Return-format slip (fixed in this PR)**: the agent prepended
  prose ("I've reviewed the language reference…") before the two
  `FILE:` blocks despite "No other explanation". A raw-response
  grader would have failed it for the wrong reason. The harness now
  has `--from-response FILE`, which extracts `FILE:`-labelled fenced
  blocks and ignores surrounding prose; the prose-prefixed reply was
  re-graded through that path (1/1, `outfile_matches: true`), with a
  unit test for the parser.
- **One task, one model**: a first-try pass on a 102-line program
  does not establish a general line-count threshold; it extends the
  observed ceiling from the ~40-line round-4 tasks to ~100 lines.
- A direct run of the committed solution without `input.txt` prints
  `error` by design — grading supplies the fixture in the work dir.

## Interpretation

No first-submission failure appeared at ~100 lines with a stronger
model that had previously needed one repair. Combined with
round 5 (weak model, 0/4) and round 6 (mixed strong families, 3/4),
the evidence still points at model capability/grounding rather than
a language-surface cliff at this size. A genuine failure threshold,
if one exists, is above the program size tested here.

## Recommended follow-ups (ranked)

1. **Scale the same task** with a larger fixture (100+ JSON objects)
   and an additional module to probe ~200 lines before declaring a
   ceiling.
2. **Pilot round 8 with a weaker model on this same task** — the
   cleanest single-factor comparison against round 7's pass (the
   prose-prefix issue is resolved by `--from-response`).
