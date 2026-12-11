---
name: clean-worktree-guard
description: "Enforce clean Git worktree admission before local file edits: create/select an agent/runtime/task-slug branch (legacy codex/task-slug), block dirty/unsafe trees, and handle post-merge branch cleanup via agent-git or start-work."
---

# Clean Worktree Guard

## Required First Move

Before any local file edit in a Git repository, run the unified CLI orchestrator (`agent-git`) or the legacy admission wrapper (`start-work.sh`) from the repository root:

```bash
scripts/agent-git start --slug <task-slug> --scope <any|infra|skill:name>
# Optional isolated linked worktree (+ APFS CoW .venv clone on macOS):
scripts/agent-git start --slug <task-slug> --isolated --bootstrap-venv
```

`agent-git start` creates or selects a faceted task branch `agent/<runtime>/<task-slug>` (for example `agent/antigravity/readme-update` or `agent/codex/readme-update`; pass `--legacy-prefix` for `codex/<task-slug>`), records a local `WorktreeLease` (`.git/.../agent-lease.json`), and reports `WIP`, `Branch Age`, and in-memory merge conflicts (`git merge-tree --write-tree`). When `--isolated` is passed, it creates the linked worktree under `40-tools-runtime/worktrees/<repo>/<slug>` (override via `AGENT_GIT_WORKTREES_ROOT`, fallback `<repo>-worktrees/<slug>`).

When Codex Desktop has already created a linked worktree, run `start --slug <task-slug> --adopt-worktree <full-source-sha>` from that checkout. Use the source commit selected for the Desktop task. The command checks the linked checkout, commit, clean state, branch availability, and lease before attaching a named branch in place. The same session can repeat the command with the same source SHA. Record `START_WORK_REPO`, `START_WORK_BRANCH`, and `START_WORK_ADOPTED_FROM_SHA` before editing.

For commits, three-tier closure, and mandatory output summaries:

```bash
scripts/agent-git commit -m "<message>" -- <paths...>
scripts/agent-git close --branch agent/<runtime>/<task-slug> [--delete-remote] [--check-prs]
scripts/agent-git summary [--check-remote] [--check-prs]
scripts/agent-git doctor
```

Legacy low-level scripts remain supported for backward compatibility:

```bash
scripts/start-work.sh --slug <task-slug> --scope <any|infra|skill:name>
```

If the repository wrapper is unavailable, run the bundled script from this
skill directory while keeping the target repository as the working directory:

```bash
/path/to/clean-worktree-guard/scripts/start-work.sh --slug <task-slug> --scope <any|infra|skill:name>
```

Use a short ASCII task slug, for example `clean-worktree-guard`,
`readme-update`, or `doc-to-md-release`. Choose scope as:

- `infra` for repository governance, scripts, docs, workflows, or registry work.
- `skill:<name>` for one skill source plus its directly related support files.
- `any` only when the task scope is still unknown.

## Gate Result

If the script prints `START_WORK_STATUS=ready`, file edits are allowed on the
reported `START_WORK_BRANCH`.

If the script exits non-zero or prints `START_WORK_STATUS=blocked`, do not edit
files in that worktree. Explain the reason, name the current and requested
branches, and propose the specific next step from the recovery hints:

- Existing target on a clean tree: switch to it and rerun the guard.
- Missing target: choose a base from the task/repository instructions, then
  create the task branch from that base. Do not silently inherit another
  task branch's commits.
- Target already used by another worktree: inspect and use that worktree,
  then rerun the guard there; do not force the branch out of it.
- Dirty tree: leave its changes in place and propose deliberate preservation
  or a separate clean worktree. Do not automatically stash, commit, reset,
  delete, or move the changes.
- Detached HEAD: use `--adopt-worktree` for a client-created linked checkout
  at the agreed source commit. In other checkouts, preserve the detached
  commit before selecting a task branch or base.

`START_WORK_SUGGESTED_COMMAND` is a quoted command to review;
`START_WORK_SUGGESTED_COMMAND_TEMPLATE` is incomplete until its placeholders
are resolved. Neither is executed by the guard or grants permission by itself.
Use the task's existing authorization and repository rules for a safe recovery;
ask only for a specific missing choice or permission, not a generic request to
"resolve the state". Rerun the guard after recovery before editing.

`--dry-run` reports planned readiness without changing the branch; it is not
proof of actual admission for editing.

## Strict Rules

- Do not use `apply_patch`, file-writing shell commands, formatters, generated
  rewrites, or bulk edits before the admission gate succeeds.
- Do not stash, commit, reset, checkout, delete files, or move dirty changes as
  an automatic recovery step.
- If the worktree is already dirty before a new task, stop edits in that
  worktree. Resolve its changes deliberately, or leave them intact while
  continuing in a separately admitted clean worktree.
- If neither `scripts/start-work.sh` nor the bundled skill script is available,
  perform the same logic manually: inspect `git status --short --branch`, block
  dirty worktrees, and create an `agent/<runtime>/<task-slug>` (or legacy `codex/<task-slug>`) branch from a clean
  protected branch before editing.

## Task Branch Lifecycle

Use one task branch while its work is in progress, under review or awaiting merge. Keep the merge target, accepted task-head commit and repository identifiable in the task, PR or handoff. Published work and decision records belong in the merge target and project history.

For a worktree adopted from a client, the lease holder closes it after checking that the client has finished using it and the accepted tip is integrated. Run `agent-git close --branch <task-branch> --tip <accepted-tip> --release-adopted-worktree` from the base checkout. Leave the linked checkout available while its client is using it.

### Close a merged task

When authorized to delete **one local `codex/*` branch for the task being closed** once its accepted tip is integrated into the published base, apply this at task closure in the chat that verifies the merge. A read-only inventory or starting a different task supplies candidates for a list only.

1. Identify the repository, local task branch, full accepted head OID and intended base from the work just completed or its explicit handoff. For a PR, verify that it was merged into that base from that head and repository. For a direct merge, use the task head accepted in that merge. An open PR, a PR-only delivery, a closed-but-unmerged PR or a handoff awaiting merge leaves the branch in place. Respect a request to keep it, an active dependent task or PR, a rollback window, or uncertainty about ownership.
2. Use the normal authorized synchronization of the merge target. If the server advanced, fetch the intended base and fast-forward its clean local checkout when that checkout is available to this task. Recheck the same accepted task tip. Leave a diverged base or an occupied checkout for its owner.

   When the task branch is checked out in **this task's own** worktree, check the accepted head, its incorporation into the published base, and that the worktree is clean, unlocked and free of Git operations in progress. Switch it to the known local base if that base is free. If the base is already checked out elsewhere and this task created its own linked worktree, remove that clean linked worktree (`git worktree remove -- <path>`, never `--force`) or release the branch with `git switch --detach "$accepted_tip"` in that linked worktree. When running inside a filesystem sandbox, remove worktrees located outside the active workspace and verify that the directory disappeared outside the sandbox. Keep dirty, busy, locked or other people's worktrees intact.
3. Run the installed finisher from a clean worktree whose `HEAD` is on the local base branch:

   ```bash
   python3 -B /path/to/clean-worktree-guard/scripts/finish-branch.py \
     --repo "$repo" --branch "$task_branch" --tip "$accepted_tip" --base "$local_base"
   ```

   For an explicitly approved batch of `{"branch", "tip"}` pairs, pass `--batch-json <path|->` instead of `--branch`/`--tip`: the finisher performs one `git ls-remote` check and one `git branch -d -- ...` call under one command-scoped `reference-transaction` hook.

   The finisher reuses the read-only scanner, verifies that `HEAD` is on the local base (`head_not_on_base_branch` with a `base_worktree` hint otherwise), checks the published base via `git ls-remote`, and calls `git branch -d`. It rechecks every expected tip, base and worktree exclusion while Git holds the deletion lock using a command-scoped `reference-transaction` hook. Existing repository hooks still apply. If the host cannot enforce that check, retain the branch for review. A squash or rebase with an unreachable original tip also goes to review.
4. Report `deleted` as the verified deletion and `already_absent` as an already absent ref. For a deferred or uncertain result, state the reason and verify the actual ref before retrying. A newer local tip needs its own disposition. Use [the scanner](scripts/inspect-branches.py) to offer the **other** eligible branches together, with names and reasons. Reuse a still-current inspection, or rescan after a ref change. Separate authorization for an exact list covers that list only.

## Branch Cleanup Advice

Each normal gate run also invokes `scripts/inspect-branches.py` for a separate,
read-only inspection. It inspects all local branch refs; deletion candidates
are limited to the selected task prefix (`codex/` by default). It never fetches,
prunes, switches or deletes branches. Cleanup findings do not alter the
admission result. The gate reads the current branch again after the advisory
before applying its mandatory admission checks. Missing Python 3, an unreadable repository or a timeout means
inspection is unavailable/unknown, not that no obsolete branches exist. The
scanner uses the Python 3 standard library. The pre-edit inventory has a 10-second read budget. The finisher's targeted inspection allows up to 60 seconds for its named branch(es).

The JSON report also includes an advisory-only `clean_merged_worktrees` list for clean, unlocked, non-prunable linked worktrees inside `40-tools-runtime/worktrees/<repo>/`, `AGENT_GIT_WORKTREES_ROOT`, or legacy `*-worktrees/` whose `codex/*` tip is already incorporated into both recorded base tips. These worktrees are never removed automatically.

Treat its output as a dated proposal, not a decision that a branch is obsolete:

- Exclude the current and requested branches, local protected names, the base,
  branches occupied by any worktree (including locked/prunable records), and
  branches explicitly retained in local `codex.guard.keepBranch` configuration.
- Identify the base through a cached remote HEAD and the local branch tracking
  that exact ref. If no unique pair exists, use the task/repository's known base
  via `--cleanup-base main` or local `codex.guard.cleanupBase`; ask only when
  that choice is genuinely missing. The chosen local base must have an existing
  remote upstream and match its recorded tip. Do not silently guess by name.
- A candidate's exact tip must be reachable from both recorded base tips. A
  branch ahead of its own upstream is retained for review. No upstream, or a
  gone upstream, alone proves neither unpublished work nor completed work.
- Exact ancestry may not recognise squash/rebase integration; report
  `ancestry_not_confirmed`, not a claim that the work was never merged. Shallow
  history, legacy grafts, Git errors or state changing during the scan withhold
  candidates. Replacement objects are disabled for ancestry checks; local
  rewritten history must not be treated as proof of published commits.
- Last commit time is context, not branch creation time or proof of obsolescence.
  Show the recorded tip, base refs/SHA and why deletion can be considered.

The compact gate output uses `START_WORK_CLEANUP_STATUS` and
`START_WORK_CLEANUP_JSON`. For all per-branch exclusions, run the scanner
without `--guard-output`. A non-`checked` result must not be presented as an
empty successful scan. Remote refs are only the local snapshot: the inspection
cannot establish current server or PR state, rollback needs or dependencies
between active tasks.

Offer other named candidates with their tips, base and remaining PR/task or retention checks. On an explicit instruction for a listed set, recheck the exact tips and published base before using guarded deletion (or `--batch-json`) for the approved names. The standing permission above covers only the completed task's branch. Preserve a refusal from `git branch -d`. The read-only scan, elapsed time and a request to configure this policy supply no authorization to remove a backlog of branches.

## Role Boundary

This skill protects local editing and the post-merge closeout described above. Git hooks and CI may still be used
for commit, push, and pull-request validation, but they are later controls and
do not replace this pre-edit gate.

For cross-agent branch and worktree invariants, DORA WIP and branch-age targets (`<= 3` active task branches, `<= 24h` lifetime), symlink boundaries, three-tier remote/remote-tracking/local cleanup, and backlog audit procedures, follow [git-branch-and-worktree-policy.md](https://github.com/ansea09/agent-skills-and-protocols/blob/main/docs/policies/git-branch-and-worktree-policy.md).
