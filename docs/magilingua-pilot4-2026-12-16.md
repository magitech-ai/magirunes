# Magilingua pilot soak — round 4 (2026-12-16)

Follow-up to rounds 1–3 (`docs/magilingua-pilot{,2,3}-2026-12-16.md`).
Round 4 moved to the previously unexercised surface — modules,
contracts, recursive enums with BFS — and graded against the installed
magilingua 0.3.0 binary.

## Method (differences from round 3)

- **Capability-edge tasks:** multi-file program (`import "..." as
  alias` with the entry file importing a library file), authored
  `requires`/`ensures` contracts with a runtime guard duty, a
  recursive-enum balanced BST with level-order (BFS) output, and a
  read→transform→write→read-back file pipeline with byte-exact
  `out.txt` verification.
- **Multi-file solutions:** the harness now also accepts a solution
  directory (`solutions4/<task>/main.magilingua` + siblings) copied
  into the grading work dir; the `outfile` check from round 1's
  file-roundtrip is generalized to any task declaring one.
- Spec-only prompts, no local execution, external feedback ≤2 rounds
  (never needed), as before. Traces by self-report.

## Results

| Task | Outcome | Feedback rounds | Tool calls | Executions |
| --- | --- | --- | --- | --- |
| module-stats | pass submission 1 | 0 | 7 | 0 |
| contracts-clamp | pass submission 1 | 0 | 5 | 0 |
| balanced-tree | pass submission 1 | 0 | 14 | 0 |
| file-transform | pass submission 1 | 0 | 11 | 0 |

**4/4 first-submission passes; 0 feedback rounds; 37 tool calls; 0
program executions** (balanced-tree's 4 shell calls were read-only
greps). Cumulative corpus on 0.3.0: rounds 1–4 = 12 + 6 + 4 + 4 =
**26/26 tasks**, every one first-submission, zero feedback rounds in
the entire program. The diagnostic repair loop remains untriggered —
at this point the honest reading is that first-submission correctness
under spec-only + no-execution conditions is the measured quantity,
and it is high across every surface exercised so far (modules and
contracts included). Forcing failures would require either much
larger programs or a different model family (below).

## Friction findings (round 4)

1. **No module example ships in `examples/`.** The module-stats agent
   found `import "..." as` syntax only by grepping
   `tests/cli.rs` (`import_as_namespaces_colliding_names`). The next
   discoverability gap in line: ship an import example file.
2. **Block-arm examples are scarce in `.magilingua` files.** The
   balanced-tree agent decomposed its BFS into pure accessor helpers
   (`is_empty`/`value_of`/`left_child`/`right_child`) specifically
   because no multiline block-arm example exists in `examples/` —
   mutation moved into `if` blocks to avoid the form it couldn't
   verify. Output correct either way; the workaround is telltale.
3. **Underscore-binding suppression required source reading.**
   `_`-prefixed unused bindings (W0001 suppression) were verified by
   grepping `src/check.rs`; multi-wildcard patterns (`Node(_, _)`)
   weren't found at all (agent used named `_v`/`_l`/`_r` bindings).
   Both belong in the syntax notes next to the new wildcard bullet.
4. **The PR #77 docs fixes worked as intended:** the file-transform
   agent adopted the new `sort_by` composite-key example from
   `docs/builtins.md` essentially verbatim, and `Err(_)` wildcards
   were used without any test-diving this round.
5. **Defensive tokenization persists** (contracts-clamp splits on
   tabs too; balanced-tree space-only by spec). Harmless, and
   shrinking vs round 1.
6. **What worked blind:** namespaced calls/types/patterns across
   files, contract clause syntax + guarded `requires` call sites
   (no contract trap on the `lo > hi` line), recursive enum
   build/height/BFS composition, and byte-exact write/read-back
   pipelines.

## Biases

- Same model family throughout all four rounds (tasks, solutions,
  language, docs). This is now the dominant untested variable.
- Prompts pin every ambiguous rule (tie-breaks, height definition,
  mid convention, skip/error outputs) — underspecified real-world
  tickets will be harder.
- Agents may read the repo (docs, examples, tests, even source);
  "blind" means no execution, not no discovery.

## Recommended follow-ups (ranked)

1. **Ship a modules example** (`examples/` import + import-as) and
   add underscore-binding/multi-wildcard notes to `docs/builtins.md`
   — closes the round-4 discoverability residue in one small PR.
2. **Pilot round 5 with a different model family** on a subset of
   these tasks — the single highest-information next measurement;
   same-family saturation is the ceiling on current evidence.
3. **One larger program** (multi-file, contracts, Json IO, ~150+
   lines) to find where first-submission failure actually begins;
   that failure, when it comes, finally exercises the repair loop
   this protocol was built to measure.
