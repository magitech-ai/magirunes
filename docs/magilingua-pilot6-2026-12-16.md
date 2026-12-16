# Magilingua pilot soak — round 6 (OpenCode Go cross-family) (2026-12-16)

Round 5's free-provider family failed every first submission (0/4)
and invented syntax forms that round 5's report traced to zero doc
reads. Round 6 reran the same four tasks with four **different
families available through OpenCode Go** — one task each — using the
same blind protocol, plus the "forms that do not exist" guidance
landed in `docs/builtins.md` (magilingua PR #79) included in the
cheat-sheets.

## Models and results

| Task | Model | First submission | Repairs | Tool calls | Program runs |
| --- | --- | --- | --- | --- | --- |
| module-stats | Claude Haiku 5.5 | pass | 0 | 0 | 0 |
| contracts-clamp | Gemini 4 Argon | pass | 0 | 10 | 0 |
| file-transform | GLM-5.3 | pass | 0 | 19 | 0 |
| balanced-tree | DeepSeek V4 Pro | check-clean, wrong output order | 1 (run diff) | 11 | 0 |

**3/4 first-submission passes; the single failure was repaired in
one round** (run-diff feedback: lines swapped, fix was to print
level-order before height). All four final versions pass via
`--set round4` on the 0.3.0 binary; solutions in
`tests/pilot/solutions6/`. Traces are delegate-thread activity
records, not self-reports.

Cross-round comparison of first-submission rates on these four tasks:
round 4 (muse family) 4/4, round 5 (Kilo free Nemotron) 0/4,
round 6 (four OpenCode Go families) 3/4.

## Trace evidence (tool calls per original submission)

- **Claude Haiku**: 0 tool calls — pure prompt answer; passed.
- **Gemini Argon**: 10 calls — builtins doc, contracts example,
  DESIGN.md, several examples, and the parser source (to confirm
  match syntax); passed.
- **GLM-5.3**: 19 calls — deep source reading (`parser.rs`,
  `check.rs`, `types.rs`, `runtime.rs`) to confirm `return`
  behavior, match arms, string concatenation; passed.
- **DeepSeek Pro**: 11 calls — builtins doc, `exprtree` example,
  DESIGN.md, and several examples; check-clean, but printed the
  two required lines in the wrong order — the only error across
  all four submissions was semantic (spec ordering), not syntax.
- No delegate executed a Magilingua program (one `ls` command by
  DeepSeek was directory inspection).

## What this says about round 5

Round 5's round-0 syntax inventions do not reproduce in any
OpenCode Go model, even with zero doc reads (Claude). Two changes
between rounds make a clean attribution impossible: the OpenCode Go
models are different (and stronger) than the free Nemotron, **and**
their cheat-sheets now name the non-existent forms (`var`, `List<T>()`,
method calls, tuples) that round 5 invented. The honest reading is
that the round-5 gap is jointly about model capability and grounding,
and that the docs fix is a cheap, plausible contributor — not a
proven cause.

## Friction findings (round 6)

1. **Spec ordering is the remaining failure class.** DeepSeek had
   correct tree construction and level-order traversal but emitted
   height first. Run-diff feedback fixed it in one round — the
   second diagnostic-loop measurement (round 5: 6 feedback rounds
   for 4 tasks; round 6: 1 for 4 tasks).
2. **Source-diving persists** (GLM read checker/parser internals to
   confirm `return`/match/concatenation) — a residual discoverability
   cost despite the expanded docs. Round 1's grep-heavy pattern is
   back in a stronger form on the hardest task.
3. **No invented syntax anywhere** — the PR #79 "forms that do not
   exist" list plus richer cheat-sheet appears effective, but
   confounded as above.
4. **What worked first try:** namespaced multi-file calls, authored
   contracts with guarded call sites, recursive-enum BFS, and the
   byte-exact write/read-back pipeline.

## Biases / caveats

- One task per model family — family-vs-task confounded; this is a
  cross-family sample, not a controlled A/B.
- Same pinned specs, four tasks reused from round 4; cheat-sheet
  content changed between rounds 5 and 6 (see above).
- Traces are tool-activity records; tool-call counts exclude
  reasoning items and the prompt itself.

## Recommended follow-ups (ranked)

1. **Controlled grounding A/B** on one model with the same task
   twice: cheat-sheet only vs cheat-sheet + mandated doc reads
   (trace-verified). That isolates grounding from capability.
2. **Add an explicit "output line order" checklist** to pilot specs
   (the round-6 failure was ordering, not logic) — harness-side or
   prompt-side, whichever keeps the oracle honest.
3. **Archive a consolidated cross-round results table** in one
   document (rounds 1–6) so future sessions see the whole evidence
   chain without opening six reports.
