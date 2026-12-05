# Four-Layer Git & Agent Governance Package

This directory is the public entry point for the **4-layer agent governance architecture** across **Codex**, **Antigravity**, and **Claude Code** (described in [`docs/agent-governance-information-architecture.md`](../docs/agent-governance-information-architecture.md)).

Every layer is portable, sanitized (no machine-specific paths or private overlays), and tested independently:

| Layer | Role | Public Artifacts |
| --- | --- | --- |
| **Layer 1 — Canonical Policies** | Single source of truth for cross-agent norms, DORA thresholds, three-tier post-merge cleanup, and review matrices | [`docs/policies/git-branch-and-worktree-policy.md`](../docs/policies/git-branch-and-worktree-policy.md) (v2.1)<br>[`docs/agent-governance-information-architecture.md`](../docs/agent-governance-information-architecture.md) (v1.1) |
| **Layer 2 — Always-On Rules** | Compact 10–15 line entry rules loaded on every turn (stop rules, mandatory output Git summary, link to Layer 1) | [`governance/layer-2-rules/AGENTS.git.md`](layer-2-rules/AGENTS.git.md) (Codex / repo `AGENTS.md`)<br>[`governance/layer-2-rules/antigravity-rules-git.md`](layer-2-rules/antigravity-rules-git.md) (Antigravity `rules/git.md`)<br>[`governance/layer-2-rules/README.md`](layer-2-rules/README.md) |
| **Layer 3 — On-Demand Skills** | Executable multi-step procedures and CLI scripts (`start-work.sh`, `inspect-branches.py`, `finish-branch.py`) | [`skills/clean-worktree-guard/`](../skills/clean-worktree-guard/)<br>[`plugins/clean-worktree-guard/`](../plugins/clean-worktree-guard/) |
| **Layer 4 — Deterministic Hooks** | Millisecond fail-closed guardrails on `PreToolUse`, `pre-commit`, and `pre-push` (`2A-baseline`, `[GIT-ATTR]`, `[SANDBOX-WT]`, `H1`) | [`governance/layer-4-hooks/git_worktree_guard.py`](layer-4-hooks/git_worktree_guard.py)<br>[`governance/layer-4-hooks/test_git_worktree_guard.py`](layer-4-hooks/test_git_worktree_guard.py)<br>[`governance/layer-4-hooks/hooks.antigravity.example.json`](layer-4-hooks/hooks.antigravity.example.json)<br>[`governance/layer-4-hooks/hooks.codex.example.json`](layer-4-hooks/hooks.codex.example.json)<br>[`governance/layer-4-hooks/git-hooks/`](layer-4-hooks/git-hooks/) |

## Quick Verification

Run the Layer 3 and Layer 4 test suites from the repository root:

```bash
python3 -B skills/clean-worktree-guard/tests/test_finish_branch.py
python3 -B -m unittest governance/layer-4-hooks/test_git_worktree_guard.py -v
```
