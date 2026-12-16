# Magilingua pilot soak — round 3 (2026-12-16)

Follow-ups to `docs/magilingua-pilot-2026-12-16.md` (round 1) and
`docs/magilingua-pilot2-2026-12-16.md` (round 2). Round 3 targeted the
one quantity rounds 1–2 never measured — repair under external
diagnostics — and exercised the 0.3.0 surface (`Json` constructors,
`sort_by`) shipped since round 2.

## Method (differences from round 2)

- **Forced-failure design:** one task (`repair-draft`) seeds a broken
  program with defects at three stages — a bare-assignment match arm
  (parse, E0203), `effects(io)` missing `fs` (checker, E0403), and
  wrong logic (counts every integer, never accumulates `sum`; wrong
  error output) — and asks the agent to repair it to spec. Protocol:
  no local runs; grader feedback (check diagnostics or run diff) for
  up to 2 repair rounds (3 for `repair-draft`, whose defects span
  three stages).
- **New-surface tasks:** building JSON via constructors (instead of
  hand-concatenated strings) and composite-key ordering via
  `sort_by` over records — the two round-2 workarounds, retested with
  the fixes shipped.
- Grading: `scripts/magilingua_pilot.py --set round3` against
  independent Python oracles, binary = installed `magilingua 0.3.0`
  (the crates.io release). Solutions in `tests/pilot/solutions3/`.
  Traces by self-report, as before.

## Results

| Task | Outcome | Feedback rounds | Tool calls | Local runs |
| --- | --- | --- | --- | --- |
| json-build | pass submission 1 | 0 | 8 | 0 |
| sort-records | pass submission 1 | 0 | 11 | 0 |
| repair-draft | pass submission 1 | 0 | 5 | 0 |
| json-lines-array | pass submission 1 | 0 | 5 | 0 |

**4/4 first-submission passes; 0 grader-feedback rounds consumed;
29 tool calls total; 0 shell invocations (protocol held).**

The repair-draft agent fixed **all five** seeded defects (parse arm
shape, missing `fs`, parity gating, sum accumulation, error output)
proactively in its first submission — from reading the visible draft
against the spec, with no diagnostic ever fed back. So even the
forced-failure design did not trigger the feedback loop: with the
code in front of them, agents repair in one shot. **Diagnostic-driven
repair remains unmeasured after three rounds (18 tasks, 0 feedback
rounds)** — not because diagnostics failed, but because nothing
reached submission broken. What is measured, increasingly firmly:
first-submission correctness under spec-only prompts with no local
execution (agents self-rated 75–90% confidence; actual: 4/4).

Full-corpus regression on the 0.3.0 binary: round 1 12/12, round 2
6/6, round 3 4/4 (22/22 tasks).

## Friction findings (round 3)

1. **Wildcard patterns still undiscoverable from docs/examples.**
   Two agents grep-verified `Result.Err(_)` in the test suite before
   using it; `docs/builtins.md` shows `Result.Ok(v)` shapes but no
   `Err(_)`/`Some(_)` wildcard example. One-line docs fix (below).
2. **`sort_by` semantics verified in tests, not docs.** The
   sort-records agent read `tests/cli.rs` to confirm
   "`less(a, b)` true ⇒ a first" and copied the comparator shape.
   The builtins row states it; an example in the doc would remove
   the test-diving.
3. **Defensive over-engineering persists** (sort-records hand-tokenized
   over `chars`/`contains` instead of trusting the spec's
   single-space format) — harmless here, but it is residual
   caution from round-1 discoverability pain, now mostly self-imposed.
4. **Nested-match composition** was the most-cited uncertainty
   (match-in-match-in-block-arm shapes verified piecewise from
   examples); all agents composed them correctly blind.
5. **What worked first-try blind:** `json_object`/`json_from_int`/
   `json_array`/`to_json` construction (no more hand-built JSON
   strings), `sort_by` over records with a composite comparator,
   `parse_json` per-line with skip-on-Err, negative-even parity via
   `% 2 == 0` (both conventions agree at equality-to-zero), and
   one-shot multi-defect draft repair.

## Biases

- Same model family throughout (tasks, solutions, language, docs);
  a different family remains the largest untested variable.
- Cheat-sheet + `docs/builtins.md` pointers are now rich; round 3
  measures the documented surface, not cold discovery.
- The feedback loop's non-triggering is itself confounded: visible
  drafts/code let agents self-repair before submission. A future
  protocol that withholds the agent's own code between rounds would
  be artificial; the realistic trigger is harder tasks (below).

## Recommended follow-ups (ranked)

1. **Docs micro-fix:** wildcard pattern forms (`Err(_)`, `Some(_)`),
   a `sort_by` comparator example, and one nested-match shape in
   `docs/builtins.md` syntax notes (next magilingua PR).
2. **Pilot round 4 at the capability edge:** multi-file programs
   (`import` / `import "..." as alias`), contracts
   (`requires`/`ensures` authoring), and one larger algorithmic
   task — the remaining unexercised surface where first-submission
   failure (and thus the repair loop) is plausible.
3. **A different model family** for at least one batch, to bound
   the same-family bias that all three rounds share.
