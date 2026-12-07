#!/usr/bin/env python3
"""Delete one or a verified batch of completed local task branches after their accepted tips are on the published base."""
import argparse
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
from uuid import uuid4

sys.dont_write_bytecode = True
os.environ.setdefault("PYTHONDONTWRITEBYTECODE", "1")

HERE = Path(__file__).resolve()
_SCRIPT_DIR = str(HERE.parent)
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)
import agent_git_lib as ag_lib  # noqa: E402

EXPECTATION = "CODEX_FINISH_BRANCH_EXPECTATION"
OID_RE = re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64})")


class Retain(Exception):
    """The evidence no longer admits the requested deletion."""

    def __init__(self, reason, **details):
        super().__init__(reason)
        self.reason = reason
        self.details = {k: v for k, v in details.items() if v is not None}


def git(repo, *args, env=None, timeout=25):
    return subprocess.run(["git", "-C", str(repo), *args], env=env, timeout=timeout,
                          stdin=subprocess.DEVNULL, capture_output=True, text=True, errors="surrogateescape")


def find_base_worktree(repo, base_local_ref):
    listed = git(repo, "worktree", "list", "--porcelain", "-z")
    if listed.returncode != 0:
        return None
    current = None
    entries = []
    for field in listed.stdout.split("\0"):
        if field == "":
            if current is not None:
                entries.append(current)
                current = None
            continue
        if field.startswith("worktree "):
            if current is not None:
                entries.append(current)
            current = {"path": field[9:], "branch": None, "prunable": False}
        elif current is not None:
            if field.startswith("branch "):
                current["branch"] = field[7:]
            elif field == "prunable" or field.startswith("prunable "):
                current["prunable"] = True
    if current is not None:
        entries.append(current)
    for entry in entries:
        if entry["branch"] == base_local_ref and not entry["prunable"]:
            return entry["path"]
    return None


def check_head_on_base(repo, base):
    head = git(repo, "symbolic-ref", "-q", "HEAD")
    if head.returncode == 0 and head.stdout.strip() == base["local_ref"]:
        return
    base_wt = find_base_worktree(repo, base["local_ref"])
    if base_wt:
        hint = f"Run finish-branch.py from the worktree checked out on {base['local_ref']}: {base_wt}"
    else:
        hint = f"Switch a clean worktree to {base['local_ref']} and rerun finish-branch.py."
    raise Retain("head_not_on_base_branch", base_worktree=base_wt, hint=hint)


def check_base_worktree_offline_guards(repo, session_id="", force_lease=False):
    """Shared local preflight for offline closure: clean base worktree and no active peer lease."""
    if not ag_lib.is_worktree_clean(repo):
        raise Retain("worktree_dirty")
    lease = ag_lib.read_lease(repo)
    if lease and not force_lease:
        sess = ag_lib.current_session_hash(session_id or None)
        if ag_lib.classify_lease(lease, session_hash=sess) == "active_peer":
            raise Retain("active_peer_lease")


def run_inspector(repo, branches, base_name, verify_remote=False):
    cmd = [sys.executable, "-B", str(HERE.with_name("inspect-branches.py")),
           "--repo", str(repo), "--base", base_name]
    if not verify_remote:
        cmd.append("--local-only")
    for branch in branches:
        cmd.extend(["--only-branch", branch])
    proc = subprocess.run(cmd, capture_output=True, timeout=90)
    if proc.returncode:
        raise Retain("inspection_unavailable")
    report = json.loads(proc.stdout)
    if report["status"] != "checked":
        reasons = report.get("errors") or [report["status"]]
        raise Retain("inspection_" + ", ".join(reasons))
    return report


def evaluate_inspected_branch(repo, report, branch, tip):
    candidate = next((item for item in report["candidates"] if item["branch"] == branch), None)
    if candidate is None:
        reason = next((item["reason"] for item in report["exclusions"] if item["branch"] == branch),
                      "branch_no_longer_in_scan")
        raise Retain(reason)
    if candidate["tip_sha"] != tip:
        raise Retain("accepted_tip_changed")
    if git(repo, "symbolic-ref", "-q", "refs/heads/" + branch).returncode != 1:
        raise Retain("branch_is_not_a_direct_ref")


def inspect_candidate(repo, branch, tip, base_name, verify_remote=False):
    report = run_inspector(repo, [branch], base_name, verify_remote=verify_remote)
    evaluate_inspected_branch(repo, report, branch, tip)
    return report["base"]


def check_server(repo, base):
    upstream = git(repo, "for-each-ref", "--format=%(upstream:remotename)%09%(upstream:remoteref)",
                   "--", base["local_ref"])
    fields = upstream.stdout.rstrip("\n").split("\t")
    if upstream.returncode or len(fields) != 2 or fields[0] in ("", ".") or not fields[1].startswith("refs/heads/"):
        raise Retain("base_remote_identity_unavailable")
    remote, remote_ref = fields
    result = git(repo, "ls-remote", "--exit-code", "--refs", "--", remote, remote_ref)
    if result.returncode:
        raise Retain("live_server_base_unavailable")
    if result.stdout.splitlines() != [base["local_sha"] + "\t" + remote_ref]:
        raise Retain("live_server_base_changed")


def validate_transaction(phase):
    # A plain branch -d receives names rather than expected OIDs. Git holds
    # the ref lock in 'prepared', so a different tip cannot slip past this check.
    updates = [line.rstrip(b"\n").split(b" ", 2) for line in sys.stdin.buffer]
    if phase != "prepared":
        return
    expected = json.loads(os.environ[EXPECTATION])
    if "targets" in expected:
        targets = {os.fsencode(ref): tip for ref, tip in expected["targets"].items()}
    else:
        targets = {os.fsencode("refs/heads/" + expected["branch"]): expected["tip"]}

    seen_branches = []
    for old, new, ref in updates:
        if not ref.startswith(b"refs/heads/"):
            continue
        if ref not in targets:
            raise Retain("different_ref_update")
        tip = targets[ref]
        zero = b"0" * len(tip)
        if new != zero or old not in (zero, tip.encode("ascii")):
            raise Retain("different_ref_update")
        seen_branches.append((os.fsdecode(ref)[len("refs/heads/"):], tip))

    if not seen_branches:
        return
    report = run_inspector(
        expected["repo"],
        [b for b, _ in seen_branches],
        expected["base_name"],
        verify_remote=bool(expected.get("verify_remote", False)),
    )
    if report["base"] != expected["base"]:
        raise Retain("base_changed_during_deletion")
    for branch, tip in seen_branches:
        evaluate_inspected_branch(expected["repo"], report, branch, tip)


def _prepare_hook_options(repo):
    # Add a hook for this command only. Git still runs the repository's own hooks.
    name = "codex-finish-" + uuid4().hex
    command = shlex.join([sys.executable, "-B", str(HERE), "--reference-transaction"])
    options = ["-c", "hook." + name + ".event=reference-transaction",
               "-c", "hook." + name + ".command=" + command]
    listed = git(repo, *options, "hook", "list", "reference-transaction")
    if listed.returncode or name not in listed.stdout.splitlines():
        raise Retain("git_cannot_guard_the_expected_tip")
    return options


def _validate_branch_and_tip(repo, branch, tip):
    is_valid_prefix = isinstance(branch, str) and (
        branch.startswith("codex/") or (branch.startswith("agent/") and branch.count("/") >= 2)
    )
    if not is_valid_prefix or git(repo, "check-ref-format", "refs/heads/" + branch).returncode:
        raise Retain("not_a_local_codex_task_branch")
    if not isinstance(tip, str) or not OID_RE.fullmatch(tip):
        raise Retain("full_accepted_commit_required")


def finish(repo, branch, tip, base_name, verify_remote=True, session_id="", force_lease=False):
    _validate_branch_and_tip(repo, branch, tip)
    ref = "refs/heads/" + branch
    exists = git(repo, "show-ref", "--exists", ref).returncode
    if exists == 2:
        return "already_absent"
    if exists != 0:
        raise Retain("local_ref_unreadable")
    base = inspect_candidate(repo, branch, tip, base_name, verify_remote=verify_remote)
    check_head_on_base(repo, base)
    if verify_remote:
        check_server(repo, base)
    else:
        check_base_worktree_offline_guards(repo, session_id=session_id, force_lease=force_lease)

    options = _prepare_hook_options(repo)
    expected = dict(
        repo=str(repo),
        branch=branch,
        tip=tip,
        targets={ref: tip},
        base_name=base_name,
        base=base,
        verify_remote=verify_remote,
    )
    env = dict(os.environ)
    env[EXPECTATION] = json.dumps(expected)
    result = git(repo, *options, "branch", "-d", "--", branch, env=env, timeout=None)
    exists = git(repo, "show-ref", "--exists", ref).returncode
    if exists == 2:
        return "deleted" if result.returncode == 0 else "absent_after_git_warning"
    if exists == 0:
        veto = re.search(r"^Task branch retained: ([a-z_]+)$", result.stderr, re.MULTILINE)
        if veto:
            raise Retain(veto.group(1))
        raise Retain("git_declined_or_branch_still_present")
    raise Retain("post_delete_state_unknown")


def finish_batch(repo, items, base_name, verify_remote=True, session_id="", force_lease=False):
    if not isinstance(items, list) or not items:
        raise Retain("invalid_batch_items")

    results = []
    present = []
    seen_names = set()
    for raw in items:
        if not isinstance(raw, dict):
            raise Retain("invalid_batch_entry")
        branch = raw.get("branch")
        tip = raw.get("tip")
        if not isinstance(branch, str) or not isinstance(tip, str):
            raise Retain("invalid_batch_entry")
        if branch in seen_names:
            results.append(dict(branch=branch, accepted_tip=tip, status="deferred", reason="duplicate_branch_in_batch"))
            continue
        seen_names.add(branch)
        try:
            _validate_branch_and_tip(repo, branch, tip)
        except Retain as exc:
            results.append(dict(branch=branch, accepted_tip=tip, status="deferred", reason=exc.reason))
            continue
        ref = "refs/heads/" + branch
        exists = git(repo, "show-ref", "--exists", ref).returncode
        if exists == 2:
            results.append(dict(branch=branch, accepted_tip=tip, status="already_absent"))
        elif exists != 0:
            results.append(dict(branch=branch, accepted_tip=tip, status="deferred", reason="local_ref_unreadable"))
        else:
            present.append((branch, tip))

    extra = {}
    if present:
        try:
            report = run_inspector(repo, [b for b, _ in present], base_name, verify_remote=verify_remote)
            base = report["base"]
            check_head_on_base(repo, base)
            if not verify_remote:
                check_base_worktree_offline_guards(repo, session_id=session_id, force_lease=force_lease)
        except Retain as exc:
            extra.update(exc.details)
            for branch, tip in present:
                entry = dict(branch=branch, accepted_tip=tip, status="deferred", reason=exc.reason)
                entry.update(exc.details)
                results.append(entry)
            present = []

    admitted = []
    if present:
        for branch, tip in present:
            try:
                evaluate_inspected_branch(repo, report, branch, tip)
                admitted.append((branch, tip))
            except Retain as exc:
                results.append(dict(branch=branch, accepted_tip=tip, status="deferred", reason=exc.reason))

    if admitted:
        try:
            if verify_remote:
                check_server(repo, base)
            options = _prepare_hook_options(repo)
        except Retain as exc:
            for branch, tip in admitted:
                results.append(dict(branch=branch, accepted_tip=tip, status="deferred", reason=exc.reason))
            admitted = []

    if admitted:
        targets = {"refs/heads/" + b: t for b, t in admitted}
        expected = dict(
            repo=str(repo),
            targets=targets,
            base_name=base_name,
            base=base,
            verify_remote=verify_remote,
        )
        env = dict(os.environ)
        env[EXPECTATION] = json.dumps(expected)
        result = git(repo, *options, "branch", "-d", "--", *[b for b, _ in admitted], env=env, timeout=None)
        veto = re.search(r"^Task branch retained: ([a-z_]+)$", result.stderr, re.MULTILINE)
        for branch, tip in admitted:
            ref = "refs/heads/" + branch
            exists = git(repo, "show-ref", "--exists", ref).returncode
            if exists == 2:
                status = "deleted" if result.returncode == 0 else "absent_after_git_warning"
                results.append(dict(branch=branch, accepted_tip=tip, status=status))
            elif exists == 0:
                reason = veto.group(1) if veto else "git_declined_or_branch_still_present"
                results.append(dict(branch=branch, accepted_tip=tip, status="deferred", reason=reason))
            else:
                results.append(dict(branch=branch, accepted_tip=tip, status="deferred", reason="post_delete_state_unknown"))

    deleted_count = sum(1 for r in results if r["status"] == "deleted")
    absent_count = sum(1 for r in results if r["status"] == "already_absent")
    deferred_count = sum(1 for r in results if r["status"] not in ("deleted", "already_absent"))
    if deferred_count == 0:
        overall = "completed"
    elif deleted_count > 0 or absent_count > 0:
        overall = "partial"
    else:
        overall = "deferred"

    payload = {
        "mode": "batch",
        "status": overall,
        "base": base_name,
        "summary": {
            "total": len(results),
            "deleted": deleted_count,
            "already_absent": absent_count,
            "deferred": deferred_count,
        },
        "results": results,
    }
    payload.update(extra)
    return payload


def main():
    os.environ.update(GIT_NO_REPLACE_OBJECTS="1", GIT_NO_LAZY_FETCH="1", GIT_TERMINAL_PROMPT="0")
    if len(sys.argv) == 3 and sys.argv[1] == "--reference-transaction":
        try:
            validate_transaction(sys.argv[2])
        except (Retain, KeyError, ValueError, OSError, subprocess.TimeoutExpired) as exc:
            print(f"Task branch retained: {exc}", file=sys.stderr)
            return 1
        return 0
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=Path.cwd())
    parser.add_argument("--branch", help="The completed task's exact local codex/ branch")
    parser.add_argument("--tip", help="Full head OID accepted for this task")
    parser.add_argument("--batch-json", help="Path to JSON list of {branch, tip} objects, or '-' for stdin")
    parser.add_argument("--base", required=True, help="Local branch tracking the published merge target (or canonical main/master with --local-only)")
    mode_group = parser.add_mutually_exclusive_group()
    mode_group.add_argument("--verify-remote", action="store_true", default=True,
                            help="Verify live remote server base via git ls-remote (default)")
    mode_group.add_argument("--local-only", action="store_true",
                            help="Offline local-only closure against canonical local base (checks clean base worktree & peer lease; skips git ls-remote)")
    parser.add_argument("--session-id", default="", help="Optional session identifier for WorktreeLease ownership check in --local-only mode")
    parser.add_argument("--force-lease", action="store_true", help="Override active peer WorktreeLease in --local-only mode")
    args = parser.parse_args()
    verify_remote = not args.local_only
    if args.batch_json:
        if args.branch or args.tip:
            parser.error("--batch-json cannot be combined with --branch or --tip")
    else:
        if not args.branch or not args.tip:
            parser.error("--branch and --tip are required unless --batch-json is provided")
    # The explicit checkout identifies the repository even in a shell inherited
    # from another repository's Git process. Keep the user's Git configuration.
    for key in ("GIT_DIR", "GIT_COMMON_DIR", "GIT_WORK_TREE", "GIT_NAMESPACE"):
        os.environ.pop(key, None)

    if args.batch_json:
        try:
            raw_text = sys.stdin.read() if args.batch_json == "-" else Path(args.batch_json).read_text(encoding="utf-8")
            items = json.loads(raw_text)
            payload = finish_batch(
                args.repo.resolve(),
                items,
                args.base,
                verify_remote=verify_remote,
                session_id=args.session_id,
                force_lease=args.force_lease,
            )
        except (Retain, KeyError, ValueError, OSError, subprocess.TimeoutExpired) as exc:
            err_payload = dict(mode="batch", status="deferred", base=args.base, reason=str(exc))
            if isinstance(exc, Retain):
                err_payload.update(exc.details)
            print(json.dumps(err_payload))
            return 1
        print(json.dumps(payload))
        return 0 if payload["status"] == "completed" else 1

    try:
        status = finish(
            args.repo.resolve(),
            args.branch,
            args.tip,
            args.base,
            verify_remote=verify_remote,
            session_id=args.session_id,
            force_lease=args.force_lease,
        )
    except Retain as exc:
        err_payload = dict(status="deferred", branch=args.branch, accepted_tip=args.tip, reason=exc.reason)
        err_payload.update(exc.details)
        print(json.dumps(err_payload))
        return 1
    except (KeyError, ValueError, OSError, subprocess.TimeoutExpired) as exc:
        print(json.dumps(dict(status="deferred", branch=args.branch, accepted_tip=args.tip, reason=str(exc))))
        return 1
    print(json.dumps(dict(status=status, branch=args.branch, accepted_tip=args.tip)))
    return 0 if status in ("deleted", "already_absent") else 1


if __name__ == "__main__":
    sys.exit(main())
