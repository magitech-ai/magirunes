# Parity

The authoritative parity map lives in the harness repo:
[`magimoire/PARITY.md`](../magimoire/PARITY.md). It is the
evidence-backed map against the pinned reference, DeepSeek Harness
`4b399c39a6d1479cd84ca591b4d7c88e24d38a96` (v0.2.3-alpha.2), and it supersedes
the earlier `fcc0ad46` (0.2.2-rc.1) record.

## What belongs here

Ownership is mechanical ([ADR 0022](../magimoire/docs/adr/0022-supersede-zero-builtin-domain-tools-base-bundle-in-harness.md)):

- **`magimoire`** owns every tool and service mounted by the reference's
  `packages/bundle/base/cordis.patch.yml`.
- **`magirunes`** owns optional, on-demand, and third-party capabilities:
  single-vendor providers, extra tools, marketplace guards, bridges.

So this repository holds:

- Providers: `kilo-cli` (text-only Kilo Code CLI subprocess provider; the
  `kilo-auto/free` default requires no credentials). Standard HTTP API providers
  (OpenRouter, Pollinations, and similar) now live in
  `magimoire.llm.conduit`.
- Extra tools: `codeact-tool`, `code-analysis-tools`, `fs-extra-tools`,
  `web-search-tool`, `verify-repo-tool`, `dev-tools`.
- Marketplace guards: `compaction-guard`, `redaction-guard`, `truncation-guard`,
  `workspace-trust-gate`.
- Bridges: LSP, MCP, Agent Skills (registry/filesystem/loader),
  OKF (registry/filesystem/loader), steering, workspace snapshot. (OTLP telemetry
  lives in `magirunes.otel` / `magirunes.session_telemetry_otel`.)
- Sandboxes and sessions: `sandbox-ladder`, `session-search`.

## Relocated

Base-bundle capabilities moved to `magimoire` under ADR 0022, with their
tests and `base.yaml` rows: `bash`, `read_file`, `write_file`, `edit_file`,
`glob`, `grep` (`tool-bash`, `tool-fs`, `tool-fs-search`), and the subagent
domain plus its six tools (`subagent`, `subagent_fork`, `send_message`,
`list_agents`, `interrupt_agent`, `wait_agent`). They are DONE in the
authoritative map. This repository no longer ships or catalogues them.

## Historical pins

The frozen 1.0 audit numbers below are kept as history and are deliberately not
rewritten:

- Version `0.3.0`, audited at the C6-fix merge on `main`.
- Suite at that audit: 402 tests, 100% statement + branch coverage.
- Reference frozen at `fcc0ad46…` (0.2.2-rc.1) for that audit.

Current local verification is the repository's own gate; CI is the authority.
