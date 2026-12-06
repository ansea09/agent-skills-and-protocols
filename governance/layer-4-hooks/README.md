# Layer 4 — Portable Deterministic Git Hooks

This directory provides the public, zero-dependency (Python 3.9+ standard library) reference implementation of deterministic hooks (**`Y2–Y5`**) from the [Three-Axis Agent Governance Information Architecture v2.0 (`X × Y × Z`)](../../docs/agent-governance-information-architecture.md) and [Git Branch and Worktree Policy v2.3](../../docs/policies/git-branch-and-worktree-policy.md).

## What Is Included

| File | Purpose |
| --- | --- |
| [`portable_guard_common.py`](portable_guard_common.py) | Portable pure-Python base parser kernel (shell segments, FPF waivers, Git/`agent-git` read-only checks, task-branch deletion, `Co-Authored-By` trailers). |
| [`git_worktree_guard.py`](git_worktree_guard.py) | Standalone `PreToolUse` / `PostToolUse` / `UserPromptSubmit` / `Stop` hook supporting **both Antigravity and Codex** JSON payloads on top of `portable_guard_common.py`. |
| [`test_git_worktree_guard.py`](test_git_worktree_guard.py) | Unit test suite covering Antigravity & Codex modes, overrides, SQLite privacy, and fail-closed error handling. |
| [`hooks.antigravity.example.json`](hooks.antigravity.example.json) | Example Antigravity `hooks.json` entry (including optional `manage_subagents|swarm` matcher). |
| [`hooks.codex.example.json`](hooks.codex.example.json) | Example Codex `hooks.json` entries (`UserPromptSubmit`, `PreToolUse`, `PostToolUse`, `Stop`). |
| [`git-hooks/pre-commit.sample`](git-hooks/pre-commit.sample) | Fail-closed (`H1`) local Git `pre-commit` hook template. |
| [`git-hooks/pre-push.sample`](git-hooks/pre-push.sample) | Fail-closed (`H1`) local Git `pre-push` hook template (preserving `git lfs pre-push`). |

## Enforced Guardrails

1. **`[GIT-WORKTREE]` (`2A-baseline`):** Before the first file edit in a Git repository (`edit_file`/`write_file` in Antigravity, `apply_patch` in Codex), blocks edits if the repository is on a protected branch (`main`, `master`, `trunk`, `release`, `production`), in `detached HEAD`, or already has uncommitted changes. Once the repository passes clean-tree admission (or `START_WORK_STATUS=ready` is observed), subsequent edits in the same session and branch proceed without friction. Non-Git directories, Antigravity `artifactDirectoryPath`, and `GIT_GUARD_EXEMPT_REPOS` are exempt.
2. **`[GIT-ATTR]`:** Blocks `git commit` commands missing the required `Co-Authored-By` trailer (supports `--trailer`, `-m`, `-F`, `-F -` heredocs, chained commands, and exempts `--amend --no-edit` and `--dry-run`).
3. **`[SANDBOX-WT]` (`P1`):** Blocks `git worktree prune` inside a filesystem sandbox (where external worktrees appear `prunable`), unless `--dry-run` / `-n` is passed or sandbox escalation (`BypassSandbox: true` / `sandbox_permissions: "require_escalated"`) is used.
4. **Fail-Closed Local Git Hooks (`H1`):** `git-hooks/pre-commit.sample` and `git-hooks/pre-push.sample` exit `1` instead of silently succeeding (`exit 0`) when the configured policy checker is not executable in the current environment.
5. **`[GIT-BRANCH-DELETE]`:** Blocks direct `git branch -d/-D/--delete` on managed task branches (`agent/*`, `codex/*`), advising `agent-git close` unless `[allow-branch-delete]` is supplied.
6. **`[GIT-UNCOMMITTED]` (Soft `Stop` Reminder):** Warns on `Stop` if a repository mutated in the session still has uncommitted changes, without blocking completion (suppressed via `[keep-dirty]` / `черновик`).
7. **`[SUBAGENT-KILL]` (Optional Antigravity Guard):** When `manage_subagents|swarm` is included in `PreToolUse` `matcher`, blocks `kill` / `kill_all` for isolated (`branch` / `share`) subagents or dirty/unmerged worker worktrees until edits are integrated or `[allow-kill-worktree]` is supplied. Ordinary `inherit` subagents run without friction.

## Per-Turn User Overrides & Environment Toggles

| Control | Scope | Effect |
| --- | --- | --- |
| `[allow-main-edit]` / `прямо в main` | Current turn | Allow editing on a protected branch or `detached HEAD` |
| `[allow-dirty]` / `разреши грязное дерево` | Current turn | Allow editing in a pre-existing dirty worktree |
| `[no-trailer]` / `без трейлера` | Current turn | Skip `Co-Authored-By` check for this turn |
| `[allow-prune]` / `разреши worktree prune` | Current turn | Allow `git worktree prune` in sandbox for this turn |
| `[allow-branch-delete]` / `разреши удаление ветки` | Current turn | Allow direct `git branch -d/-D` on a managed task branch for this turn |
| `[keep-dirty]` / `черновик` | Current turn | Suppress the soft `[GIT-UNCOMMITTED]` reminder on `Stop` |
| `[allow-kill-worktree]` / `разреши удалить worktree` | Current turn | Allow `manage_subagents(kill/kill_all)` / `swarm(kill)` before integration |
| `GIT_GUARD_TRAILER` | Env | Override required trailer line (defaults to Antigravity or Codex trailer by payload format) |
| `GIT_GUARD_EXEMPT_REPOS` | Env | Path-separator-delimited list of repo roots exempt from `2A-baseline` |
| `GIT_GUARD_STRICT_GIT=0` | Env | Disable `[GIT-WORKTREE]` check |
| `GIT_GUARD_STRICT_COMMIT_TRAILER=0` | Env | Disable `[GIT-ATTR]` check |
| `GIT_GUARD_ALLOW_PRUNE=1` | Env | Disable `[SANDBOX-WT]` check |
| `GIT_GUARD_STRICT_BRANCH_DELETE=0` | Env | Disable `[GIT-BRANCH-DELETE]` check |
| `GIT_GUARD_UNCOMMITTED_REMINDER=0` | Env | Disable `[GIT-UNCOMMITTED]` soft `Stop` reminder |
| `GIT_GUARD_STRICT_SUBAGENT_KILL=0` | Env | Disable `[SUBAGENT-KILL]` check |
| `GIT_GUARD_STATE_DIR` | Env | Directory for Codex SQLite state (stores SHA-256 digests and booleans only; no raw prompts or paths) |
| `GIT_GUARD_DISABLED=1` | Env | Disable the entire hook |
| `hooks.checkPublicPaths=false` / `CLEAN_TREE_POLICY_CHECK_PUBLIC_PATHS=0` | Git config / Env | Private-repo mode for `pre-commit.sample`: skip host-path checks (`--no-public-path-check`) while keeping `.DS_Store`, `__pycache__`, `*.pyc`, and `--scope` enforcement |

## Run Tests

```bash
python3 -B governance/layer-4-hooks/test_git_worktree_guard.py
```

## Updating Local `.git/hooks/*`

Never call `edit_file` or `write_file` directly on paths inside `.git/` (such as `.git/hooks/pre-commit`): update the tracked template in `governance/layer-4-hooks/git-hooks/` (`pre-commit.sample` / `pre-push.sample`) first, then install it via shell copy and executable bit:

```bash
cp governance/layer-4-hooks/git-hooks/pre-commit.sample .git/hooks/pre-commit
chmod +x .git/hooks/pre-commit
```
