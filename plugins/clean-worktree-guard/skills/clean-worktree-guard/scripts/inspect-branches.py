#!/usr/bin/env python3
"""Read-only, bounded branch-cleanup advice. Never fetches or deletes refs."""

import argparse
from collections import Counter
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import shlex
import subprocess
import time


class InspectionError(Exception):
    pass


class Git:
    def __init__(self, repo, budget_seconds=10):
        self.repo = repo
        self.deadline = time.monotonic() + budget_seconds

    def run(self, *args, allowed=(0,), repo=None):
        remaining = self.deadline - time.monotonic()
        if remaining <= 0:
            raise InspectionError("scan_time_budget_exceeded")
        env = dict(os.environ, GIT_OPTIONAL_LOCKS="0", GIT_NO_LAZY_FETCH="1", GIT_NO_REPLACE_OBJECTS="1", GIT_TERMINAL_PROMPT="0")
        try:
            result = subprocess.run(
                ["git", "-C", str(repo if repo is not None else self.repo), *args], capture_output=True,
                env=env, timeout=remaining,
            )
        except subprocess.TimeoutExpired as exc:
            raise InspectionError("scan_time_budget_exceeded") from exc
        except OSError as exc:
            raise InspectionError("git_unavailable") from exc
        if result.returncode not in allowed:
            raise InspectionError("git_" + args[0] + "_failed")
        return result.stdout.decode("utf-8", "surrogateescape"), result.returncode

    def config(self, key, many=False):
        flag = "--get-all" if many else "--get"
        text, _ = self.run("config", "--local", flag, key, allowed=(0, 1))
        return text.splitlines()

    def refs(self):
        text, _ = self.run(
            "for-each-ref",
            "--format=%(refname)%00%(objectname)%00%(symref)%00%(upstream)%00%(committerdate:iso-strict)",
            "refs/heads/", "refs/remotes/",
        )
        refs = {}
        for line in text.splitlines():
            fields = line.split("\0")
            if len(fields) != 5:
                raise InspectionError("unreadable_ref_record")
            ref, oid, symref, upstream, committed_at = fields
            refs[ref] = dict(oid=oid, symref=symref, upstream=upstream,
                             committed_at=committed_at)
        return refs


PROTECTED = {"main", "master", "trunk", "release", "production", "develop", "development", "staging"}
ACTIVE_OP_MARKERS = (
    "MERGE_HEAD",
    "REBASE_HEAD",
    "CHERRY_PICK_HEAD",
    "REVERT_HEAD",
    "BISECT_LOG",
    "rebase-merge",
    "rebase-apply",
)


def parse_worktrees(raw):
    entries = []
    current = None
    for field in raw.split("\0"):
        if field == "":
            if current is not None:
                entries.append(current)
                current = None
            continue
        if field.startswith("worktree "):
            if current is not None:
                entries.append(current)
            current = {
                "path": field[9:],
                "head": None,
                "branch": None,
                "bare": False,
                "detached": False,
                "locked": False,
                "prunable": False,
            }
        elif current is not None:
            if field.startswith("HEAD "):
                current["head"] = field[5:]
            elif field.startswith("branch "):
                current["branch"] = field[7:]
            elif field == "bare":
                current["bare"] = True
            elif field == "detached":
                current["detached"] = True
            elif field == "locked" or field.startswith("locked "):
                current["locked"] = True
            elif field == "prunable" or field.startswith("prunable "):
                current["prunable"] = True
    if current is not None:
        entries.append(current)
    return entries


def is_in_worktrees_container(wt_path):
    resolved = Path(os.path.realpath(str(wt_path)))
    parent_parts = resolved.parent.parts
    if any(part.endswith("-worktrees") for part in parent_parts):
        return True
    if any(
        parent_parts[i] == "40-tools-runtime" and parent_parts[i + 1] == "worktrees"
        for i in range(len(parent_parts) - 1)
    ):
        return True
    raw_env = os.environ.get("AGENT_GIT_WORKTREES_ROOT", "").strip()
    if raw_env:
        env_root = Path(os.path.realpath(os.path.expanduser(raw_env)))
        if env_root in resolved.parents:
            return True
    return False


def is_clean_worktree(git, wt_path):
    try:
        if not os.path.isdir(wt_path):
            return False
    except OSError:
        return False
    try:
        status_out, status_rc = git.run(
            "status", "--porcelain=v1", "--untracked-files=all",
            allowed=(0, 128), repo=wt_path,
        )
        if status_rc != 0 or status_out != "":
            return False
        git_dir, gd_rc = git.run("rev-parse", "--git-dir", allowed=(0, 128), repo=wt_path)
        if gd_rc != 0:
            return False
        gd_path = git_dir.strip()
        if not os.path.isabs(gd_path):
            gd_path = os.path.join(wt_path, gd_path)
        for marker in ACTIVE_OP_MARKERS:
            if os.path.exists(os.path.join(gd_path, marker)):
                return False
        return True
    except (InspectionError, OSError):
        return False


def legacy_grafts_present(git):
    # Legacy grafts must not serve as evidence of published commit ancestry.
    if os.environ.get("GIT_GRAFT_FILE"):
        return True
    path, _ = git.run("rev-parse", "--git-path", "info/grafts")
    path = path.strip()
    if not os.path.isabs(path):
        path = os.path.join(git.repo, path)
    try:
        return os.path.getsize(path) > 0
    except FileNotFoundError:
        return False
    except OSError as exc:
        raise InspectionError("legacy_graft_state_unreadable") from exc


def choose_base(git, refs, requested, configured, allow_local_only=False):
    base = requested or (configured[-1] if configured else "")
    if base:
        local = base if base.startswith("refs/heads/") else "refs/heads/" + base
        source = "argument" if requested else "repository_config"
        if local not in refs:
            return None, "selected_local_base_missing"
        remote = refs[local]["upstream"]
        has_remote = bool(remote and remote.startswith("refs/remotes/") and remote in refs)
        if not has_remote and not allow_local_only:
            return None, "selected_base_needs_existing_remote_upstream"
        if allow_local_only:
            local_short = local[len("refs/heads/"):] if local.startswith("refs/heads/") else local
            if local_short not in PROTECTED:
                return None, "selected_local_base_not_canonical"
        if not has_remote:
            remote = None
    else:
        remote_defaults = {
            data["symref"] for ref, data in refs.items()
            if ref.startswith("refs/remotes/") and ref.endswith("/HEAD")
            and data["symref"] in refs
        }
        pairs = [(ref, data["upstream"]) for ref, data in refs.items()
                 if ref.startswith("refs/heads/") and data["upstream"] in remote_defaults]
        if len(pairs) == 1:
            local, remote = pairs[0]
            source = "remote_head_upstream_pair"
        elif allow_local_only:
            canonical = [r for r in ("refs/heads/main", "refs/heads/master") if r in refs]
            if len(canonical) == 0:
                return None, "selected_local_base_missing"
            if len(canonical) > 1:
                return None, "ambiguous_canonical_local_base"
            local = canonical[0]
            up = refs[local]["upstream"]
            remote = up if (up and up.startswith("refs/remotes/") and up in refs) else None
            source = "local_default_branch"
        else:
            return None, "select_cleanup_base_no_unique_remote_head_upstream_pair"
    return {
        "source": source, "local_ref": local, "local_sha": refs[local]["oid"],
        "remote_ref": remote, "remote_sha": refs[remote]["oid"] if remote else None,
        "remote_state": "local_only_not_checked" if allow_local_only else "cached_refs_not_refreshed",
    }, None


def is_task_branch(branch, task_prefix):
    if branch.startswith(task_prefix + "/"):
        return True
    if task_prefix == "codex" and branch.startswith("agent/") and branch.count("/") >= 2:
        return True
    return False


def inspect(args):
    now = datetime.now(timezone.utc)
    report = {
        "schema_version": 1, "status": "unknown", "observed_at": now.isoformat(),
        "repo": args.repo, "task_prefix": args.task_prefix, "inspected_count": 0,
        "base": None, "candidates": [], "clean_merged_worktrees": [],
        "exclusions": [], "exclusion_counts": {}, "errors": [],
        "warnings": ["Remote refs are a local snapshot; no fetch or PR query was performed.",
                     "Commit date is not branch creation date or proof that a branch is no longer needed."],
    }
    # Keep pre-edit inventory fast. Explicitly named closure branches can spend
    # more time verifying their exact tips without inspecting other tasks.
    raw_only = getattr(args, "only_branch", None) or []
    if isinstance(raw_only, str):
        only_branches = [raw_only]
    else:
        only_branches = [b for b in raw_only if b]
    git = Git(args.repo, budget_seconds=60 if only_branches else 10)
    try:
        refs = git.refs()
        heads = {ref: data for ref, data in refs.items() if ref.startswith("refs/heads/")}
        if only_branches:
            target_refs = ["refs/heads/" + b for b in dict.fromkeys(only_branches)]
            heads = {ref: heads[ref] for ref in target_refs if ref in heads}
            merged_patterns = target_refs
        else:
            merged_patterns = ["refs/heads/"]
        report["inspected_count"] = len(heads)
        head, _ = git.run("symbolic-ref", "-q", "HEAD", allowed=(0, 1))
        head = head.strip()
        worktrees_raw, _ = git.run("worktree", "list", "--porcelain", "-z")
        worktree_entries = parse_worktrees(worktrees_raw)
        occupied = {wt["branch"] for wt in worktree_entries if wt["branch"]}
        # Do not disregard locked or prunable worktree records.
        kept = git.config("codex.guard.keepBranch", many=True)
        base_config = git.config("codex.guard.cleanupBase")
        shallow, _ = git.run("rev-parse", "--is-shallow-repository")
        if shallow.strip() == "true":
            report["errors"].append("shallow_history_requires_manual_review")
            return report
        if legacy_grafts_present(git):
            report["errors"].append("legacy_grafts_require_manual_review")
            return report
        local_only = bool(getattr(args, "local_only", False))
        base, error = choose_base(git, refs, args.base, base_config, allow_local_only=local_only)
        if error:
            report.update(status="needs_base", errors=[error])
            return report
        report["base"] = base
        if not local_only and base["local_sha"] != base["remote_sha"]:
            report.update(status="base_not_synced", errors=["local_and_cached_remote_base_differ"])
            return report
        merged_text, _ = git.run("for-each-ref", "--merged=" + base["local_sha"],
                                 "--format=%(refname)", *merged_patterns)
        merged = set(merged_text.splitlines())
        for ref, data in sorted(heads.items()):
            branch = ref[len("refs/heads/"):]
            reason = None
            if ref == head:
                reason = "current_branch"
            elif branch == args.requested or ref == args.requested:
                reason = "requested_branch"
            elif branch in PROTECTED or ref == base["local_ref"]:
                reason = "protected_or_base_branch"
            elif ref in occupied:
                reason = "used_by_worktree"
            elif branch in kept or ref in kept:
                reason = "explicitly_kept"
            elif not is_task_branch(branch, args.task_prefix):
                reason = "outside_task_prefix"
            elif ref not in merged:
                reason = "ancestry_not_confirmed"
            upstream = {"ref": data["upstream"] or None, "state": "none",
                        "ahead": None, "behind": None}
            if not reason and data["upstream"]:
                if data["upstream"] not in refs:
                    upstream["state"] = "gone_in_local_snapshot"
                else:
                    counts, _ = git.run("rev-list", "--left-right", "--count",
                                         data["oid"] + "..." + refs[data["upstream"]]["oid"])
                    upstream["ahead"], upstream["behind"] = map(int, counts.split())
                    upstream["state"] = "available"
                    if upstream["ahead"] > 0:
                        reason = "ahead_of_upstream_requires_review"
            if reason:
                report["exclusions"].append({"branch": branch, "tip_sha": data["oid"],
                                             "reason": reason, "upstream": upstream})
                continue
            try:
                age = max(0, (now - datetime.fromisoformat(data["committed_at"])).days)
            except ValueError:
                age = None
            basis = (
                "tip_reachable_from_local_base_tip"
                if local_only
                else "tip_reachable_from_both_recorded_base_tips"
            )
            report["candidates"].append({
                "branch": branch, "tip_sha": data["oid"],
                "last_commit_at": data["committed_at"], "days_since_last_commit": age,
                "upstream": upstream, "basis": basis,
                "suggested_command": "git branch -d -- " + shlex.quote(branch),
                "requires": ["Confirm the task/PR is complete and no rollback or dependent work needs this branch.",
                             "At task closure, use the standing permission for that verified task branch. Other names need a separate instruction.",
                             "Before deletion, refresh/check relevant remote state and recheck this tip SHA, bases and worktree use.",
                             "If -d refuses, investigate; do not replace it with -D."],
            })

        # Advisory-only summary of clean, unlocked linked worktrees in worktree pools
        # (40-tools-runtime/worktrees/<repo>/, AGENT_GIT_WORKTREES_ROOT, or legacy *-worktrees/)
        # whose branch tip is already incorporated into both recorded base tips.
        if not only_branches:
            repo_real = os.path.realpath(args.repo)
            for wt in worktree_entries:
                if wt["bare"] or wt["locked"] or wt["prunable"] or wt["detached"]:
                    continue
                ref = wt["branch"]
                if not ref or not ref.startswith("refs/heads/"):
                    continue
                if os.path.realpath(wt["path"]) == repo_real:
                    continue
                if not is_in_worktrees_container(wt["path"]):
                    continue
                branch = ref[len("refs/heads/"):]
                if (
                    branch in PROTECTED
                    or ref == base["local_ref"]
                    or branch in kept
                    or ref in kept
                    or not is_task_branch(branch, args.task_prefix)
                    or ref not in refs
                    or ref not in merged
                    or wt["head"] != refs[ref]["oid"]
                ):
                    continue
                upstream_ref = refs[ref]["upstream"]
                if upstream_ref and upstream_ref in refs:
                    counts, _ = git.run("rev-list", "--left-right", "--count",
                                        refs[ref]["oid"] + "..." + refs[upstream_ref]["oid"])
                    ahead, _ = map(int, counts.split())
                    if ahead > 0:
                        continue
                if not is_clean_worktree(git, wt["path"]):
                    continue
                report["clean_merged_worktrees"].append({
                    "worktree_path": wt["path"],
                    "branch": branch,
                    "tip_sha": wt["head"],
                    "basis": "clean_unlocked_merged_worktree",
                    "note": "Advisory only; worktree is never removed automatically.",
                })

        # Ref changes or worktree changes invalidate the whole advisory snapshot.
        final_refs = git.refs()
        final_head, _ = git.run("symbolic-ref", "-q", "HEAD", allowed=(0, 1))
        final_worktrees, _ = git.run("worktree", "list", "--porcelain", "-z")
        if refs != final_refs or head != final_head.strip() or worktrees_raw != final_worktrees or kept != git.config("codex.guard.keepBranch", many=True) or base_config != git.config("codex.guard.cleanupBase") or legacy_grafts_present(git):
            report.update(status="changed_during_scan", candidates=[], clean_merged_worktrees=[], errors=["repository_state_changed_retry_inspection"])
        else:
            report["status"] = "checked"
    except (InspectionError, ValueError) as exc:
        report.update(status="unknown", candidates=[], clean_merged_worktrees=[], errors=[str(exc)])
    report["exclusion_counts"] = dict(Counter(item["reason"] for item in report["exclusions"]))
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", default=".")
    parser.add_argument("--task-prefix", default="codex")
    parser.add_argument("--requested", default="")
    parser.add_argument("--base", default="", help="Local base branch with a remote upstream")
    parser.add_argument("--local-only", action="store_true", help="Inspect against local base branch without requiring remote sync")
    parser.add_argument("--only-branch", action="append", help="Inspect one or more exact local branches for task closure")
    parser.add_argument("--guard-output", action="store_true")
    args = parser.parse_args()
    report = inspect(args)
    if args.guard_output:
        print("START_WORK_CLEANUP_STATUS=" + report["status"])
        print("START_WORK_CLEANUP_SCANNED=" + str(report["inspected_count"]))
        count = str(len(report["candidates"])) if report["status"] == "checked" else "unknown"
        print("START_WORK_CLEANUP_CANDIDATES=" + count)
        # Full per-branch exclusions remain available from this script's JSON mode.
        compact = {key: value for key, value in report.items() if key != "exclusions"}
        print("START_WORK_CLEANUP_JSON=" + json.dumps(compact, ensure_ascii=True, separators=(",", ":")))
    else:
        print(json.dumps(report, ensure_ascii=True, indent=2))


if __name__ == "__main__":
    main()
