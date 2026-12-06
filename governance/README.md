# Three-Axis Git & Agent Governance Package (`X × Y × Z`)

This directory is the public entry point for the **three-axis agent governance architecture (`X × Y × Z`, IA v2.0)** across **Codex**, **Antigravity**, and **Claude Code** (described in [`docs/agent-governance-information-architecture.md`](../docs/agent-governance-information-architecture.md)).

Every published module is portable, sanitized (no machine-specific paths or private overlays), and tested independently:

| Stratum | Role | Public Artifacts |
| --- | --- | --- |
| **`X1` — Canonical Policies** | Single source of truth for cross-agent norms, DORA thresholds, three-tier post-merge cleanup, and review matrices | [`docs/policies/git-branch-and-worktree-policy.md`](../docs/policies/git-branch-and-worktree-policy.md) (v2.3)<br>[`docs/agent-governance-information-architecture.md`](../docs/agent-governance-information-architecture.md) (v2.0) |
| **`X2` — Always-On Rule Templates** | Compact 10–15 line entry rules loaded on every turn (stop rules, mandatory output Git summary, link to `X1`) | [`governance/layer-2-rules/AGENTS.git.md`](layer-2-rules/AGENTS.git.md) (Codex / repo `AGENTS.md`)<br>[`governance/layer-2-rules/antigravity-rules-git.md`](layer-2-rules/antigravity-rules-git.md) (Antigravity `rules/git.md`)<br>[`governance/layer-2-rules/README.md`](layer-2-rules/README.md) |
| **`X4` / `Y4` — On-Demand Skills & CLI** | Executable multi-step procedures and CLI scripts (`agent-git`, `start-work.sh`, `inspect-branches.py`, `finish-branch.py`) | [`skills/clean-worktree-guard/`](../skills/clean-worktree-guard/)<br>[`plugins/clean-worktree-guard/`](../plugins/clean-worktree-guard/) |
| **`Y2–Y3` / `Y5` — Deterministic Hooks** | Millisecond fail-closed guardrails on `PreToolUse`, `pre-commit`, and `pre-push` (`2A-baseline`, `[GIT-ATTR]`, `[SANDBOX-WT]`, `H1`) | [`governance/layer-4-hooks/portable_guard_common.py`](layer-4-hooks/portable_guard_common.py)<br>[`governance/layer-4-hooks/git_worktree_guard.py`](layer-4-hooks/git_worktree_guard.py)<br>[`governance/layer-4-hooks/test_git_worktree_guard.py`](layer-4-hooks/test_git_worktree_guard.py)<br>[`governance/layer-4-hooks/hooks.antigravity.example.json`](layer-4-hooks/hooks.antigravity.example.json)<br>[`governance/layer-4-hooks/hooks.codex.example.json`](layer-4-hooks/hooks.codex.example.json)<br>[`governance/layer-4-hooks/git-hooks/`](layer-4-hooks/git-hooks/) |

## Quick Verification

Run the Layer 3 and Layer 4 test suites from the repository root:

```bash
python3 -B skills/clean-worktree-guard/tests/test_finish_branch.py
python3 -B -m unittest governance/layer-4-hooks/test_git_worktree_guard.py -v
```
