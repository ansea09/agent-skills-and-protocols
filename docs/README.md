# Documentation Index

This index organizes all documents under `docs/` by reader role and task.

## 1. For Users: Installation & Policies

- [Installing Skills (`install.md`)](install.md) — manual installation, target directories (`$HOME/.agents/skills`, `${CODEX_HOME}/skills`), WSL, PowerShell/CMD, and Claude Code notes.
- [Prompt-First Plugin Installation for Non-Technical Users (`install-plugins-for-nontechnical-users.md`)](install-plugins-for-nontechnical-users.md) (RU) — copy-paste Codex prompt for guided plugin installation.
- [Git Branch and Worktree Policy v2.1 (`policies/git-branch-and-worktree-policy.md`)](policies/git-branch-and-worktree-policy.md) (RU) — trunk-based small batches, `git worktree` isolation boundaries, three-tier post-merge cleanup, output Git summary, and backlog audit matrix.
- [Four-Layer Governance Package (`../governance/README.md`)](../governance/README.md) — portable Layer 2 always-on rule templates, Layer 3 `clean-worktree-guard`, and Layer 4 deterministic Git hooks + unit tests.
- [Worked Protocol Examples (`examples.md`)](examples.md) — worked examples for `simple-medium` and `complex` protocol runs.

## 2. Architecture & Design Decisions

- [Skill Artifact Model (`skill-artifact-model.md`)](skill-artifact-model.md) — typed artifact layers (`staged source -> plugin -> installed copy -> runtime -> cache/state`) and publication rules.
- [Four-Layer Agent Governance Information Architecture v1.1 (`agent-governance-information-architecture.md`)](agent-governance-information-architecture.md) (RU) — separating canonical policies, always-on rules, on-demand skills, and deterministic hooks across Codex, Antigravity, and Claude Code.
- [Four-Layer Git Governance Audit (`reviews/2026-12-05-four-layer-git-governance-audit.md`)](reviews/2026-12-05-four-layer-git-governance-audit.md) (RU) — architecture & information architecture audit using FPF NQD and AOM (missing roles/viewpoints/views, strengths/weaknesses, remediation options, and local harness improvements).
- [FPF Work Guide Behavior Model (`fpf-work-guide-behavior-model.md`)](fpf-work-guide-behavior-model.md) — public behavior model for task admission and refresh-gate events.

### Architecture Decision Records (`adr/`)

- [ADR 0001: FPF Work Guide Architecture](adr/0001-fpf-work-guide-architecture.md)
- [ADR 0002: Doc-to-MD Architecture](adr/0002-doc-to-md-architecture.md)
- [ADR 0003: FPF Response Protocols v2](adr/0003-fpf-response-protocols-v2.md)
- [ADR 0004: FPF Skill Format Validation](adr/0004-fpf-skill-format-validation.md)
- [ADR 0005: FPF Engineering Suite Source](adr/0005-fpf-engineering-suite-source.md)
- [ADR 0006: Persistent Engineering Suite Cache](adr/0006-persistent-engineering-suite-cache.md)
- [ADR 0007: Four-Tier FPF Request Classification And Deterministic Admission Guard](adr/0007-fpf-request-classification-and-admission-guard.md)

## 3. For Maintainers: Validation, Promotion, Evidence & Process Models

- [Validation Guide (`validation.md`)](validation.md) — structural checks, plugin checks, skill format validators, and `doc-to-md` release gates.
- [Promoting Local Skills (`workflows/promote-local-skills.md`)](workflows/promote-local-skills.md) — workflow for promoting reviewed local changes into staged public skills.
- [FPF CI Notes (`fpf-ci.md`)](fpf-ci.md) — CI integration and automated checks for FPF artifacts.

### Release Evidence (`release-evidence/`)

- [doc-to-md MarkItDown 0.1.7 Promotion](release-evidence/doc-to-md-markitdown-0.1.7-promotion.md)
- [Shared DPF Development Procedure (2026-12-01)](release-evidence/dpf-development-2026-12-01.md)
- [FPF DPF Discovery 0.2.1](release-evidence/fpf-dpf-discovery-0.2.1.md)
- [FPF Suite Authorized Acquire](release-evidence/fpf-suite-authorized-acquire.md)

### Process Models (`process-models/assistant-user-interaction/`)

- [00 Problem Frame](process-models/assistant-user-interaction/00-problem-frame.md)
- [01 Boundary and Scope](process-models/assistant-user-interaction/01-boundary-and-scope.md)
- [02 Current OpenAI Process](process-models/assistant-user-interaction/02-current-openai-process.md)
- [03 Viewpoint Bundle](process-models/assistant-user-interaction/03-viewpoint-bundle.md)
- [04 API to Protocol Term Mapping](process-models/assistant-user-interaction/04-api-to-protocol-term-mapping.md)
- [05 Target FPF-Mediated Process](process-models/assistant-user-interaction/05-target-fpf-mediated-process.md)
- [06 Open Questions](process-models/assistant-user-interaction/06-open-questions.md)
