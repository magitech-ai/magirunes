# Grounding A/B on one model (2026-12-16)

Follow-up #1 from `docs/magilingua-pilot6-2026-12-16.md`: round 6
found three different OpenCode Go families passing first submission
while round 5's free Nemotron failed all four — but models *and*
cheat-sheets differed. This experiment holds the model, task, and
cheat-sheet constant and varies only whether doc reading is mandated.

## Design

- **Model**: `opencode-go/deepseek-v4.1-flash` (same in both arms).
- **Task**: `balanced-tree` from `--set round4` (recursive enum,
  balanced construction, BFS level-order, height; exact two-line
  output). Same oracle and grader as all pilot rounds.
- **Condition A (control)**: full cheat-sheet including the
  "forms that do not exist" list, no instruction to read files.
- **Condition B (mandated)**: identical prompt plus "before writing
  any code, open and read `docs/builtins.md` and
  `examples/exprtree.magilingua`".
- Blind protocol: no local program execution; external grading;
  no repair rounds needed. Final versions in
  `tests/pilot/grounding-ab/{A,B}/balanced-tree.magilingua`.
  Trace evidence from delegate-thread activity records.

## Results

| Condition | First submission | Tool activity | Program executions |
| --- | --- | --- | --- |
| A — cheat-sheet only | pass | 5 shell reads (README, builtins.md, two examples, a parser grep) | 0 |
| B — mandated docs | pass | 2 file reads (exactly the two mandated files) | 0 |

Both outputs exactly matched the oracle
(`8 4 12 2 6 10 14 1 3 5 7 9 11 13 15\n4\n`). A's source also
added a defensive "all tokens parse" guard not present in B's;
B structured level-order as a `Str` helper.

## Interpretation (the negative result matters)

The manipulation **did not produce a contrast**: the control arm
self-initiated more grounding than the treated arm (5 shell reads
vs 2 file reads) and both passed. So:

- Mandating two doc reads gave no observable benefit on this
  model/task — but that is unsurprising given the control also read
  the same core material.
- "Agents that ground pass, agents that don't fail" is **not**
  supported: the round-5 Nemotron's zero reads co-occurred with
  failure, but this model's A arm also had no *mandate* and read
  anyway. Grounding behavior is an agent property, not just a
  prompt property.
- With n=1 per arm, one model, one task, this experiment cannot
  attribute the round-5/round-6 gap to docs vs capability. The
  cheapest remaining explanation is that the round-5 cheat-sheet
  lacked the non-existent-forms guidance (added in magilingua PR
  #79 after round 5) and/or the free provider's model was weaker.
  Both remain confounded; no further A/B claim is made here.

## follow-ups (unchanged ranking from round 6)

1. A genuine A/B must **withhold** the docs from the control arm
   (e.g. task prompt with an isolated cheat-sheet and a workdir
   without the magilingua checkout), or recruit a model that does
   not self-ground. Otherwise the manipulation has no bite.
2. Repeat with ≥3 tasks per arm before drawing family-level
   conclusions.
3. Keep the output-line-order checklist follow-up (#2 in round 6)
   — the only open cross-family failure class remains ordering.
