# ADR 0007: Four-Tier FPF Request Classification And Deterministic Admission Guard

Status: Accepted locally for personal Antigravity installation (2026-12-04); Codex-side synchronization pending separate execution; not a public-skill release record.
Date: 2026-12-04.
Extends: [ADR 0001](0001-fpf-work-guide-architecture.md), [ADR 0003](0003-fpf-response-protocols-v2.md).

## Context

In daily operation with `fpf-work-guide` (`2.1-local`) across Codex and the migrated Antigravity plugin (`~/.gemini/config/plugins/codex-settings/`), request classification and task admission showed four structural defects:

1. **Rule-to-protocol boundary conflict.** Standing personal rules routed "single routine work (ready commit, status, small edit)" to a short path without full FPF admission, whereas `protocols/00-definitions.md` classified only pure acknowledgements/control turns (`ok`, `thanks`, `stop`) as non-substantive and listed `edit files` and `inspect local state` as substantive tasks.
2. **Progressive-disclosure gap (`SYSE.52`, `A.15.11`, `C.41.OF`).** Detailed definitions and routing rules lived inside the on-demand `fpf-work-guide` skill. At the moment an agent decided whether a turn was substantive, those criteria were not yet loaded in working context.
3. **Conflated control decisions (`CAD.1`, `SYSE.50`, `SYSE.51`, `A.21`).** One informal step combined three separable decisions: entry admission (`unknown` handling), baseline profile selection (`simple-medium` vs `complex`), and in-flight escalation when hidden complexity or conflict appeared after initial reads.
4. **Instruction-only enforcement (`SYSE.28`, `SYSE.47`).** Enforcement relied exclusively on model adherence to text instructions, leaving substantive and borderline requests vulnerable to skipped FPF admission under high context load.

On 2026-12-04, the owner set three decision priorities for revising this arrangement:

- **Primary error to reduce:** False Negatives (missed FPF admission or under-profiling on substantive/borderline work) matter more than occasional extra checks on borderline turns.
- **Borderline (`unknown`) policy:** Prefer **silent upward escalation without asking** (`T1? -> T2`, `T2? -> T3`), tuning strictness later based on observed friction.
- **Runtime scope:** Add deterministic lifecycle hooks in Antigravity (`hooks.json`), and prepare a synchronization instruction for Codex rather than directly modifying `~/.codex` from Antigravity.

## Architecture Characteristic Criteria (`C.32.ACS`)

- **Optimization indicators:**
  1. Missed FPF admission or under-profiling on substantive/borderline requests (minimize FN).
  2. Unnecessary admission overhead and latency on clearly trivial turns (`T0` and strict `T1`).
  3. Timely in-flight escalation when contradiction, expanded impact, or failed verification emerges.
- **Monitored guardrails (non-compensable):**
  1. **`Unknown != pass` (`A.21`):** uncertain classification never silently downgrades to a weaker route.
  2. **No performative completion or infinite loops (`C.41.OF`, `SYSE.28`):** routine control turns stay unblocked, forced continuation is bounded, and errors/cancellations are never trapped.
  3. **Bundle integrity and cross-client clarity (`SYSE.6`):** `registry.json` SHA-256 verification and `codex-validate-skill --profile fpf` remain valid; Antigravity-specific hooks do not corrupt portable protocol rules.

## Decision

Adopt a combined **semantic + adaptive + deterministic-guard** architecture (Candidates `1 + 2 + 3 + 4` below) with clear separation between portable rules and Antigravity runtime enforcement.

### 1. Four-Tier Request Classification Scale (`T0–T3`)

Classify the normalized task, not raw message length:

| Tier | Baseline | Observable admission criteria |
| --- | --- | --- |
| `T0` | None | Pure control or social turns (`ok`, `thanks`, `stop`, `pause`, `cancel`, `continue`) with no embedded question, task, or edit. |
| `T1` | Short path (no FPF admission) | **All four hold simultaneously:** (1) single local reversible action (`git status`, `git diff`, `git log`, committing already-verified staged changes, viewing a file/directory); (2) no reasoning about options, design, root causes, risk, or reliance on FPF/AOM/external sources; (3) no edits to code logic, rules, skills, protocols, hooks, configs, persistent data, or external systems; (4) obvious single-step verification. |
| `T2` | `simple-medium` (FPF admission required) | Bounded explanation/question with verifiable answer, or reversible local code/text edit with focused verification and no material source conflict or high impact. |
| `T3` | `complex` (FPF admission required) | Architecture, protocol/skill/hook/automation design, conflicting sources or material ambiguity, competing criteria/viewpoints, multi-component changes, external/irreversible actions (`git push`, PR, release/deploy, deletion, migration), high-impact domains (security, legal, finance, medical, production), or explicit FPF/complex request. |

### 2. Silent Upward Escalation And In-Flight Dynamic Escalation

- **`A.21` unknown boundary rule:** If any `T1` condition is uncertain (`unknown`), silently escalate to `T2` without asking the user. If `T2` vs `T3` is uncertain (`unknown`), silently escalate to `T3` without asking. Clarify with the user only when genuine target/domain ambiguity cannot be settled by choosing the stricter profile.
- **`CAD.1` / `SYSE.51` in-flight escalation (`T1 -> T2`, `T2 -> T3`):** Silently escalate while retaining valid prior findings (without restarting from scratch) whenever any observable trigger appears during work:
  1. Contradiction between files, rules, sources, or expected vs observed state.
  2. Scope expands beyond one local file or affects shared contracts, permissions, rules, protocols, hooks, or persistent state.
  3. A relied-on source turns out incomplete, stale, or misses a decisive condition.
  4. A primary check, test, or command fails without an obvious cause.
  5. Competing options with distinct trade-offs emerge.

### 3. Surface The Pocket Matrix Before Skill Loading (`SYSE.52`, `A.15.11`)

- Place the compact `T0–T3` table, silent-upward-escalation rule, and in-flight escalation triggers directly in the always-loaded rules file (`rules/codex.md` in Antigravity; `AGENTS.md` / equivalent in Codex), staying within Antigravity's 24,000-byte per-file rule cap.
- Synchronize `protocols/00-definitions.md`, `protocols/01-classification.md`, `protocols/02-routing-table.md`, and `SKILL.md` inside `fpf-work-guide`.
- Retain `"protocol_revision": "2.1-local"` in `references/agent-protocols/registry.json` (required by `scripts/select_fpf_source.py`) and update the exact SHA-256 digests of the modified protocol files. In Antigravity, verify the plugin's own bundle offline inside the sandbox via `python3 -B ~/.gemini/config/plugins/codex-settings/skills/fpf-work-guide/scripts/select_fpf_source.py --protocols`.

### 4. Deterministic Three-Point Lifecycle Guard In Antigravity (`SYSE.28`, `SYSE.47`, `C.41.OF`)

Install a plugin-root `hooks.json` and standard-library Python script `hooks/fpf_guard.py` (`/usr/bin/python3 -B ./hooks/fpf_guard.py`, 5 s timeout) in `~/.gemini/config/plugins/codex-settings/`:

- **`PreInvocation` (once-per-turn cue):** Skips exact `T0` and explicit user overrides; injects at most one compact `[FPF-GUARD]` `systemMessage` per user turn (`[T3-HINT]` on high-risk/explicit FPF cues, `[CONT]` when session admission already succeeded, or `[CLASSIFY]` on fresh un-admitted sessions).
- **`PreToolUse` (selective gate on `write_file`, `edit_file`, `run_command`, and internal aliases):**
  - Always allows FPF admission/validation commands, pure local read-only commands, writes inside `artifactDirectoryPath`, explicit user overrides, and standalone local `git commit` (without `--amend` or chaining) on narrow `T1` commit prompts.
  - Blocks (`decision: "deny"`) workspace/config file mutations and state-changing or high-risk commands (`git push`, `gh`, `deploy`, `kubectl`, `terraform`, `launchctl`, `rm -rf`) until verified FPF admission is recorded in `transcript.jsonl` (`FPF_PROTOCOLS_STATUS=bundled` with exit code 0, plus successful `fpf_library:get_corpus_status` or `FPF_SOURCE=github` + `FPF_SOURCE_STATUS=ready`). A failed command never counts as admission.
  - Distinguishes explicit skill invocation (`/fpf-work-guide` / `$fpf-work-guide`, requiring current-turn admission) from ordinary discussion mentioning "FPF" in a continuation turn (reusing valid session admission).
- **`Stop` (`do-confirm` backstop):** Catches substantive or borderline/`unknown` text-only answers that skipped tools and admission, returning `decision: "continue"` with exact admission steps. Strictly capped to **at most one** forced continuation per turn via `continuationActive`, and always permits stop on non-`NO_TOOL_CALL` terminations (`USER_CANCELED`, `ERROR`, budget/invocation caps), `T0`, strict `T1` without mutations/non-routine tools, and explicit user override.
- **Explicit operator escape and tuning switches:**
  - Per-turn override in user prompt: `без FPF` / `[no-fpf]` / `no fpf` / `skip fpf`.
  - Relax file-edit blocking while retaining high-risk command and `Stop` checks: `FPF_GUARD_STRICT_EDITS=0`.
  - Emergency disable: `FPF_GUARD_DISABLED=1` or `"enabled": false` in `hooks.json`.

### 5. Fixed Constraints vs Open Refinements (`C.32.PAD` Work Split)

- **Fixed by this decision:** the four-tier `T0–T3` semantics, `unknown -> silent upward escalation`, separation of admission evidence from failed attempts, max-1 `Stop` continuation bound, explicit user override path, and `registry.json` SHA-256 verification.
- **Left open for refinement:** exact lexical cues for `[T3-HINT]` and narrow `T1` prompts, whether `FPF_GUARD_STRICT_EDITS` stays `1` or moves to `0` after lived use, Codex-native hook realization (conditional on installed Codex hook support), and whether to promote these local `2.1-local` changes into the public repository's canonical `protocols/` and `skills/fpf-work-guide/` in a subsequent PR.

## Candidate Options Considered And Accepted Losses

| Option | Summary | Disposition |
| --- | --- | --- |
| 1. Semantic repair + pocket matrix | Align `codex.md` and `00-definitions.md`; put matrix in always-on rules. | **Adopted as base layer.** Alone leaves instruction-only compliance risk. |
| 2. Four-tier triage (`T0–T3` + `A.21`) | Explicit 4-tier scale with strict 4-condition `T1` and `unknown -> upward`. | **Adopted as semantic core.** |
| 3. Two-loop adaptive escalation (`CAD.1`/`SYSE.51`) | Cheap entry gate + observable in-flight escalation preserving valid work. | **Adopted for dynamic depth.** |
| 4. Antigravity deterministic hooks (`SYSE.28`) | `PreInvocation` + `PreToolUse` + `Stop` in plugin `hooks.json`. | **Adopted for Antigravity** (Codex sync deferred to separate instruction). |
| 5. Uniform strict admission (all turns) | Force FPF admission on every non-`T0` turn, removing `T1`. | **Rejected as default** (`A.11.OP` / `C.41.OF`): adds ceremonial burden on trivial status/commit turns and incentivizes bypass; viable only as a temporary high-risk session mode. |

**Accepted losses:**
- ~50 ms synchronous shell latency per hook event in Antigravity.
- Higher upfront friction on un-admitted workspace file edits in fresh chats (deliberately accepted to eliminate missed FPF runs).
- Temporary platform asymmetry: deterministic hooks run in Antigravity immediately, while `~/.codex` requires separate synchronization and depends on Codex's native hook capabilities.
- Temporary protocol bundle digest divergence between `~/.gemini/config/plugins/codex-settings/skills/fpf-work-guide` (`56309d73...`) and `~/.codex/skills/fpf-work-guide` (`70f2acc3...`) until Codex applies the matching protocol edits.

## Implementation Status, Verification, And Limits

### Verified on 2026-12-04 (Antigravity local installation)

- **Modified plugin files:** `~/.gemini/config/plugins/codex-settings/rules/codex.md` (21,070 bytes, below the 24,000-byte per-file rule cap), `skills/fpf-work-guide/SKILL.md`, `protocols/00-definitions.md`, `protocols/01-classification.md`, `protocols/02-routing-table.md`, `registry.json`, `hooks.json`, `hooks/fpf_guard.py`, `hooks/test_fpf_guard.py`.
- **Bundle integrity:** `select_fpf_source.py --protocols` exited 0 offline inside the sandbox (`FPF_PROTOCOLS_STATUS=bundled`, `FPF_PROTOCOLS_REVISION=2.1-local`, `FPF_PROTOCOLS_BUNDLE_SHA256=56309d73a79409f68a912f002d39bae34a8b1fa3e157b4501328a0581c47ea62`).
- **Skill format validation:** `codex-validate-skill --profile fpf` against the plugin's `fpf-work-guide` directory exited 0 (`VALIDATION_REFERENCE_COMMIT=69ef37e9424c0a7ea9dd2293b559e43ec8176379`, `format and authoring checks valid`).
- **Hook qualification (`SYSE.46`):** `hooks.json` validated as JSON; 13/13 unit tests in `hooks/test_fpf_guard.py` passed (`T0`, `T1` readonly/`git commit` vs `git push`, once-per-turn `PreInvocation`, failed `--protocols` rejection, `PreToolUse` edit gate before/after admission, `Stop` text-only catch and `continuationActive` loop guard, `unknown` escalation, explicit `/fpf-work-guide` re-admission vs topic mention in continuation, `без FPF` override, GitHub fallback, `FPF_GUARD_DISABLED=1`).
- **Live runtime observation:** Smoke tests against an actual Antigravity `transcript.jsonl` completed in 49.5–55.2 ms and exposed a topic-vs-invocation bug (word `"FPF"` triggering re-admission on continuation turns), which was fixed and covered by regression tests. On the subsequent user turn in the same session, Antigravity's live `PreInvocation` hook executed automatically and injected `[FPF-GUARD][TURN:182][CONT]`.

### Not yet verified (open items)

- Live `PreToolUse` denial-and-recovery and live `Stop` forced continuation in a **fresh** Antigravity chat without prior session admission.
- Empirical FN/FP rate across representative daily chats (`SYSE.46` longitudinal use).
- Synchronization of `~/.codex/AGENTS.md` and `~/.codex/skills/fpf-work-guide/` (plus Codex-native hook feasibility check), delegated to Codex via handoff instruction.
- Promotion of the `T0–T3` protocol updates into this repository's canonical `protocols/` and `skills/fpf-work-guide/` release copies (intentionally out of scope for this ADR-only commit).

## Reopen Conditions

Reopen this decision when any of the following occurs:

1. Observed routine friction from `PreToolUse` file-edit blocking outweighs FN protection (adjust `FPF_GUARD_STRICT_EDITS=0` or refine `T1` scope).
2. Substantive requests still bypass FPF admission in real Antigravity or Codex chats despite the guard.
3. Antigravity changes its `hooks.json` contract, tool step names, or `transcript.jsonl` format.
4. Codex adds, changes, or lacks native lifecycle hooks in a way that requires revisiting cross-client parity.
5. Protocol bundle revision advances beyond `2.1-local` (requiring coordinated updates to `select_fpf_source.py` and canonical `protocols/`).
6. The always-loaded rules file approaches Antigravity's 24,000-byte per-file limit.

## FPF Basis

- **FPF Library edition:** `ailev/FPF` branch `main` at commit `86d0ecef4dd67d3a92fc560b358f856908f72501` (MCP FPF Tools snapshot `20261203T203943Z-ef27b8ef21d999ab`, `source_integrity: verified_sha256`, `state: current` at `2026-12-04T15:40:20Z`).
- **Applied patterns:** `SYSE.6` (engineering architecture decision), `SYSE.28` (control placement along a platform path), `SYSE.46` (representative-case testing), `SYSE.47` (agent execution procedure and externalized control limits), `SYSE.50` (assistance/clarification policy), `SYSE.51` (adaptive effort control and completion reserve), `SYSE.52` (next-step input preparation), `CAD.1` (control decomposition by information availability and horizon), `C.32.PAD` / `C.32.ACS` / `C.32.ADR` (project architecture decision, characteristic criteria, and ADR projection), `A.21` (gate decisions where `unknown` never coerces to `pass`), `A.11.OP` (operational parsimony), `A.15.11` (making methods noticeable at the work occasion), `C.11.DUA` (worth of evidence demands), `C.41.OF` (fitting checklists to their occasion of use), and `Library.Reference:9.3.4` (interventions on AI execution arrangements).
