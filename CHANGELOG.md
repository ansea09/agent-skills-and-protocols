# Changelog

Notable public changes to `agent-skills-and-protocols`.

## 2026-12-05

- **Public Four-Layer Agent Governance Package (`governance/`):** published portable, sanitized public versions of all 4 governance layers:
  - **Layer 1:** updated [Git Branch and Worktree Policy v2.1](docs/policies/git-branch-and-worktree-policy.md) (output Git summary, Layer 4 parity, open PR closeout check) and [Four-Layer Agent Governance Information Architecture v1.1](docs/agent-governance-information-architecture.md).
  - **Layer 2:** added portable always-on rule templates in [`governance/layer-2-rules/`](governance/layer-2-rules/) (`AGENTS.git.md` for Codex, `antigravity-rules-git.md` for Antigravity).
  - **Layer 3:** linked existing [`skills/clean-worktree-guard/`](skills/clean-worktree-guard/) and [`plugins/clean-worktree-guard/`](plugins/clean-worktree-guard/) from [`governance/README.md`](governance/README.md).
  - **Layer 4:** added zero-dependency portable [`governance/layer-4-hooks/git_worktree_guard.py`](governance/layer-4-hooks/git_worktree_guard.py) (supporting both Antigravity and Codex JSON hook payloads: `2A-baseline` pre-edit clean-worktree/protected-branch guard, `[GIT-ATTR]` `Co-Authored-By` trailer check, `[SANDBOX-WT]` `git worktree prune` protection), unit tests (`test_git_worktree_guard.py`), example `hooks.json` configs, and fail-closed (`H1`) `pre-commit.sample` / `pre-push.sample` Git hook templates.
- **Repository Information Architecture:** unified the root `README.md` / `README.ru.md` skill tables, added `docs/README.md` and `protocols/README.md` entry indexes, updated `docs/install.md` and `docs/install-plugins-for-nontechnical-users.md` for all four plugins, added `skills/clean-worktree-guard/README.md`, and replaced `changelog/notes.md` with this root `CHANGELOG.md`.
- **New public skill & Codex plugin (`clean-worktree-guard`):** published sanitized `skills/clean-worktree-guard/` and `plugins/clean-worktree-guard/` (registered in `.agents/plugins/marketplace.json`) with pre-edit clean worktree admission (`start-work.sh`), read-only merged branch and `clean_merged_worktrees` inspection (`inspect-branches.py`), and guarded single or `--batch-json` post-merge deletion (`finish-branch.py` with `head_not_on_base_branch` diagnostics and `reference-transaction` verification).
- **Policies & Agent Governance:** published [Git Branch and Worktree Policy v2.0](docs/policies/git-branch-and-worktree-policy.md) (RU) and [Four-Layer Agent Governance Information Architecture](docs/agent-governance-information-architecture.md) (RU).

## 2026-12-04

- **ADR 0007:** recorded [Four-Tier FPF Request Classification And Deterministic Admission Guard](docs/adr/0007-fpf-request-classification-and-admission-guard.md).
- **`fpf-work-guide`:** integrated shared DPF development procedure and release evidence (`docs/release-evidence/dpf-development-2026-12-01.md`).
- **`doc-to-md`:** improved illustrated library PDF transcript review and portable compatibility validation metadata.

## 2026-09-11

- **`speech-to-md`:**
  - Hardened `--force` handling (atomic replacement only after a successful build), safer transcription completion, and stricter temporary resource cleanup.
  - Added strict JSON stream validation for ASR outputs and removed ambiguous timestamp conversion.
  - Improved `--doctor` diagnostics to probe `whisper-cli` and `ffmpeg` executability and report detailed runtime status.
  - Switched default language to `auto` (overridable via `--language` or `SPEECH_TO_MD_LANGUAGE`) and synchronized staged skill and plugin copies.
