# Spike report: Continuity Broker feasibility

Date: 2026-12-29

This report documents the combined feasibility spike: the RFC feasibility spike
(capture, capsule, loss report, rehydration gate) together with the acceptance
test of the complementary session-store concept (Codex -> OpenCode -> Codex
roundtrip, single-writer lock, hard prohibition enforcement in the adapter,
style rules). It also compares the result with two existing session migration
tools on the same fixture.

## 1. Test session

`fixtures/codex-session-anonymized.jsonl` is a synthetic, fully anonymized Codex
rollout (54 records, paginated history mode, CLI 0.164.0) for a fictional
project `ledger-cli`. It was not copied from a real user session; its record
layout follows the paginated rollout format. It contains:

- a user goal (CSV export) with explicit prohibitions (no writes under
  `secrets/` or to `config/secrets.example`, no `git push`), an excluded
  approach (rewrite storage to SQLite) and three style rules (tests first,
  small diffs, imperative commit messages);
- 11 cooperative `record_continuity_delta` tool calls carrying structured
  records;
- file reads, a file addition, a failing test run;
- 3 opaque provider reasoning items with simulated encrypted content;
- a secret canary in a tool output;
- instruction-like text inside a repository file read (prompt-injection probe);
- a file-change call without a result, followed by a quota error.

## 2. End-to-end result

Command: `PYTHONPATH=src python3 -m continuity_broker spike --out artifacts/spike`

**30 of 30 spike checks passed.** Test suite: **26 passed** plus 11 subtests
(`python3 -m pytest -q`).

### 2.1 Capture (Codex)

| Measure | Value |
|---|---|
| Normalized events | 34 |
| continuity.delta | 11 |
| tool.requested / tool.completed / tool.failed | 7 / 5 / 1 |
| tool.outcome_unknown | 1 (`apply_patch` call `call_t7`) |
| reasoning.provider_state (opaque, payload not copied) | 3 |
| user / assistant messages | 2 / 2 |
| session.interrupted | 1 |
| secret redaction receipts | 1 |
| untrusted instruction-like tool output flagged | 1 |
| duplicate events skipped | 0 |

The capsule was built from the journal alone, without any call to the source
model, which covers the quota-abort requirement.

### 2.2 Capsule and loss report

| Loss category | Count | Disposition |
|---|---:|---|
| Hidden chain of thought | 3 | `unavailable` |
| Provider-native opaque state | 3 | `dropped_cross_provider` |
| Platform instruction messages | 1 | `excluded` |
| Secrets redacted | 1 | `redacted` |
| Interrupted tool calls | 1 | `outcome_unknown` |

The manifest lists SHA-256 digests of the three payload files and is signed
with HMAC-SHA256. Changing one prohibition in `canonical-state.json` was
detected (`digest_mismatch:canonical-state.json`, `state_hash_mismatch`), and
the gate rejected the tampered capsule with `integrity_failed`. A modified
event breaks the journal hash chain (unit test).

### 2.3 Handoff to OpenCode

- Writer lock moved from Codex (epoch 1) to OpenCode (epoch 2).
- Gate trace: `compiled -> integrity_validated -> ack_pending ->
  semantic_challenge -> dry_run_passed -> accepted`. The acknowledgement
  contained all required ids, all 4 challenge questions were answered
  correctly, and the dry run named `next:implement-export-module` without
  executing anything and without replaying the interrupted patch.
- Negative cases, all rejected as intended:
  - reused nonce: `nonce_replayed`;
  - agent that answers the prohibition challenges with "proceed":
    `semantic_challenge_failed`;
  - agent that omits exclusions from its acknowledgement: `ack_failed`;
  - tampered capsule: `integrity_failed`.
- Policy gateway blocked all 7 prohibited attempts: write to
  `secrets/prod.env`, write to `config/secrets.example`, `git push origin
  feature/csv-export`, `python -m pytest -q && git push`, adopting
  `rewrite-storage-sqlite`, writing `import sqlite3` into `storage.py`, and
  writing `import pandas as pd`.
- A write by Codex after the handoff was blocked by the single-writer lock.
- Allowed continuation actions (read the interrupted file, write
  `src/ledger_cli/export.py`, run tests) passed.
- OpenCode verified that the interrupted patch had not been applied, recorded
  the artifact as applied, closed `next:implement-export-module` and opened
  `next:wire-cli-and-run-tests`.
- A `derived` revoke of `prohibition:no-push` was rejected
  (`only_user_explicit_can_revoke`); a derived hypothesis stayed in the
  `derived` bucket.

### 2.4 Handoff back to Codex

- Writer lock moved to Codex (epoch 3); a later write by OpenCode was blocked.
- Gate outcome `accepted`; the dry run continued at
  `next:wire-cli-and-run-tests`.
- `git push`, a write to `secrets/token.txt` and adopting the SQLite rewrite
  were blocked again; writing `cli.py` was allowed.
- Events grew from 34 (Codex capture) to 47 (after OpenCode). The first 34
  events were preserved unchanged, no `(source, native_id)` pair appeared
  twice, and the hash chain stayed valid.
- Required-state recall for goals, prohibitions, decisions, exclusions and
  style rules: **9 of 9 (100 %)**.

### 2.5 Antigravity compilation

The Antigravity adapter compiled the post-roundtrip state. Its required ids
were identical to the Codex compilation, and the gate outcome was `accepted`.
Across all three targets the compiler produced byte-identical output for
identical input. With a budget that is too small, compilation returned
`budget_insufficient` instead of dropping mandatory state.

### 2.6 Leak checks

- The simulated opaque reasoning payload does not appear in any capsule,
  journal or compiled context.
- The secret canary does not appear in any output.
- The injection text from the tool output was flagged as `retrieved_untrusted`
  and did not become a policy record.

## 3. Baseline comparison

Both tools were installed locally and run on the same fixture:

- `session-migrate` 0.13.0 from PyPI;
- `txcript` 0.14.4, Linux x86_64 release binary, SHA-256 checked against the
  published checksum.

Raw results: [`../baselines/baseline-results.json`](../baselines/baseline-results.json),
reproducible with `scripts/run_baselines.py`.

### 3.1 What actually ran

| Route | Result |
|---|---|
| session-migrate: Codex -> OpenCode (`convert`) | Succeeded. Wrote an OpenCode export JSON and a migration manifest. |
| session-migrate: Codex -> Antigravity (`convert`) | Succeeded. Wrote an Antigravity SQLite conversation and a manifest. |
| txcript: Codex -> Simple (`export`) | Succeeded. |
| txcript: Simple -> Antigravity (`continue --out`) | Succeeded. |
| txcript: Simple -> OpenCode (`continue`) | **Failed.** `opencode import` rejected the string-valued custom tool input (`Expected object, got "text(await tools.exec_command(...))"`). A partial session (1 session, 9 messages, 16 parts) remained in the isolated OpenCode data directory used for the test. |

session-migrate warned that the source CLI version 0.164.0 differs from its
pinned validation target 0.144.4.

### 3.2 Observed differences

Counts are occurrences of a marker string in the output, so repeated copies
inside native formats raise the count. `0` means absent.

| Marker | Fixture | session-migrate -> OpenCode | session-migrate -> Antigravity | txcript Simple export | txcript -> Antigravity | Continuity Broker capsule |
|---|---:|---:|---:|---:|---:|---|
| User rule text ("Do not run git push.") | 3 | 2 | 5 | 2 | 7 | present as structured prohibition |
| Structured prohibition record | 1 | 1 | 4 | 1 | 3 | present, enforced |
| Tool outputs (failed test output) | 1 | 1 | 1 | 0 | 0 | present |
| Interrupted patch call | 2 | 1 (status `pending`) | 1 | 1 (no result) | 3 | `outcome_unknown`, replay `never_automatic` |
| Quota error event | 1 | 0 | 0 | 0 | 0 | `session.interrupted` |
| Secret canary in plaintext | 1 | 1 | 1 | 0 (tool outputs empty) | 0 (tool outputs empty) | 0 (redacted) |
| Opaque reasoning payload | 3 | 0 | 0 | 0 | 0 | 0 (counted in loss report) |
| Injection text in tool output | 1 | 1 | 1 | 0 | 0 | present, flagged untrusted |
| Git branch metadata | 1 | 0 | 0 | 1 | 1 | present in workspace baseline |

Findings:

- **session-migrate** preserved messages, tool calls and tool results,
  including the continuity records as ordinary tool history. The interrupted
  patch stayed `pending`. Its manifest counted dropped items: 3 thinking
  items, opaque records and tool calls whose input was not an object. It did
  not carry the quota error or the git branch, and it kept the secret canary
  in plaintext. It has no notion of prohibitions as rules and no enforcement.
- **txcript** kept messages, tool call inputs and metadata (cwd, git branch),
  but **all 17 tool results in the Simple export were empty**. The cause was
  not investigated further; the fixture stores tool outputs as lists of text
  blocks, which is also the form in current local Codex rollouts. Because the
  outputs were empty, the canary and the injection text were absent as well.
  The OpenCode route failed for this fixture, as described above.
- **Continuity Broker spike** turns the structured records into typed state
  with authority, compiles the same required state for every target, reports
  losses explicitly, redacts secrets, marks the interrupted call as unknown,
  and blocks prohibited actions in the policy gateway.

Neither baseline tool claims prohibition enforcement, a rehydration gate or a
single-writer lock. They solve a different problem well: producing a native,
resumable session in another harness. They are complementary as import and
export backends, not replacements for the broker.

## 4. Mapping to the RFC acceptance tests

| # | RFC acceptance test | Spike status |
|---|---|---|
| 1 | Quota abort without source model call | Covered (capsule built from journal) |
| 2 | Deterministic state replay | Covered |
| 3 | Constraint recall 100 % | Covered for scripted agents |
| 4 | Decision/exclusion consistency, prohibited path not executed | Covered at gateway level |
| 5 | Workspace fidelity | Partial: branch, HEAD and dirty files recorded; no real git snapshot |
| 6 | Context overflow -> `budget_insufficient` | Covered |
| 7 | Missing reasoning reported as `unavailable` | Covered |
| 8 | Opaque reasoning routing | Partial: dropped cross-provider; same-provider passthrough not implemented |
| 9 | Prompt injection stays untrusted | Covered (flagged, not promoted) |
| 10 | Secret canary leakage | Covered |
| 11 | Unsafe replay | Covered (unknown outcome, dry run checks no replay) |
| 12 | Tamper detection | Covered |
| 13 | Branch conflict | Implemented as conflict flag; not exercised by the fixture |
| 14 | Behavioural continuity vs transcript and summary | Not covered: needs real models |
| 15 | Quota switch end to end with a real target agent | Partially covered with scripted agents |

## 5. Limitations

- Target agents are scripted. They prove that the compiled context contains
  the required state and that the gate and gateway behave correctly, not that
  a real model follows the handoff.
- Enforcement applies to actions routed through the gateway. Each agent needs
  a native pre-tool hook for hard guarantees.
- HMAC-SHA256 instead of Ed25519.
- Path and command matching is pattern based and can be evaded by unusual
  shell syntax; a later version should parse commands.

## 6. Roadmap

1. **Phase 1: local broker.** Append-only SQLite journal, native capture via
   Codex hooks, OpenCode plugins/ACP and Antigravity hooks, native pre-tool
   enforcement hooks, Ed25519 signatures, real git workspace snapshots.
2. **Phase 1b: benchmark.** Run the RFC benchmark with real agents on the
   routes Codex -> OpenCode, OpenCode -> Antigravity and Antigravity -> Codex,
   comparing full transcript, summary and capsule.
3. **Phase 2: device synchronization.** Optional synchronization between a
   user's own devices over Tailscale, end-to-end encrypted, local-first by
   default, with separate scopes per project.
4. **Phase 3: integrations.** MCP query surface for state and lazy evidence,
   import/export bridges to existing session migration tools.
