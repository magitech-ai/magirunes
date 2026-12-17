# Magilingua pilot program — consolidated results

Ten soak experiments (2026-12-16), all graded against independent
Python oracles under the `magilingua_run` policy. The no-local-execution
protocol began in round 2; round 1 explicitly measured ~32 local
Magilingua invocations. Each round's report holds the full evidence;
this page is the index.

## Cross-round table

| Round | Agents / tasks | Model family | First-submission pass | Repair rounds | Notes |
| --- | --- | --- | --- | --- | --- |
| 1 | 12 | muse (same family as author) | 12/12 | 0 | Spec-only prompts *with* expected outputs; agents discovered builtins via doc/source greps; one E0302 fixed pre-submission. |
| 2 | 6 | muse | 6/6 | 0 | Adversarial fixtures (malformed JSON, missing file, ~108 KiB, unicode); after `docs/builtins.md` landed, tool calls fell from ~15/task to ~3/task. |
| 3 | 4 | muse | 4/4 | 0 | Forced repair design (seeded broken draft); agent fixed all defects proactively; loop still untriggered. |
| 4 | 4 | muse | 4/4 | 0 | Capability edge: modules, contracts, recursive-enum BFS, byte-exact file pipeline. |
| 5 | 4 | Kilo free Nemotron | **0/4** | 6 (1–2 per task) | First diagnostic-driven repairs; all round-0 failures were invented C-like syntax; zero doc reads in thread traces. GPT/Gemini/DeepSeek-free provider limits documented in the round report. |
| 6 | 4 | four OpenCode Go families (Claude Haiku, Gemini Argon, GLM-5.3, DeepSeek Pro) | 3/4 | 1 | Single failure was output-line order (check-clean, wrong stdout); no invented syntax; 0/10/32/11 read-only tool calls per submission. |
| A/B | 2 (one model, two prompts) | DeepSeek V4.1 Flash | 2/2 | 0 | Mandated-doc-read A/B had no contrast — control self-grounded with 5 reads vs 2; negative result reported, capability vs grounding still confounded. |
| 7 | 1 large program (2 files, 102 lines) | DeepSeek V4 Pro | 1/1 | 0 | Modules + contracts + JSON IO + sort_by + byte-exact out.txt read-back; 16 read-only tool calls. Prose-prefixed reply exposed a harness gap; `--from-response` added and hardened. |
| 8 | 1 large program (2 files, 106 lines) | DeepSeek V4.1 Flash | 1/1 | 0 | Identical task/prompt to round 7 on a weaker flash model; passed first try with 10 read-only calls. No provider-specific cliff reproduced. |
| 9 | 1 large program (3 files, 93 lines) | DeepSeek V4 Pro | 1/1 | 0 | 120-object JSON fixture + second imported module; first-try pass with 33 read-only tool calls (21 reads, 8 greps, 4 shell listings); prose prefix graded via hardened --from-response. |

Totals: 26/26 first submissions in rounds 1–4; 0/4 then full repair
in round 5; 3/4 + one repair in round 6; A/B both pass; rounds 7
and 8 (largest tasks) both pass first try; round 9 scales input to 120 objects with a second module and also passes. Two
diagnostic classes have now been measured: parse/check errors
(round 5, actionable every round) and a pure run-diff line-order
error (round 6, fixed in one round).

## Spec-hygiene checklist (for future pilot authors)

Derived from observed failures; pin these in the task text so the
harness oracle stays the sole source of truth:

1. **Output line order** — state it explicitly. Round 6's only
   failure was a check-clean program printing height before the
   level-order line. "Print A then B" beats "print A and B".
2. **Trailing newline / blank-line behavior** — say whether the
   last line is terminated, and whether `print` of raw file content
   would add an extra newline (rounds 1–4 ambiguity).
3. **Error strings** — pin exact text (`error`, `skip`, `no input`)
   rather than "handle errors gracefully" (rounds 2–5).
4. **Tie-breaks and comparators** — pin both keys and directions;
   rounds 3/4 used composite `sort_by` keys successfully.
5. **Fixture shape** — pin whitespace rules (space vs any
   whitespace), integer grammar (negatives, zero, `+`), and whether
   duplicate/malformed lines are skipped.
6. **Outfile semantics** — state the file name and byte content;
   harness enforces declared outfiles and excludes planted copies
   from multi-file solution dirs.
7. **Repair protocol** — pass verbatim diagnostics (check codes or
   output diffs) to a fresh session, with the exact submitted code;
   record the round number per task. Seed richer hints only with
   disclosure, since round 5's repairs included one-line facts
   beyond raw diagnostics.

## Reports

- `docs/magilingua-pilot-2026-12-16.md` — round 1 (12 tasks)
- `docs/magilingua-pilot2-2026-12-16.md` — round 2 (6 tasks)
- `docs/magilingua-pilot3-2026-12-16.md` — round 3 (4 tasks)
- `docs/magilingua-pilot4-2026-12-16.md` — round 4 (4 tasks)
- `docs/magilingua-pilot5-2026-12-16.md` — round 5 (cross-family, repair loop)
- `docs/magilingua-pilot6-2026-12-16.md` — round 6 (OpenCode Go families)
- `docs/magilingua-pilot-grounding-ab-2026-12-16.md` — A/B grounding experiment
- `docs/magilingua-pilot7-2026-12-16.md` — round 7 (large end-to-end program)
- `docs/magilingua-pilot8-2026-12-16.md` — round 8 (weaker model, same task)
- `docs/magilingua-pilot9-2026-12-16.md` — round 9 (scale-up: 120 objects + second module)

## Standing caveats

Same-model-family bias applies to rounds 1–4; rounds 5–6 trade that
for one-task-per-model and prompt-content confounds. The repair loop
has now run 7 rounds total (6 in round 5, 1 in round 6) — enough to
show diagnostic actionability, not enough for pass-rate statistics.
All traces are self-reports (rounds 1–4) or delegate-activity
records (rounds 5–7), disclosed per report.
