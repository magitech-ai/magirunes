# Magilingua pilot soak — round 2 (2026-12-16)

Follow-up to `docs/magilingua-pilot-2026-12-16.md` (round 1), addressing
its ranked recommendations: probe the new surface (`sort`, `Json`
builtins, `docs/builtins.md`) with adversarial fixtures, spec-only
prompts, and a forced external check/repair loop.

## Method (differences from round 1)

- **Spec-only prompts:** no exact fixture contents and no expected
  outputs in the task text — agents had to implement the described
  format and edge rules, not pattern-match a known answer.
- **No local execution:** agents were instructed not to run or check
  their programs; the grader runs them and (had anything failed)
  would have returned diagnostics for up to 2 repair rounds. This
  isolates the external repair loop round 1 never measured.
- **Adversarial fixtures:** malformed JSON, a missing input file,
  ~108 KiB of integers, unicode words, JSON with missing/non-integer
  fields and age ties.
- **Updated cheat-sheet:** round-1 essentials plus `sort` and the
  `Json` builtins, a pointer to `docs/builtins.md`, and the
  match-arm block-form note.
- Grading: `scripts/magilingua_pilot.py --set round2` against
  independent Python oracles; solutions in `tests/pilot/solutions2/`.
  Traces again by self-report.

## Results

| Task | First submission | Repair rounds | Tool calls | Local runs |
| --- | --- | --- | --- | --- |
| json-ages | pass, exact | 0 | 4 (3 reads, 1 glob) | 0 |
| json-malformed | pass, exact | 0 | 0 | 0 |
| missing-input | pass, exact | 0 | 2 | 0 |
| unicode-words | pass, exact | 0 | 2 (reads) | 0 |
| big-sum | pass, exact | 0 | 5 | 0 |
| csv-to-json | pass, exact | 0 | 5 (reads) | 0 |

**6/6 first-submission external passes; 0 repair rounds consumed;
0 local invocations (protocol held: 0 shells across all six agents);
18 total tool calls (~3/task, vs round 1's ~184, ~15/task).**

The repair loop is therefore *still* unmeasured — nothing failed
blind. What round 2 did measure cleanly is the documentation effect:
in round 1, ~55% of calls were grep-verifying signatures examples
never showed; in round 2 the agents' calls are almost all single
reads of `docs/builtins.md`/examples (one agent needed none at all,
working purely from the cheat-sheet). Signature-verification friction
is, by this evidence, fixed by the reference doc.

## Friction findings (round 2)

1. **No `Json` constructor.** csv-to-json hand-built its JSON output
   string (`"\"" + category + "\":" + str(total)`) because `Json`
   values come only from `parse_json`. Correct under the spec's
   simple-keys guarantee, fragile in general (escaping, ordering).
   A builder (e.g. object/array constructors) is the next interop
   gap.
2. **Composite-key ordering still hand-rolled.** unicode-words wrote
   an O(n²) insertion sort keyed by (length, word) because `sort`
   orders homogeneous elements only. The `sort_by` closure-comparator
   follow-up from round 1 remains the right fix.
3. **Defensive hedges where docs weren't read.** json-ages added a
   no-op `Option.None` arm to neutralize a possible inclusive
   `range` endpoint (the docs agents who read `builtins.md` had no
   such doubt). Residual discoverability cost is now "didn't read
   the reference", not "reference doesn't say".
4. **Spec ambiguities agents flagged (arms grading didn't exercise):**
   - trailing-newline reading for missing-input's Ok arm (literal
     append vs normalize) — the fixture is absent by design, so
     only the Err arm is measured;
   - empty-array `oldest=` and valid-JSON-non-array → `error`
     choices in json-ages (agent chose `error`; untested);
   - `parse_int` on a leading `+` (big-sum; fixture has none).
   These are spec-writing lessons for future pilots (pin such rules
   in the task text), not language defects.
5. **Unicode counting precision.** Agents were unsure whether
   `len(Str)` counts grapheme clusters or Unicode scalars (it is
   scalars, matching Python's `len` here). One clarifying phrase in
   `docs/builtins.md` ("Unicode scalar values") closes it.
6. **What worked blind, first try, every time:** `parse_json` +
   accessors incl. strict `json_int` (missing/non-integer → 0),
   malformed-JSON `Err` handling, `read_file` Err on missing file,
   ~108 KiB input within default budgets, unicode char lengths and
   ordering, match-arm block syntax for assignments.

## Biases

- Same model family wrote tasks, solutions, and (now) the docs being
  measured; round 2 partly measures the documentation fix landing
  between rounds (confounded with task difficulty).
- Cheat-sheet was richer in round 2 (new builtins + block-arm note).
- Repair-loop actionability remains unmeasured: 0 failures means 0
  diagnostics were ever consumed externally. A round 3 should force
  the loop (deliberately broken first drafts, or genuinely
  underspecified tasks) rather than hope for failures.
- Several spec arms are unexercised by fixtures (above); pass rates
  cover the exercised paths only.

## Recommended follow-ups (ranked)

1. **`Json` constructors** (object/array builders) — agents emitting
   JSON are a primary workload; today they must hand-build strings.
2. **`sort_by(xs, less)` closure comparator** — composite keys are
   the common ordering need; both rounds hand-rolled sorts here.
3. **Pilot round 3** forcing the repair loop: seeded-broken drafts
   or underspecified specs, external diagnostics only, plus a
   different model family if available.
4. **Publish the magilingua crate** (prepared separately): round 1's
   agents hunted for the binary; `cargo install magilingua` removes
   that friction class entirely.
5. One-line docs clarifications: `len` counts Unicode scalar values.
