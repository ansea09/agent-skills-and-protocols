# Layer 2 — Portable Always-On Git Rules

These templates implement **Layer 2** of the [Four-Layer Agent Governance Information Architecture](../../docs/agent-governance-information-architecture.md) for the [Git Branch and Worktree Policy v2.1](../../docs/policies/git-branch-and-worktree-policy.md).

## Files

- [`AGENTS.git.md`](AGENTS.git.md) — ready-to-paste section for Codex global `${CODEX_HOME:-$HOME/.codex}/AGENTS.md` or a repository-level `AGENTS.md`.
- [`antigravity-rules-git.md`](antigravity-rules-git.md) — ready-to-copy rule file for an Antigravity plugin (`$HOME/.gemini/config/plugins/<bundle>/rules/git.md`, stays well under the 24 KB rule limit).

## Customization Before Enabling

1. Replace `<PATH_TO_POLICY>` with the local path or repository URL of `docs/policies/git-branch-and-worktree-policy.md`.
2. Replace `<PATH_TO_CLEAN_WORKTREE_GUARD>` with your installed `clean-worktree-guard/SKILL.md` path.
3. Keep Layer 2 compact (10–15 lines per cross-cutting policy): detailed procedures belong in Layer 1 (`docs/policies/`) and Layer 3 (`skills/`).
4. Pair with Layer 4 hooks ([`../layer-4-hooks/`](../layer-4-hooks/)) so stop rules are enforced deterministically rather than relying on prompt compliance alone.
