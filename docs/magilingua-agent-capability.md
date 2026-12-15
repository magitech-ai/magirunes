# Magilingua agent capability

Magirunes owns the optional Magilingua capability mounted into Magimoire's
Animas context. Magilingua remains the language implementation and command-line
checker; this package owns the agent-facing host adapter.

## Current contract: `magilingua_check`

The `magilingua-check-tool` component registers one tool named
`magilingua_check`.

- **Input:** exactly `{ "source": string }`, with UTF-8 source limited to
  32 KiB. Extra fields are rejected.
- **Operation:** writes source to a private temporary directory and invokes
  `<executable> check <file> --json` through Magimoire's managed subprocess and
  enforcing read-only sandbox services. It never runs the program.
- **Defaults:** executable `magilingua`; five-second child-process deadline;
  256 KiB stdout cap and 16 KiB stderr cap. These limits are fixed by this
  interface in v0.1.
- **Success:** the Magilingua JSON object is returned with `ok` and its
  diagnostic objects unchanged.
- **Host failure:** JSON with `ok: false` and an `error` object containing a
  stable host error `code` and an actionable `message`.
- **Host error codes:** `invalid_request`, `invalid_source`,
  `source_too_large`, `executable_not_found`,
  `executable_resolution_failed`, `temporary_source_failed`,
  `sandbox_unavailable`, `sandbox_not_enforcing`, `process_start_failed`,
  `check_timed_out`, `process_failed`, `invalid_process_output`,
  `runner_output_too_large`, `process_signaled`,
  `invalid_runner_response`.
- **Cleanup:** the temporary source directory is removed on success, failure,
  timeout, and cancellation.
- **Availability:** the component requires Magimoire's `tools`, `subprocess`,
  and `sandbox` services. Missing executables and unavailable enforcing
  sandboxes fail closed.
- **Configuration:** component owners may set `executable` to a Magilingua
  binary name on `PATH` or its absolute path. Source limits and sandbox policy
  are not tool-call options.

This first capability only checks source. It does not grant program effects or
execute agent code. The checker receives a scrubbed child environment through
the managed subprocess service.

## Run contract: `magilingua_run`

The same component registers a second tool, `magilingua_run`, for bounded
execution (milestones 3–5 below):

- **Input:** exactly `{ "source": string }`, 32 KiB UTF-8 cap, as for check.
- **Fixed policy (never tool-call options):** the reference (`tree`) engine;
  effects `io,fs` only — `time` and `rand` are denied, so runs are
  deterministic; Magilingua's own budgets pinned explicitly
  (`--max-steps 5000000`, `--max-depth 256`, `--max-memory 268435456` charged
  bytes). The process runs under Magimoire's enforcing sandbox in
  `workspace-write` mode over a private temporary directory; inside it,
  Magilingua's filesystem sandbox confines `fs` effects to a disposable
  `work/` subdirectory of that same temporary directory. Hosts that cannot
  enforce the sandbox fail closed, exactly as for check.
- **Deadline/caps:** five-second wall-clock deadline (terminated on expiry),
  256 KiB stdout / 16 KiB stderr collection caps.
- **Success:** the Magilingua run JSON object is returned unchanged
  (`ok`, program `output`, `trap` or null, `diagnostics`).
- **Host failure:** same stable error codes as check, with
  `check_timed_out` replaced by `run_timed_out`.
- **Cleanup:** the temporary directory (source, work files, outputs) is
  removed on success, failure, timeout, and cancellation; nothing is
  retained.

## End-to-end milestone steps

1. **Check tool (this change):** register and package the tool; prove request
   validation, JSON result handling, timeout termination, output bounds,
   cleanup, and fail-closed sandbox behavior. Smoke it through the installed
   Magilingua binary.
2. **Agent-use probe:** mount the catalog component in Magimoire and have a
   real agent validate a valid example and repair a diagnostic from an invalid
   example; grade selection and interpretation of `E` codes.
3. **Runtime safety prerequisites:** complete Magilingua allocation accounting
   and independent public-AST consumer guards/fuzzing before exposing execution.
   *(Done in Magilingua: cumulative allocation budget and AST depth guards
   shipped before this contract.)*
4. **Run contract:** specify a separate `magilingua_run` capability with
   default-denied effects, step/depth limits, wall-clock and output caps, and a
   hard memory ceiling. Require the execution sandbox to enforce each limit;
   fail closed when a host cannot. *(Specified above: effects fixed to
   confined `io,fs` with `time`/`rand` denied; budgets pinned on the command
   line; confinement enforced twice — sandbox workspace-write over the
   temporary directory and Magilingua's `--fs-root` inside it.)*
5. **Run implementation:** add the runtime tool only after the preceding
   contract and counterfactual probes are executable in CI. *(This change:
   `magilingua_run` plus unit probes for the fixed argv/policy, timeout,
   bounds, and fail-closed paths, and a Magimoire end-to-end consumer probe.)*
6. **Lifecycle and audit:** verify component unload terminates active work,
   records bounded execution facts, and does not retain source text.
7. **Pilot:** run the checks against real agent-authored Magilingua tasks,
   collect at least 100 calls, exercise failure and rollback, then publish the
   evidence for human review.
