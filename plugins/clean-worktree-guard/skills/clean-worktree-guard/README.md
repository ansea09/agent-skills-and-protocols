# clean-worktree-guard

Pre-edit Git worktree admission gate, read-only merged branch/worktree scanner, and guarded post-merge local branch finisher.

## What It Provides

- `scripts/agent-git` (+ `scripts/agent_git_lib.py`) — unified CLI orchestrator (`start`, `commit`, `check-staged`, `close`, `status`, `summary`, `doctor`) with faceted branch naming `agent/<runtime>/<slug>` (backward-compatible with `codex/<slug>`), `WorktreeLease`, sandbox-safe staged hygiene checks, local-only repo closure, and in-memory conflict detection.
- `scripts/start-work.sh` — blocks edits in dirty worktrees or detached HEAD and creates/selects a managed task branch (`agent/<runtime>/<slug>` or `codex/<slug>`) from a clean protected branch (never auto-stashes or resets).
- `scripts/inspect-branches.py` — read-only inventory of merged local task branches (`agent/*/*`, `codex/*`) and clean, unlocked linked worktrees in `40-tools-runtime/worktrees/<repo>/`, `AGENT_GIT_WORKTREES_ROOT`, or legacy `*-worktrees/` (`clean_merged_worktrees`). Never fetches or deletes.
- `scripts/finish-branch.py` — safely deletes one verified merged task branch or an approved batch (`--batch-json <path|->`) after checking `HEAD == base` (`head_not_on_base_branch`), live remote base (`git ls-remote`), and exact tip SHA under a `reference-transaction` hook. Never uses `git branch -D`.

## Prerequisites

- POSIX `sh`
- `git`
- Python 3 (standard library only)

## Quick Usage

```bash
# 1. Before editing a repository
/path/to/clean-worktree-guard/scripts/start-work.sh --slug <task-slug> --scope <any|infra|skill:name>

# 2. Read-only inventory of merged branches and clean merged worktrees
python3 -B /path/to/clean-worktree-guard/scripts/inspect-branches.py --repo <repo>

# 3. Close one verified merged branch from a clean worktree on the base branch
python3 -B /path/to/clean-worktree-guard/scripts/finish-branch.py \
  --repo <repo> --branch codex/<task-slug> --tip <full-sha> --base main
```

## Verification

```bash
python3 -B tests/test_finish_branch.py
```

For cross-agent Git branch and worktree policy, see [git-branch-and-worktree-policy.md](https://github.com/ansea09/agent-skills-and-protocols/blob/main/docs/policies/git-branch-and-worktree-policy.md).
