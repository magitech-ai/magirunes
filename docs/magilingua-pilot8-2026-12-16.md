# Magilingua pilot soak — round 8 (weaker model, same large task) (2026-12-16)

Round 7's large program passed first submission on
`opencode-go/deepseek-v4-pro`. Round 8 reruns the **identical prompt,
fixture, oracle, and harness** on `opencode-go/deepseek-v4.1-flash` —
the single-factor weaker-model comparison left open by round 7.

## Result

**First submission passed, 0 repair rounds.** Output exactly
`{"barbara":85,"grace":85}\n`; `out.txt` byte-identical. The solution
is 106 lines (15 library + 91 main), structurally close to round 7's
102 lines: namespaced `lib.Entry`/`lib.normalize`, all three contract
clauses, nested `Option<Json>` unwrapping, typed composite
comparator, JSON constructors, and write/read-back. Unlike round 7,
it returned clean `FILE:` blocks with no prose, and was graded
directly through `--from-response` (the harness fix from PR #190).

Trace: 10 read-only tool calls (8 file reads, 2 file searches) —
builtins reference, contracts example, modules example, and the rest
of `examples/`; zero program executions, zero file edits.

## Comparison with round 7

| | Round 7 (Pro) | Round 8 (Flash) |
| --- | --- | --- |
| First submission | pass | pass |
| Repair rounds | 0 | 0 |
| Lines | 102 | 106 |
| Read-only tool calls | 16 | 10 |
| Response prose prefix | yes (fixed in harness) | no |
| Program executions | 0 | 0 |

Both final versions pass via `--set round7`; corpora are
`tests/pilot/solutions7/` and `tests/pilot/solutions8/`.

## Interpretation

The weaker OpenCode Go flash model did **not** reproduce round 5's
free-provider failure: with the same enriched cheat-sheet and access
to the same docs/examples, it solved the ~100-line end-to-end task
first try, using fewer grounding calls than the stronger model. This
weakens any claim that task size alone creates a first-submission
cliff, and reinforces the round-5 report's caveat that its failure
was a joint property of that specific free provider/model and its
weaker prompt context — not a general property of "smaller" models.

Caveats: one task, one model per round; both models come from the
same OpenCode Go provider family; "weaker" is a label from model
naming, not a benchmark result here. No family-level conclusion is
drawn.

## follow-ups

1. **Scale-up** (remaining round-7 #1): fixture with 100+ JSON
   objects plus a second module to probe ~200 lines on either model.
2. **True frontier comparison when budgets allow**: GPT/Gemini
   retries of this same task after quota recovery, to see whether
   the round-5 gap was provider-specific.
3. **Close the pilot program**: this round gives no new failure
   class. The consolidated index
   `docs/magilingua-pilot-summary.md` has been updated in this PR
   with both round 7 and round 8 rows and report links — no further
   index work remains.
