# Magilingua pilot soak — round 5 (different model family) (2026-12-16)

Rounds 1–4 used one model family throughout (26/26 first-submission
passes, repair loop never triggered). Round 5 reran round 4's four
hardest tasks — modules, contracts, balanced BST, file transform —
with a different model family under the same blind protocol, to test
whether that record is about the language/docs or about the model.

## Provider attempts (recorded for reproducibility)

- **Codex GPT-6.3 Astra**: usage limit reached, 0 submissions within
  the round. After the quota resumed much later, both original
  delegates completed **out of band**: `module-stats` failed check
  with E0302 (`xs = push(xs, n)` assigns `Nil` to a `List<Int>`),
  while `balanced-tree` passed first try (exact level-order + height
  output). Neither late result is part of the round-5 cohort or its
  first-submission statistics; they are recorded here so the report
  is not read as claiming GPT never submitted, and as a reminder
  that quota-driven missing data is not the same as failure.
- **Antigravity Gemini**: quota exhausted (~45h reset), 0 submissions
  within the round. All four original delegates later resumed out of
  band and passed first try under the same harness/oracles:
  `module-stats` (`count=4`, `sum=16`), `balanced-tree` (exact
  level-order + height), `file-transform` (exact sorted words,
  `out.txt` verified), and `contracts-clamp` (`5/0/10/skip`). All are
  excluded from the round-5 cohort and its statistics.
- **All late results** (GPT ×2: one E0302 failure, one pass;
  Gemini ×4: four passes) were graded externally with the same
  harness/oracles. They are recorded here only to keep the provider
  history accurate — quota-driven missing data is not the same as
  failure, and late completions are not cohort data.
- **OpenCode DeepSeek (free)**: free usage limit reached, 0 submissions.
- **Kilo Claude**: launched, then cancelled at the user's
  free-models-only direction before any result.
- **Kilo Nemotron 3 Ultra 550B (`:free`)**: completed all four tasks
  plus repairs. This is the round-5 agent model.

## Method

Identical prompts, fixtures, oracles, and no-execution protocol as
round 4. Repairs ran as fresh delegate tasks carrying the submitted
code + verbatim grader diagnostics + one-line language facts derived
from those diagnostics (the stateless fresh-delegate pattern), max 2
rounds. Final passing versions are committed under
`tests/pilot/solutions5/` (gradeable via `--set round4`). Traces here
are from delegate-thread activity records, not self-reports.

## Results

| Task | Round-0 diagnostics | Repairs | Final |
| --- | --- | --- | --- |
| file-transform | E0202 (unannotated lambda params) + cascade | 1 | pass |
| module-stats | E0207 (`var`, `List<Int>()` inventions) | 2 | pass |
| contracts-clamp | E0202 (tuple pattern) + method-call inventions | 1 | pass |
| balanced-tree | E0207 (paren-less `print` inventions) + cascade | 2 | pass |

**0/4 first submissions; 4/4 repaired within protocol (6 feedback
rounds total).** Against rounds 1–4's 26/26 first submissions from
the previous family. The diagnostic loop — untriggered in four
rounds — now has its first measurements:

- **Diagnostics were actionable every round.** Each repair fixed
  exactly the flagged constructs. Remaining failures were the
  agent's *next* invented constructs (comma inside a block,
  immutable-list `push`, `print` of an `Int`), cleared in the
  following round. No diagnostic was misunderstood; no repaired
  submission reached the run stage with wrong logic except
  balanced-tree's print-per-value format, fixed by the round-2
  facts.
- **Rounds-to-pass: 1–2** per task, all within the ≤2 protocol.

## Why round 0 failed (trace evidence)

Thread activity for the four original submissions shows **zero reads
of docs/examples/tests** (file-transform: no tool items at all;
others: one self-write + `cat` to display it, no executions). The
agents generated prompt-only and invented C-family forms:
`var`, `List<Int>()` constructors, method calls
(`content.split(...)`, `.len()`), tuple patterns, paren-less
`print`, `{}` no-op arms, unannotated lambda parameters, missing
match-arm commas. Rounds 1–4's agent made 3–11 doc/example reads
per task. Whether the gap is model capability, grounding behavior
under this provider's tooling, or free-tier size cannot be separated
here — the measured quantity is *this model + provider + protocol*.

Process note: delegates were told to return code only; three wrote
solution files into the shared checkout instead (cleaned up; no
executions occurred — command items were `cat` of their own files).

## Harness hardening landed with this round

Round 4's review left a latent note: a multi-file solution dir could
plant a stale declared `outfile` and false-pass. `grade_task` now
excludes the declared outfile from solution-dir copies, with a
regression test (`test_solution_dir_planted_outfile_not_copied`,
counterfactually verified against the pre-fix harness).

## Biases / confounds

- Capability, grounding, and provider are confounded (above); do not
  read this as a clean family-vs-family language verdict.
- Repair feedback included one-line facts derived from diagnostics
  (e.g. "`print` takes `Str`"), slightly richer than raw diagnostics;
  rounds-to-pass may differ with diagnostics alone.
- Same pinned-rule specs and cheat-sheet as round 4.

## Recommended follow-ups (ranked)

1. **Docs: a "forms that don't exist" note** in `docs/builtins.md` —
   `var` (use `let mut`), method calls (free functions), tuple
   patterns, paren-less `print`, `List<T>()` constructors, `{}`
   arms. Every round-5 round-0 failure came from this list; naming
   them is the cheapest grounding improvement for weaker models.
2. **Rerun one task with enforced doc consultation** (must read
   `builtins.md` first, trace-verified) to separate grounding from
   capability in the round-5 gap.
3. **GPT/Gemini retry when quotas reset** (~45h for Gemini) for a
   frontier cross-family data point, budget permitting.
