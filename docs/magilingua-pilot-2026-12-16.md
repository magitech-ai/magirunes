# Magilingua pilot soak — first run (2026-12-16)

Milestone 7 of the capability doc (`docs/magilingua-agent-capability.md`):
drive the checking/running stack with real agent-authored programs and
measure first-try success, repair needs, and friction.

## Method

- **Harness:** `scripts/magilingua_pilot.py` grades a solution directory:
  `check --json`, then `run` mirroring the corpus-grading aspects of the
  `magilingua_run` tool's fixed policy (tree engine, `--allow io,fs`,
  `--fs-root` at a fresh temp dir, default budgets; harness timeouts/caps
  differ from the tool's and are not part of the mirror claim) and compares
  stdout byte-exactly against an independent Python oracle computed from
  the fixture (never from Magilingua output).
- **Agents:** 12 fresh subagent sessions (same model family as the author —
  see Biases), each given only the task spec, the exact fixture, the exact
  required output, a builtins/language cheat-sheet, and pointers to the
  shipped examples. Solutions are committed under `tests/pilot/solutions/`.
- **Traces:** after grading, every agent was asked to self-report its own
  trace (tool calls by kind, local check/run attempts with exact diagnostic
  codes hit, workarounds, version count). The metrics below combine
  final-answer grading with those trace reports — final answers alone
  hide most of the friction.

## Results (final submitted versions)

| Task | Submitted outcome | Local Magilingua invocations | Versions written |
| --- | --- | --- | --- |
| wordcount-top3 | pass, exact | 2 (check+run) | 1 |
| log-levels | pass, exact | 1 run | 1 |
| csv-category-sums | pass, exact | 1 run | 1 |
| fib15 | pass, exact | 0 | 1 |
| retry-handler | pass, exact | 7 (5 runs, 2 checks) | 3 |
| sort-by-length | pass, exact | 4 (tree/vm/native/check) | 1 |
| json-names | pass, exact | 1 run | 1 |
| file-roundtrip | pass, exact (+ `out.txt` verified) | 1 run | 1 |
| dedupe-order | pass, exact | 4 runs | 2 |
| grade-bands | pass, exact | 4 (3 runs, 1 check) | 1 |
| run-length | pass, exact | 1 run | 1 |
| matrix-rowsums | pass, exact | 6 (5 runs, 1 check) | 1 |

**12/12 submitted versions error-clean at check (one W0001 warning
across the corpus; 11/12 also warning-free) and output-exact.** Across
the traces: ~184 tool calls, ~32 local Magilingua invocations, exactly
**one** real program defect hit and repaired locally (dedupe-order:
E0302 match-arm type mismatch), two E0401s from the agents' own
run-flag omissions/probes, and two W0001 unused-binding warnings
(one repaired pre-submission by the retry agent). Eleven of twelve
agents verified locally before submitting (fib15's agent ran nothing
locally); final answers were never the first execution for most
tasks — "first-try" below means first *submitted* version, not first
attempt.

## Friction, ranked by trace evidence

1. **Discoverability dominates cost.** Reads+greps were ~55% of all tool
   calls. Agents repeatedly grep-verified signatures and syntax that
   shipped examples never show: `parse_int` (0 uses in examples),
   `join` element rendering, `contains` on lists (absent — strings/maps
   only), `panic` as a diverging expression, `break` in `for`, the `nil`
   literal, `not` vs `!`, keyword-only `and`/`or` (symbolic forms are
   lexer errors), string escapes, `Str` ordering, indexed assignment,
   block match arms. Every one of these was resolved by reading tests or
   source — the shipped surface documentation is thinner than the
   language.
2. **No `sort` builtin.** Four agents hand-rolled sorts (bubble ×2,
   selection ×2) after grepping to confirm absence.
3. **No JSON builtin.** The json-names agent hand-parsed via
   `split(text, "\"name\": \"")` — correct here, fragile against any
   spacing/quoting variation.
4. **Stale shipped docs.** `examples/wordcount.magilingua` and the README
   claimed closures/first-class functions unsupported — three agents hit
   the contradiction with the task prompt and resolved it via tests;
   `hello`/`effects` examples declare no effects on `main` despite
   headers saying otherwise, confusing three agents.
5. **Binary not on PATH.** Four agents probed `which magilingua`, failed,
   and hunted `target/{debug,release}` by absolute path.
6. **Missing small helpers**: no `lines`/reverse (trim+split idiom and
   hand-reversal reinvented in 4 tasks); parallel List<Int>/List<Str>
   lockstep for `join` (dedupe).
7. **Annotation pre-emption**: empty-container annotations everywhere
   (never an error, always precautionary) — visible caution, mild cost.

What worked first-try everywhere: effects declarations, `match` on
`Result`/`Option`, capture-by-value closure semantics (including the
mutable-captured-list retry idiom), map `get`+`match`, and checker
diagnostics when hit (the one E0302 was repaired correctly in one edit).

## Biases — read the pass rate with these caveats

- **Same model family** wrote the tasks, the solutions, and the language.
- **Prompts included exact expected outputs** and a builtin cheat-sheet.
- **Tasks were small and well-formed** (no malformed inputs, missing
  files, unicode, or scale); agents could and did self-check locally,
  so repair-loop behavior under *external* diagnostics remains measured
  only once (dedupe's E0302 → one-edit fix).

## Companion documentation fixes (magilingua PR #68)

The cheap fixes the traces justify are proposed in the companion
magilingua PR #68 (this report merges after it):

- `docs/builtins.md` in magilingua: complete builtin signature table plus
  the syntax field-notes agents had to grep for (keyword logic, `nil`,
  escapes, `Str` ordering, indexed assignment, block arms, empty-container
  annotations), linked from the README builtins list.
- Example truthfulness: `hello`/`effects` declare the effects their
  headers claim; wordcount's header no longer claims closures unsupported.

## Recommended follow-ups (ranked)

1. **JSON builtins** (`parse_json`/`to_json`, pure, charged, bounded) —
   closes the top interop gap agents hand-rolled around.
2. **`sort_by` with a closure comparator** — stops every agent
   re-deriving bubble sort; native/tree/vm parity required.
3. **Pilot round 2**: adversarial fixtures (malformed JSON, missing
   input, 100 KiB input, unicode), specs without stated expected output,
   a different model family, and deliberate broken-first-draft repair
   rounds to measure diagnostics actionability under the real loop.
4. **Publish the magilingua crate** so `cargo install magilingua` works
   instead of per-environment source builds (four agents hunted for the
   binary this run).
