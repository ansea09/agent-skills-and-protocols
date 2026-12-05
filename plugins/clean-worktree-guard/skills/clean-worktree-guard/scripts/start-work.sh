#!/usr/bin/env sh
set -eu

usage() {
  cat <<'USAGE'
Usage:
  scripts/start-work.sh --slug <task-slug> [--scope any|infra|skill:<name>]
                        [--branch <branch>] [--branch-prefix codex]
                        [--dry-run] [--cleanup-base <local-branch>]

Codex pre-edit admission gate for local Git work.

Run this before the first file edit for a task. It refuses to proceed when the
worktree is already dirty. If the current branch is protected and the worktree
is clean, it creates or switches to a task branch before edits begin.
When blocked, it reports a safe next action. Suggested commands are never run;
command templates contain placeholders that must be resolved before use.
A separate read-only cleanup check reports merged task-branch candidates. It
never deletes or fetches, and an unavailable cleanup check does not block admission.
USAGE
}

die() {
  reason="$1"
  printf 'START_WORK_STATUS=blocked\n'
  printf 'START_WORK_REASON=%s\n' "$1"
  shift
  if [ "$#" -gt 0 ]; then
    printf 'ERROR: %s\n' "$*" >&2
  fi
  suggest_recovery "$reason"
  exit 1
}

info() {
  printf '%s\n' "$*"
}

shell_quote() {
  printf "'"
  printf '%s' "$1" | sed "s/'/'\\\\''/g"
  printf "'"
}

valid_recovery_target() {
  [ -n "${target_branch:-}" ] || return 1
  git check-ref-format --branch "$target_branch" >/dev/null 2>&1 || return 1
  case "$target_branch" in main|master|trunk|release|production) return 1 ;; esac
  case "$target_branch" in "$branch_prefix"/*|agent/*/*|codex/*) return 0 ;; *) return 1 ;; esac
}

suggest_recovery() {
  recovery_reason="$1"
  [ -z "${repo_root:-}" ] || info "START_WORK_REPO=$repo_root"
  info "START_WORK_CURRENT_BRANCH=${current_branch:-unknown}"
  info "START_WORK_TARGET_BRANCH=${target_branch:-unspecified}"
  case "$recovery_reason" in
    branch_mismatch|dirty_worktree|switch_failed)
      if ! valid_recovery_target; then
        info "START_WORK_NEXT_ACTION=choose_valid_target"
        info "START_WORK_SUGGESTION_NOTE=Choose a task branch with --slug or a valid --branch; preserve existing changes before retrying."
        return
      fi
      target_worktree="$(git for-each-ref --format='%(worktreepath)' -- "refs/heads/$target_branch" 2>/dev/null || true)"
      if [ -n "$target_worktree" ] && [ "$target_worktree" != "$repo_root" ]; then
        info "START_WORK_NEXT_ACTION=use_existing_worktree"
        info "START_WORK_TARGET_WORKTREE=$target_worktree"
        info "START_WORK_SUGGESTED_COMMAND=cd $(shell_quote "$target_worktree")"
        info "START_WORK_SUGGESTION_NOTE=The target branch is checked out there. Inspect that worktree and rerun the guard there; leave this worktree unchanged."
      elif [ "$recovery_reason" = switch_failed ]; then
        info "START_WORK_NEXT_ACTION=inspect_switch_failure"
        info "START_WORK_SUGGESTED_COMMAND=git status --short --branch"
        info "START_WORK_SUGGESTION_NOTE=Inspect the Git failure, worktree list and ref locks before retrying; do not force the switch or remove a lock without checking its owner."
      elif [ "$recovery_reason" = dirty_worktree ]; then
        info "START_WORK_NEXT_ACTION=preserve_changes_or_isolate_task"
        if [ -n "$target_worktree" ]; then
          info "START_WORK_SUGGESTED_COMMAND_TEMPLATE=git worktree add -b '<new-task-branch>' '<new-worktree-path>' '<verified-base-ref>'"
        elif git show-ref --verify --quiet "refs/heads/$target_branch"; then
          info "START_WORK_SUGGESTED_COMMAND_TEMPLATE=git worktree add '<new-worktree-path>' $(shell_quote "$target_branch")"
        else
          info "START_WORK_SUGGESTED_COMMAND_TEMPLATE=git worktree add -b $(shell_quote "$target_branch") '<new-worktree-path>' '<verified-base-ref>'"
        fi
        info "START_WORK_SUGGESTION_NOTE=Keep staged, unstaged and untracked work here. Deliberately preserve it, or use a separate clean worktree with an unused path; select a task-appropriate base for a new branch. Do not stash, reset, commit or force automatically."
      elif git show-ref --verify --quiet "refs/heads/$target_branch"; then
        info "START_WORK_NEXT_ACTION=switch_existing_branch"
        info "START_WORK_SUGGESTED_COMMAND=git switch -- $(shell_quote "$target_branch")"
        info "START_WORK_SUGGESTION_NOTE=Switch to the existing task branch, then rerun the guard with the same target before editing."
      else
        info "START_WORK_NEXT_ACTION=select_base_then_create_branch"
        info "START_WORK_SUGGESTED_COMMAND_TEMPLATE=git switch -c $(shell_quote "$target_branch") -- '<verified-base-ref>'"
        info "START_WORK_SUGGESTION_NOTE=Choose the base from the task or repository instructions; do not silently inherit commits from the current task branch. After creation, rerun the guard with the same target."
      fi
      ;;
    detached_head)
      detached_commit="$(git rev-parse --verify HEAD 2>/dev/null || true)"
      info "START_WORK_NEXT_ACTION=preserve_detached_work_then_select_branch"
      info "START_WORK_CURRENT_COMMIT=${detached_commit:-unknown}"
      info "START_WORK_SUGGESTED_COMMAND_TEMPLATE=git branch '<preservation-branch>' $(shell_quote "${detached_commit:-HEAD}")"
      info "START_WORK_SUGGESTION_NOTE=Review and preserve detached work under an unused branch name before leaving it; then select the task branch or verified base and rerun the guard."
      ;;
    missing_slug|nonstandard_task_branch|invalid_branch|protected_target_branch|nonstandard_target_branch)
      info "START_WORK_NEXT_ACTION=choose_valid_target"
      info "START_WORK_SUGGESTION_NOTE=Rerun with --slug for this task, or --branch using the selected prefix. A protected branch is not a task target; do not rename an existing task branch without checking ownership."
      ;;
    not_git_repo)
      info "START_WORK_NEXT_ACTION=select_repository"
      info "START_WORK_SUGGESTION_NOTE=Run the guard inside the intended existing Git repository."
      ;;
    *)
      info "START_WORK_NEXT_ACTION=correct_arguments"
      info "START_WORK_SUGGESTION_NOTE=Check --help and correct the reported arguments before retrying."
      ;;
  esac
}

inspect_branch_cleanup() {
  guard_dir="$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
  cleanup_script="$guard_dir/inspect-branches.py"
  if command -v python3 >/dev/null 2>&1 && [ -r "$cleanup_script" ]; then
    if python3 "$cleanup_script" --guard-output --repo="$repo_root" \
        --task-prefix="$branch_prefix" --requested="$target_branch" --base="$cleanup_base"; then
      return 0
    fi
    info "START_WORK_CLEANUP_STATUS=unknown"
    info "START_WORK_CLEANUP_CANDIDATES=unknown"
    info "START_WORK_CLEANUP_NOTE=Cleanup inspection failed; do not interpret this as no obsolete branches."
  else
    info "START_WORK_CLEANUP_STATUS=unavailable"
    info "START_WORK_CLEANUP_CANDIDATES=unknown"
    info "START_WORK_CLEANUP_NOTE=Cleanup inspection needs Python 3 and the bundled inspect-branches.py; admission checks still run."
  fi
}

slug=""
scope="any"
branch=""
branch_prefix="codex"
dry_run=0
cleanup_base=""

while [ "$#" -gt 0 ]; do
  case "$1" in
    --slug)
      [ "$#" -ge 2 ] || die "usage" "--slug requires a value"
      slug="$2"
      shift 2
      ;;
    --scope)
      [ "$#" -ge 2 ] || die "usage" "--scope requires a value"
      scope="$2"
      shift 2
      ;;
    --branch)
      [ "$#" -ge 2 ] || die "usage" "--branch requires a value"
      branch="$2"
      shift 2
      ;;
    --branch-prefix)
      [ "$#" -ge 2 ] || die "usage" "--branch-prefix requires a value"
      branch_prefix="$2"
      shift 2
      ;;
    --cleanup-base)
      [ "$#" -ge 2 ] || die "usage" "--cleanup-base requires a local branch name"
      cleanup_base="$2"
      shift 2
      ;;
    --dry-run)
      dry_run=1
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      die "usage" "unknown argument: $1"
      ;;
  esac
done

case "$scope" in
  any|infra|skill:*) ;;
  *) die "invalid_scope" "unsupported scope: $scope" ;;
esac

repo_root="$(git rev-parse --show-toplevel 2>/dev/null)" || die "not_git_repo" "not inside a Git repository"
cd "$repo_root"

safe_slug=""
if [ -n "$slug" ]; then
  safe_slug="$(printf '%s' "$slug" \
    | tr '[:upper:]' '[:lower:]' \
    | sed 's/[^a-z0-9._-]/-/g; s/--*/-/g; s/^-//; s/-$//')"
fi

if [ -n "$branch" ]; then
  target_branch="$branch"
elif [ -n "$safe_slug" ]; then
  target_branch="${branch_prefix}/${safe_slug}"
else
  target_branch=""
fi

inspect_branch_cleanup

# Advisory snapshots are not admission snapshots: read the branch again now.
current_branch="$(git branch --show-current 2>/dev/null || true)"

status_output="$(git status --porcelain=v1 --untracked-files=all)"
if [ -n "$status_output" ]; then
  printf '%s\n' "$status_output" >&2
  die "dirty_worktree" "worktree is already dirty; resolve existing changes before starting new work"
fi

if [ -z "$current_branch" ]; then
  die "detached_head" "cannot start work from detached HEAD"
fi

case "$current_branch" in
  main|master|trunk|release|production)
    protected_branch=1
    ;;
  *)
    protected_branch=0
    ;;
esac

if [ "$protected_branch" -eq 1 ] && [ -z "$target_branch" ]; then
  die "missing_slug" "protected branch requires --slug or --branch before edits"
fi

if [ -n "$target_branch" ]; then
  git check-ref-format --branch "$target_branch" >/dev/null 2>&1 \
    || die "invalid_branch" "invalid target branch: $target_branch"
  case "$target_branch" in
    main|master|trunk|release|production)
      die "protected_target_branch" "target branch is protected: $target_branch"
      ;;
  esac
  case "$target_branch" in
    "$branch_prefix"/*|agent/*/*|codex/*) ;;
    *)
      die "nonstandard_target_branch" "target branch must use prefix agent/<runtime>/ or $branch_prefix/: $target_branch"
      ;;
  esac
fi

action="existing_branch"
ready_branch="$current_branch"

if [ "$protected_branch" -eq 1 ]; then
  if git show-ref --verify --quiet "refs/heads/$target_branch"; then
    action="switched_branch"
    if [ "$dry_run" -eq 0 ]; then
      git switch "$target_branch" >/dev/null 2>&1 \
        || die "switch_failed" "cannot switch to existing branch: $target_branch"
    fi
  else
    action="created_branch"
    if [ "$dry_run" -eq 0 ]; then
      git switch -c "$target_branch" >/dev/null 2>&1 \
        || die "switch_failed" "cannot create branch: $target_branch"
    fi
  fi
  ready_branch="$target_branch"
else
  if [ -n "$target_branch" ] && [ "$current_branch" != "$target_branch" ]; then
    die "branch_mismatch" "current branch $current_branch differs from requested branch $target_branch; select or isolate the intended task branch before retrying"
  fi
  case "$current_branch" in
    "$branch_prefix"/*|agent/*/*|codex/*) ;;
    *)
      die "nonstandard_task_branch" "current branch must use prefix agent/<runtime>/ or $branch_prefix/: $current_branch"
      ;;
  esac
fi

info "START_WORK_STATUS=ready"
info "START_WORK_ACTION=$action"
info "START_WORK_BRANCH=$ready_branch"
info "START_WORK_SCOPE=$scope"
info "START_WORK_REPO=$repo_root"
