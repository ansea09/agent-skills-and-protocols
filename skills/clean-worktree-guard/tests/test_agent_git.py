#!/usr/bin/env python3
"""Unit and integration tests for the unified `agent-git` CLI orchestrator."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unicodedata
import unittest
from unittest.mock import patch
import venv

SCRIPTS_DIR = Path(__file__).resolve().parents[1] / "scripts"
AGENT_GIT = SCRIPTS_DIR / "agent-git"
sys.path.insert(0, str(SCRIPTS_DIR))
import agent_git_lib as lib  # noqa: E402


def _run(cmd: list[str], cwd: Path, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    merged = dict(os.environ)
    if env:
        merged.update(env)
    return subprocess.run(cmd, cwd=cwd, env=merged, capture_output=True, text=True, check=False)


def _init_repo(root: Path, name: str = "demo", branch: str = "main") -> Path:
    repo = root / name
    repo.mkdir(parents=True, exist_ok=True)
    for c in (
        ["git", "init", "-b", branch],
        ["git", "config", "user.email", "test@example.com"],
        ["git", "config", "user.name", "Test User"],
    ):
        subprocess.run(c, cwd=repo, check=True, capture_output=True, text=True)
    (repo / "README.md").write_text("initial\n", encoding="utf-8")
    subprocess.run(["git", "add", "README.md"], cwd=repo, check=True, capture_output=True, text=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo, check=True, capture_output=True, text=True)
    return repo


class AgentGitTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name).resolve()

    def _ag(self, repo: Path, *args: str, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
        return _run([sys.executable, "-B", str(AGENT_GIT), *args], cwd=repo, env=env)

    def _turn_repo(self, name: str) -> Path:
        repo = _init_repo(self.root, name)
        self.assertEqual(self._ag(repo, "start", "--slug", "own-turn").returncode, 0)
        return repo

    def _turn_record(self, repo: Path, path: str, content: bytes | None, *, stage=False) -> Path:
        # Build observations as the hook would, independent of the implementation's helpers.
        file = repo / path
        def observed():
            if not file.exists():
                return None
            return {"mode": "100644", "sha256": hashlib.sha256(file.read_bytes()).hexdigest()}
        before = observed()
        ls = _run(["git", "ls-files", "--stage", "--", path], repo).stdout.split()
        index_before = {"mode": ls[0], "oid": ls[1]} if ls else None
        parent = _run(["git", "rev-parse", "HEAD"], repo).stdout.strip()
        if content is None:
            file.unlink()
        else:
            file.write_bytes(content)
        if stage:
            subprocess.run(["git", "add", "--", path], cwd=repo, check=True)
        raw_index = subprocess.check_output(["git", "ls-files", "--stage", "-z"], cwd=repo)
        record = {"schema_version": 1, "turn_id": "turn-" + repo.name, "repo": str(repo),
                  "worktree": str(repo), "branch": _run(["git", "branch", "--show-current"], repo).stdout.strip(),
                  "head": parent, "index_sha256": hashlib.sha256(raw_index).hexdigest(),
                  "paths": [{"path": path, "index_before": index_before, "before": before, "after": observed()}]}
        dest = self.root / (repo.name + ".json")
        dest.write_text(json.dumps(record))
        return dest

    def _turn_commit(self, repo: Path, record: Path, *extra: str):
        return self._ag(repo, "commit", "--turn-state", str(record), "--summary", "-m", "finish the turn", *extra)

    def test_close_when_cli_is_inside_removed_worktree(self) -> None:
        repo = _init_repo(self.root)
        scripts = repo / "scripts"
        scripts.mkdir()
        for name in ("agent-git", "agent_git_lib.py"):
            shutil.copy2(SCRIPTS_DIR / name, scripts / name)
        (repo / ".gitignore").write_text("/.venv/\n", encoding="utf-8")
        self.assertEqual(_run(["git", "add", ".gitignore", "scripts"], repo).returncode, 0)
        self.assertEqual(_run(["git", "commit", "-m", "track the CLI"], repo).returncode, 0)
        tip = _run(["git", "rev-parse", "HEAD"], repo).stdout.strip()
        linked = self.root / "task worktree"
        branch = "agent/codex/close-from-linked"
        self.assertEqual(_run(["git", "worktree", "add", "-b", branch, str(linked)], repo).returncode, 0)
        env_dir = linked / ".venv"
        venv.EnvBuilder(with_pip=False).create(env_dir)
        python = env_dir / ("Scripts/python.exe" if os.name == "nt" else "bin/python")

        result = _run([str(python), "-IB", str(linked / "scripts/agent-git"), "close",
                       "--branch", branch, "--tip", tip], repo)

        self.assertFalse(linked.exists())
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(json.loads(result.stdout)["local_branch"]["status"], "deleted")
        self.assertEqual(_run(["git", "show-ref", "--exists", f"refs/heads/{branch}"], repo).returncode, 2)

    def test_close_vetoes_tip_change_between_preflight_and_transaction(self) -> None:
        repo = _init_repo(self.root)
        branch = "agent/codex/moved-before-delete"
        ref = f"refs/heads/{branch}"
        accepted = _run(["git", "rev-parse", "HEAD"], repo).stdout.strip()
        self.assertEqual(_run(["git", "branch", branch, accepted], repo).returncode, 0)
        self.assertEqual(_run(["git", "commit", "--allow-empty", "-m", "advance main"], repo).returncode, 0)
        newer = _run(["git", "rev-parse", "HEAD"], repo).stdout.strip()
        run_git = lib.run_git

        def move_before_delete(root: Path, *args: str, **kwargs):
            if args[-4:] == ("branch", "-d", "--", branch):
                moved = _run(["git", "update-ref", ref, newer, accepted], repo)
                self.assertEqual(moved.returncode, 0, moved.stderr)
            return run_git(root, *args, **kwargs)

        with patch.object(lib, "run_git", side_effect=move_before_delete):
            result = lib.delete_local_branch_guarded(repo, branch=branch, expected_tip=accepted, base_name="main")

        self.assertEqual(result["status"], "deferred", result)
        self.assertIn("tip changed under lock", result["stderr"])
        self.assertEqual(_run(["git", "rev-parse", "--verify", ref], repo).stdout.strip(), newer)

    def test_adopt_linked_worktree_commit_and_release(self) -> None:
        repo = _init_repo(self.root)
        source = _run(["git", "rev-parse", "HEAD"], repo).stdout.strip()
        linked = self.root / "client-worktree"
        self.assertEqual(_run(["git", "worktree", "add", "--detach", str(linked), source], repo).returncode, 0)
        branches = "refs/heads/agent/codex/client-task"
        args = ("start", "--slug", "client-task", "--agent", "codex",
                "--session-id", "client-session", "--adopt-worktree", source)
        self.assertEqual(self._ag(linked, *args, "--dry-run").returncode, 0)
        self.assertFalse(lib.lease_path(linked).exists())
        self.assertNotEqual(_run(["git", "show-ref", "--verify", "--quiet", branches], repo).returncode, 0)
        adopted = self._ag(linked, *args)
        self.assertEqual(adopted.returncode, 0, adopted.stderr)
        self.assertIn(f"START_WORK_REPO={linked}", adopted.stdout)
        self.assertIn(f"START_WORK_ADOPTED_FROM_SHA={source}", adopted.stdout)
        self.assertEqual(_run(["git", "rev-parse", "HEAD"], linked).stdout.strip(), source)
        self.assertEqual(_run(["git", "symbolic-ref", "HEAD"], linked).stdout.strip(), branches)
        lease = lib.read_lease(linked)
        self.assertEqual(lease["session_hash"], lib.current_session_hash("client-session"))
        self.assertEqual(lease["adopted_from_sha"], source)
        repeated = self._ag(linked, *args)
        self.assertIn("START_WORK_ACTION=existing_adopted_worktree", repeated.stdout)
        self.assertEqual(lib.read_lease(linked), lease)

        hooks_dir = lib.repo_git_dir(repo) / "hooks"
        hook = hooks_dir / "pre-commit"
        tool = os.fspath(AGENT_GIT)
        hook.write_text(
            "#!/bin/sh\n"
            '"$AGENT_GIT_TEST_BIN" check-staged || exit $?\n'
            'git rev-parse --show-toplevel > "$AGENT_GIT_TEST_HOOK_RECEIPT"\n',
            encoding="utf-8",
        )
        hook.chmod(0o755)
        receipt = self.root / "pre-commit-receipt"
        (linked / "README.md").write_text("change from the client\n", encoding="utf-8")
        result = self._ag(linked, "commit", "--agent", "codex", "-m", "client change", "--", "README.md",
                          env={"AGENT_GIT_TEST_BIN": tool, "AGENT_GIT_TEST_HOOK_RECEIPT": str(receipt)})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(receipt.read_text().strip(), str(linked))
        self.assertIn(lib.RUNTIME_TRAILERS["codex"], _run(["git", "log", "-1", "--format=%B"], linked).stdout)
        self.assertIn("existing_adopted_worktree", self._ag(linked, *args).stdout)
        tip = _run(["git", "rev-parse", "HEAD"], linked).stdout.strip()
        close = ("close", "--branch", "agent/codex/client-task", "--tip", tip, "--session-id", "client-session")
        early = self._ag(repo, *close, "--release-adopted-worktree")
        self.assertIn("adopted_tip_not_integrated", early.stdout)
        self.assertTrue(linked.is_dir())
        self.assertEqual(_run(["git", "merge", "--ff-only", tip], repo).returncode, 0)
        self.assertIn("adopted_worktree_release_required_from_holder", self._ag(repo, *close).stdout)
        self.assertTrue(linked.is_dir())
        released = self._ag(repo, *close, "--release-adopted-worktree")
        self.assertEqual(released.returncode, 0, released.stderr)
        self.assertFalse(linked.exists())
        self.assertNotEqual(_run(["git", "show-ref", "--verify", "--quiet", branches], repo).returncode, 0)

    def test_adoption_leaves_other_work_and_uncertain_state_in_place(self) -> None:
        repo = _init_repo(self.root)
        source = _run(["git", "rev-parse", "HEAD"], repo).stdout.strip()
        linked = self.root / "client-worktree"
        occupied = self.root / "other-worktree"
        self.assertEqual(_run(["git", "worktree", "add", "--detach", str(linked), source], repo).returncode, 0)
        self.assertEqual(_run(["git", "worktree", "add", "-b", "agent/codex/occupied", str(occupied)], repo).returncode, 0)
        def start(tree=linked, slug="client-task", sha=source):
            return self._ag(tree, "start", "--slug", slug, "--agent", "codex",
                            "--session-id", "client-session", "--adopt-worktree", sha)
        self.assertIn("not_an_existing_linked_worktree", start(repo).stdout)
        self.assertIn("expected_full_source_sha", start(sha=source[:12]).stdout)
        self.assertIn("source_sha_mismatch", start(sha="a" * len(source)).stdout)
        self.assertIn("target_used_by_other_worktree", start(slug="occupied").stdout)
        self.assertEqual(_run(["git", "rev-parse", "HEAD"], occupied).stdout.strip(), source)
        path = linked / "README.md"
        path.write_text("uncommitted client work\n")
        self.assertIn("dirty_or_busy_worktree", start().stdout)
        self.assertEqual(path.read_text(), "uncommitted client work\n")
        path.write_text("initial\n")
        fcntl = __import__("fcntl")
        with lib.lease_path(linked).with_name(".agent-lease.lock").open("ab") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            self.assertIn("worktree_lease_busy", start().stdout)
        lib.write_lease(linked, runtime="codex", session_hash=lib.current_session_hash("peer"),
                        task_slug="peer", branch="agent/codex/occupied", base_sha=source)
        previous = lib.lease_path(linked).read_bytes()
        self.assertIn("active_peer_lease", start().stdout)
        self.assertEqual(lib.lease_path(linked).read_bytes(), previous)
        self.assertNotEqual(_run(["git", "symbolic-ref", "HEAD"], linked).returncode, 0)
        self.assertNotEqual(_run(["git", "show-ref", "--verify", "--quiet", "refs/heads/agent/codex/client-task"], repo).returncode, 0)

    def test_turn_new_or_prepared_path_preserves_foreign_index_and_is_idempotent(self) -> None:
        for prepared in (False, True):
            with self.subTest(prepared=prepared):
                repo = self._turn_repo("prepared-" + str(prepared).lower())
                foreign = repo / "foreign.txt"
                foreign.write_text("staged")
                subprocess.run(["git", "add", "--", "foreign.txt"], cwd=repo, check=True)
                foreign.write_text("another unstaged edit")
                record = self._turn_record(repo, "new [1].bin", b"\x00\xff\r\n", stage=prepared)
                first = self._turn_commit(repo, record)
                self.assertEqual(first.returncode, 0, first.stderr)
                head = _run(["git", "rev-parse", "HEAD"], repo).stdout.strip()
                self.assertIn("TURN_COMMIT_SHA=" + head, first.stdout)
                self.assertIn("Co-Authored-By:", _run(["git", "log", "-1", "--format=%B"], repo).stdout)
                self.assertEqual(_run(["git", "diff", "--name-only", "HEAD^", "HEAD"], repo).stdout, "new [1].bin\n")
                self.assertEqual(subprocess.check_output(["git", "show", "HEAD:new [1].bin"], cwd=repo), b"\x00\xff\r\n")
                self.assertEqual(_run(["git", "diff", "--cached", "--name-only"], repo).stdout, "foreign.txt\n")
                self.assertEqual(_run(["git", "show", ":foreign.txt"], repo).stdout, "staged")
                self.assertEqual(foreign.read_text(), "another unstaged edit")
                replay = self._turn_commit(repo, record)
                self.assertEqual(replay.returncode, 0, replay.stderr)
                self.assertIn(head, replay.stdout)
                self.assertEqual(_run(["git", "rev-list", "--count", "HEAD"], repo).stdout.strip(), "2")

    def test_turn_refuses_without_changing_head_index_or_working_files(self) -> None:
        for case in ("partially-staged", "index-changed", "working-changed", "head-changed", "rejected-hook", "hook-edit", "unrelated-base"):
            with self.subTest(case=case):
                repo = self._turn_repo(case)
                own = repo / "README.md"
                if case == "partially-staged":
                    own.write_bytes(b"foreign staging")
                    subprocess.run(["git", "add", "--", own.name], cwd=repo, check=True)
                    own.write_bytes(b"foreign working change")
                if case == "unrelated-base":
                    subprocess.run(["git", "switch", "main"], cwd=repo, check=True, capture_output=True)
                record = self._turn_record(repo, own.name, b"own expected\n")
                if case == "head-changed":
                    subprocess.run(["git", "commit", "--allow-empty", "-qm", "another commit"], cwd=repo, check=True)
                if case == "working-changed":
                    own.write_bytes(b"concurrent change")
                if case == "index-changed":
                    foreign = repo / "foreign.txt"
                    foreign.write_bytes(b"concurrent staging")
                    subprocess.run(["git", "add", "--", foreign.name], cwd=repo, check=True)
                if case in ("hook-edit", "rejected-hook"):
                    hook = repo / ".git/hooks/pre-commit"
                    hook.write_text("#!/bin/sh\n" + ("printf 'late edit' > README.md\n" if case == "hook-edit" else "exit 1\n"))
                    hook.chmod(0o755)
                head = _run(["git", "rev-parse", "HEAD"], repo).stdout
                index = (repo / ".git/index").read_bytes()
                work = own.read_bytes()
                result = self._turn_commit(repo, record, "--allow-main")
                self.assertNotEqual(result.returncode, 0, result.stdout)
                self.assertNotIn("TURN_COMMIT_SHA=", result.stdout)
                self.assertNotIn("открытые PR", result.stdout)
                self.assertEqual(_run(["git", "rev-parse", "HEAD"], repo).stdout, head)
                self.assertEqual((repo / ".git/index").read_bytes(), index)
                self.assertEqual(own.read_bytes(), b"late edit" if case == "hook-edit" else work)
                self.assertFalse((repo / ".git/index.lock").exists())

    def test_turn_deletion_and_summary_ancestry_outcomes(self) -> None:
        repo = self._turn_repo("summary-turn")
        self.assertIsNone(json.loads(self._ag(repo, "summary", "--json").stdout)["close_hint"])
        record = self._turn_record(repo, "README.md", None)
        result = self._turn_commit(repo, record)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse((repo / "README.md").exists())
        self.assertEqual(_run(["git", "ls-tree", "--name-only", "HEAD"], repo).stdout, "")
        info = json.loads(self._ag(repo, "summary", "--json").stdout)
        lines = self._ag(repo, "summary").stdout.splitlines()
        self.assertEqual(lines, [info["summary_line"], info["close_hint"]])
        for name in (str(repo), "agent/codex/own-turn", "main"):
            self.assertIn(name, lines[1])
        original = lib.run_git
        def broken(root, *args, **kw):
            if args[:2] == ("merge-base", "--is-ancestor"):
                return subprocess.CompletedProcess(args, 128, "", "unreadable")
            return original(root, *args, **kw)
        with patch.object(lib, "run_git", side_effect=broken):
            unknown = lib.format_git_summary(repo)
            self.assertIsNone(unknown["close_hint"])
            self.assertIn("не удалось", unknown["merged_status"])
        for branch in ("main", "unmanaged"):
            subprocess.run(["git", "switch", *(["-c"] if branch == "unmanaged" else []), branch], cwd=repo, check=True, capture_output=True)
            self.assertIsNone(json.loads(self._ag(repo, "summary", "--json").stdout)["close_hint"])
        with patch.object(lib, "detect_base_branch", side_effect=RuntimeError("unknown")):
            self.assertIsNone(lib.format_git_summary(repo)["close_hint"])

    def test_faceted_start_lease_commit_summary_and_local_close(self) -> None:
        repo = _init_repo(self.root, "local-repo")
        res = self._ag(repo, "start", "--slug", "My Feature", "--agent", "antigravity", "--session-id", "sess-A")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("START_WORK_STATUS=ready", res.stdout)
        self.assertIn("START_WORK_BRANCH=agent/antigravity/my-feature", res.stdout)

        lease = lib.read_lease(repo)
        self.assertIsNotNone(lease)
        self.assertEqual(lease["agent_runtime"], "antigravity")
        self.assertEqual(lib.classify_lease(lease, session_hash=lib.current_session_hash("sess-A")), "current_session")
        self.assertEqual(lib.classify_lease(lease, session_hash=lib.current_session_hash("sess-B")), "active_peer")

        # Stage and commit via agent-git commit (auto trailer)
        (repo / "note.txt").write_text("hello\n", encoding="utf-8")
        c_res = self._ag(repo, "commit", "-m", "feat: add note", "--agent", "antigravity", "--", "note.txt")
        self.assertEqual(c_res.returncode, 0, c_res.stderr)
        log = _run(["git", "log", "-1", "--pretty=%B"], cwd=repo).stdout
        self.assertIn("Co-Authored-By: Antigravity <noreply@google.com>", log)

        # Summary output
        s_res = self._ag(repo, "summary")
        self.assertEqual(s_res.returncode, 0, s_res.stderr)
        self.assertIn("agent/antigravity/my-feature", s_res.stdout)
        self.assertIn("нет remote", s_res.stdout)

        # Merge into main locally, then close via agent-git close (local-only repo supported!)
        tip = _run(["git", "rev-parse", "HEAD"], cwd=repo).stdout.strip()
        subprocess.run(["git", "switch", "main"], cwd=repo, check=True, capture_output=True)
        subprocess.run(["git", "merge", "--ff-only", "agent/antigravity/my-feature"], cwd=repo, check=True, capture_output=True)

        cls = self._ag(
            repo, "close", "--branch", "agent/antigravity/my-feature", "--tip", tip, "--base", "main", "--session-id", "sess-A",
        )
        self.assertEqual(cls.returncode, 0, cls.stdout + cls.stderr)
        payload = json.loads(cls.stdout)
        self.assertEqual(payload["local_branch"]["status"], "deleted")
        self.assertEqual(payload["local_branch"]["mode"], "ancestor")
        self.assertTrue(payload["lease_cleared"])
        self.assertFalse(lib.lease_path(repo).exists())

    def test_clean_tree_active_peer_lease_blocks_start_and_doctor_detects_zombie(self) -> None:
        repo = _init_repo(self.root, "lease-mutex-repo")
        res_a = self._ag(repo, "start", "--slug", "task-a", "--agent", "antigravity", "--session-id", "sess-A")
        self.assertEqual(res_a.returncode, 0, res_a.stderr)
        lease_before = lib.read_lease(repo)
        self.assertIsNotNone(lease_before)

        # Clean worktree, Session B tries to start without --isolated -> must be blocked and NOT overwrite lease
        res_b = self._ag(repo, "start", "--slug", "task-b", "--agent", "codex", "--session-id", "sess-B")
        self.assertEqual(res_b.returncode, 1)
        self.assertIn("START_WORK_STATUS=blocked", res_b.stdout)
        self.assertIn("START_WORK_REASON=active_peer_lease", res_b.stdout)
        self.assertIn("ЗАПУСТИ agent-git start --isolated --slug task-b", res_b.stdout)
        self.assertEqual(lib.read_lease(repo), lease_before)

        # Session B with --isolated succeeds without touching main worktree lease
        res_b_iso = self._ag(repo, "start", "--slug", "task-b", "--agent", "codex", "--isolated", "--session-id", "sess-B")
        self.assertEqual(res_b_iso.returncode, 0, res_b_iso.stderr)
        self.assertEqual(lib.read_lease(repo), lease_before)

        # Session A merges into main and closes -> .git/agent-lease.json must be removed
        tip_a = _run(["git", "rev-parse", "HEAD"], cwd=repo).stdout.strip()
        subprocess.run(["git", "switch", "main"], cwd=repo, check=True, capture_output=True)
        subprocess.run(["git", "merge", "--ff-only", "agent/antigravity/task-a"], cwd=repo, check=True, capture_output=True)
        cls_a = self._ag(repo, "close", "--branch", "agent/antigravity/task-a", "--tip", tip_a, "--base", "main", "--session-id", "sess-A")
        self.assertEqual(cls_a.returncode, 0, cls_a.stdout + cls_a.stderr)
        self.assertFalse(lib.lease_path(repo).exists())

        # Simulate zombie lease (branch does not exist) -> doctor must flag fail
        lib.write_lease(
            repo,
            runtime="antigravity",
            session_hash=lib.current_session_hash("sess-old"),
            task_slug="ghost",
            branch="agent/antigravity/ghost-deleted",
            base_sha=tip_a,
        )
        doc = self._ag(repo, "doctor", "--json", "--repo", str(repo))
        data = json.loads(doc.stdout)
        by_name = {c["check"]: c for c in data["checks"]}
        self.assertEqual(by_name["worktree_leases"]["status"], "fail")
        self.assertIn("ghost-deleted", by_name["worktree_leases"]["detail"])

    def test_staged_hygiene_blocks_ds_store_and_host_path(self) -> None:
        repo = _init_repo(self.root, "hygiene-repo")
        self.assertEqual(self._ag(repo, "start", "--slug", "hyg", "--agent", "codex").returncode, 0)

        (repo / "docs").mkdir()
        synthetic_host_path = "/" + "Users/" + "alice/secret.md"
        (repo / "docs" / "guide.md").write_text(f"bad path: {synthetic_host_path}\n", encoding="utf-8")
        subprocess.run(["git", "add", "docs/guide.md"], cwd=repo, check=True)

        # Private local-only repo (no remote, publicRepo unset) allows host paths
        self.assertTrue(lib.repo_allows_host_paths(repo))
        self.assertEqual(self._ag(repo, "check-staged").returncode, 0)

        # Marking repo as public (codex.guard.publicRepo=true) blocks host paths even without remote
        subprocess.run(["git", "config", "codex.guard.publicRepo", "true"], cwd=repo, check=True)
        self.assertFalse(lib.repo_allows_host_paths(repo))
        chk = self._ag(repo, "check-staged")
        self.assertEqual(chk.returncode, 1)
        self.assertIn("Local absolute host path", chk.stderr)

        # Explicit harness.guard.allowHostPaths=true overrides and permits host paths
        subprocess.run(["git", "config", "harness.guard.allowHostPaths", "true"], cwd=repo, check=True)
        self.assertTrue(lib.repo_allows_host_paths(repo))
        self.assertEqual(self._ag(repo, "check-staged").returncode, 0)

        # Portable path passes in public mode too
        subprocess.run(["git", "config", "--unset", "harness.guard.allowHostPaths"], cwd=repo, check=True)
        (repo / "docs" / "guide.md").write_text("portable path: $HOME/guide.md\n", encoding="utf-8")
        subprocess.run(["git", "add", "docs/guide.md"], cwd=repo, check=True)
        self.assertEqual(self._ag(repo, "check-staged").returncode, 0)

    def test_doctor_install_hooks_single_and_workspace(self) -> None:
        ws = self.root / "fake-ws"
        r1 = _init_repo(ws / "projects", "proj-a")
        r2 = _init_repo(ws / "docs" / "private", "retrospectives")
        hooks_src = self.root / "hook-templates"
        hooks_src.mkdir()
        (hooks_src / "pre-commit.sample").write_text("#!/usr/bin/env bash\n# agent-git check-staged\nexit 0\n", encoding="utf-8")
        (hooks_src / "pre-push.sample").write_text("#!/usr/bin/env bash\n# agent-git check-staged\nexit 0\n", encoding="utf-8")

        res = self._ag(
            r1,
            "doctor",
            "--workspace",
            str(ws),
            "--install-hooks",
            "--hooks-source",
            str(hooks_src),
            "--json",
        )
        data = json.loads(res.stdout)
        by_name = {c["check"]: c for c in data["checks"]}
        for r in (r1, r2):
            self.assertEqual(by_name[f"{r.name}:install_hooks"]["status"], "pass")
            self.assertEqual(by_name[f"{r.name}:repo_pre_commit_sandbox"]["status"], "pass")
            self.assertEqual(by_name[f"{r.name}:repo_pre_push_hook"]["status"], "pass")
            self.assertTrue(os.access(r / ".git" / "hooks" / "pre-commit", os.X_OK))
            self.assertTrue(os.access(r / ".git" / "hooks" / "pre-push", os.X_OK))

    def test_isolated_worktree_symlink_block_and_squash_close(self) -> None:
        repo = _init_repo(self.root, "wt-repo")
        res = self._ag(repo, "start", "--slug", "iso-task", "--agent", "claude", "--isolated", "--session-id", "s1")
        self.assertEqual(res.returncode, 0, res.stderr)
        wt_path = repo.parent / "wt-repo-worktrees" / "iso-task"
        self.assertTrue(wt_path.is_dir())

        (wt_path / "feature.txt").write_text("v1\n", encoding="utf-8")
        c_res = self._ag(wt_path, "commit", "-m", "feat: iso", "--agent", "claude", "--", "feature.txt")
        self.assertEqual(c_res.returncode, 0, c_res.stderr)
        tip = _run(["git", "rev-parse", "HEAD"], cwd=wt_path).stdout.strip()

        # Simulate squash-merge onto main
        subprocess.run(["git", "merge", "--squash", "agent/claude/iso-task"], cwd=repo, check=True, capture_output=True)
        subprocess.run(["git", "commit", "-m", "feat: iso (squashed)"], cwd=repo, check=True, capture_output=True)

        # Incoming symlink must block worktree removal
        fake_bin = self.root / "fake-bin"
        fake_bin.mkdir()
        (fake_bin / "tool").symlink_to(wt_path / "feature.txt")
        sym = lib.find_incoming_symlinks(wt_path, scan_roots=[fake_bin])
        self.assertEqual(len(sym["hits"]), 1)

        # Without --accept-squash, close defers local branch deletion; with --accept-squash it succeeds
        cls_ok = self._ag(
            repo, "close", "--branch", "agent/claude/iso-task", "--tip", tip, "--base", "main",
            "--accept-squash", "--session-id", "s1",
        )
        self.assertEqual(cls_ok.returncode, 0, cls_ok.stdout + cls_ok.stderr)
        data = json.loads(cls_ok.stdout)
        self.assertEqual(data["local_branch"]["status"], "deleted")
        self.assertEqual(data["local_branch"]["mode"], "squash_verified")
        self.assertFalse(wt_path.exists())

    def test_expired_lease_classified_as_orphaned(self) -> None:
        past = (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat()
        lease = {"session_hash": "other", "expires_at": past}
        self.assertEqual(lib.classify_lease(lease, session_hash="mine"), "orphaned_expired")

    def test_resolve_gh_binary_fallback_and_summary_pr_statuses(self) -> None:
        repo = _init_repo(self.root, "gh-repo")
        fake_bin_dir = self.root / "homebrew-bin"
        fake_bin_dir.mkdir()
        fake_gh = fake_bin_dir / "gh"
        fake_gh.write_text(
            "#!/bin/sh\n"
            'echo \'[{"number": 42, "headRefName": "agent/antigravity/demo"}]\'\n',
            encoding="utf-8",
        )
        fake_gh.chmod(0o755)

        non_exec = self.root / "non-exec-gh"
        non_exec.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        non_exec.chmod(0o644)

        with patch("agent_git_lib.shutil.which", return_value=None):
            self.assertIsNone(lib.resolve_gh_binary(candidates=(str(non_exec), str(self.root / "missing"))))
            self.assertEqual(
                lib.resolve_gh_binary(candidates=(str(non_exec), str(fake_gh))),
                str(fake_gh),
            )
            fake_home = self.root / "fake-home"
            local_gh = fake_home / ".local" / "bin" / "gh"
            local_gh.parent.mkdir(parents=True)
            local_gh.write_text("#!/bin/sh\necho '[]'\n", encoding="utf-8")
            local_gh.chmod(0o755)
            with patch.dict(os.environ, {"HOME": str(fake_home)}):
                self.assertEqual(
                    lib.resolve_gh_binary(candidates=("~/.local/bin/gh", str(self.root / "missing"))),
                    str(local_gh),
                )
            with patch.object(lib, "GH_FALLBACK_CANDIDATES", (str(fake_gh),)):
                summary = lib.format_git_summary(repo, check_prs=True)
                self.assertEqual(summary["pr_status"], "#42 (agent/antigravity/demo)")

            # Missing gh reports `gh недоступен`
            with patch.object(lib, "GH_FALLBACK_CANDIDATES", (str(self.root / "missing"),)):
                summary_missing = lib.format_git_summary(repo, check_prs=True)
                self.assertEqual(summary_missing["pr_status"], "gh недоступен")

            # Closed network error from gh also reports `gh недоступен`
            offline_gh = fake_bin_dir / "gh-offline"
            offline_gh.write_text(
                "#!/bin/sh\n"
                "echo 'error connecting to api.github.com' >&2\n"
                "exit 1\n",
                encoding="utf-8",
            )
            offline_gh.chmod(0o755)
            with patch.object(lib, "GH_FALLBACK_CANDIDATES", (str(offline_gh),)):
                summary_offline = lib.format_git_summary(repo, check_prs=True)
                self.assertEqual(summary_offline["pr_status"], "gh недоступен")

        # Default check_prs=False preserves `не проверялось`
        self.assertEqual(lib.format_git_summary(repo, check_prs=False)["pr_status"], "не проверялось")

    def test_doctor_checks_layer2_frontmatter(self) -> None:
        fake_home = self.root / "doctor-home"
        rules_dir = fake_home / ".gemini" / "config" / "plugins" / "codex-settings" / "rules"
        rules_dir.mkdir(parents=True)
        (rules_dir / "codex.md").write_text("---\ntrigger: always_on\n---\n# ok\n", encoding="utf-8")
        (rules_dir / "git.md").write_text("# missing frontmatter\n", encoding="utf-8")

        env = os.environ.copy()
        env["HOME"] = str(fake_home)
        r = subprocess.run(
            [sys.executable, "-B", str(AGENT_GIT), "doctor", "--json", "--repo", str(self.root)],
            capture_output=True,
            text=True,
            env=env,
            check=False,
        )
        self.assertEqual(r.returncode, 1, msg=r.stdout + r.stderr)
        data = json.loads(r.stdout)
        by_name = {c["check"]: c for c in data["checks"]}
        self.assertEqual(by_name["layer2_frontmatter:codex.md"]["status"], "pass")
        self.assertEqual(by_name["layer2_frontmatter:git.md"]["status"], "fail")

        # Fix git.md frontmatter -> pass
        (rules_dir / "git.md").write_text("---\ntrigger: always_on\n---\n# fixed\n", encoding="utf-8")
        r2 = subprocess.run(
            [sys.executable, "-B", str(AGENT_GIT), "doctor", "--json", "--repo", str(self.root)],
            capture_output=True,
            text=True,
            env=env,
            check=False,
        )
        data2 = json.loads(r2.stdout)
        by_name2 = {c["check"]: c for c in data2["checks"]}
        self.assertEqual(by_name2["layer2_frontmatter:git.md"]["status"], "pass")

    def test_nc6_filename_hygiene_blocks_bad_names_and_warns_on_dates(self) -> None:
        # 1. Direct unit coverage for NFC/NFD, forbidden chars, invisible spaces, double/ext spaces, soft warnings
        for valid_rel in (
            "docs/2026-12-06 — Предложения по CJM и веб-архитектуре MCP.md",
            "docs/Концепция MCP-сервера AI Operations Manager.md",
            "docs/2026-12-06 — Настройка .rgignore.md",
            "skills/clean-worktree-guard/scripts/agent_git_lib.py",
        ):
            errs, warns = lib.check_filename_hygiene(valid_rel)
            self.assertEqual(errs, [], msg=valid_rel)
            self.assertEqual(warns, [], msg=valid_rel)

        nfd_rel = unicodedata.normalize("NFD", "docs/2026-12-06 — Сценарий и ёжик.md")
        errs_nfd, _ = lib.check_filename_hygiene(nfd_rel)
        self.assertEqual(len(errs_nfd), 1)
        self.assertIn("Non-NFC filename staged", errs_nfd[0])
        self.assertIn("unicodedata.normalize('NFC', path)", errs_nfd[0])

        for bad_rel, expected_substr in (
            ("docs/4: Структура команды.md", "':'"),
            ("docs/Яндекс\u00a0Браузер.md", "U+00A0"),
            ("docs/Скрытый\u200bпробел.md", "U+200B"),
            ('docs/"Кавычки".md', "'\"'"),
            ("docs/Anna's note.md", '"\'"'),
            ("docs/«Кавычки».md", "'«'"),
            ("docs/Вопрос?.md", "'?'"),
            ("docs/Звёздочка*.md", "'*'"),
            ("docs/Пайп|файл.md", "'|'"),
            ("docs/Углы<тег>.md", "'<'"),
            ("docs/Решётка#1.md", "'#'"),
            ("docs/Доля 100%.md", "'%'"),
            ("docs/Обратный\\слэш.md", "'\\\\'"),
            ("docs/Двойной  пробел.md", "Double space"),
            ("docs/Пробел перед точкой .md", "Space before file extension"),
        ):
            errs, _ = lib.check_filename_hygiene(bad_rel)
            self.assertTrue(errs, msg=f"expected block for {bad_rel!r}")
            self.assertTrue(
                any(expected_substr in e for e in errs),
                msg=f"expected {expected_substr!r} in {errs} for {bad_rel!r}",
            )

        for warn_rel in (
            "docs/reviews/cjm-proposals-2026-12-06.md",
            "50-publication-output/21.08.26 Сценарий.md",
            "20-client-work/antria/Описание от 02.09.2026.md",
        ):
            # In private repos (default check_public=False, status='A'), NC-6-E1 blocks bad dates
            errs_e1, _ = lib.check_filename_hygiene(warn_rel)
            self.assertTrue(errs_e1, msg=f"expected NC-6-E1 block for {warn_rel}")
            self.assertTrue(any("NC-6-E1 date placement violation" in e for e in errs_e1), msg=errs_e1)

            # In public repos (check_public=True), soft warning is emitted instead of hard block
            errs_pub, warns_pub = lib.check_filename_hygiene(warn_rel, check_public=True)
            self.assertEqual(errs_pub, [], msg=warn_rel)
            self.assertEqual(len(warns_pub), 1, msg=warn_rel)
            self.assertIn("NC-6 date placement warning", warns_pub[0])

        # Outside soft-gate zones and in exempt prefixes (tests/), trailing date produces neither error nor warning
        errs_other, warns_other = lib.check_filename_hygiene("tests/fixture-2026-12-06.md")
        self.assertEqual(errs_other, [])
        self.assertEqual(warns_other, [])

        # 2. End-to-end Git index integration (A, R, M statuses, NFD index entry, soft warning exit 0)
        repo = _init_repo(self.root, "nc6-repo")
        subprocess.run(["git", "config", "core.precomposeunicode", "false"], cwd=repo, check=True)
        subprocess.run(["git", "config", "core.quotepath", "false"], cwd=repo, check=True)
        self.assertEqual(self._ag(repo, "start", "--slug", "nc6-test", "--agent", "antigravity").returncode, 0)

        (repo / "docs").mkdir()
        good_doc = repo / "docs" / "2026-12-06 — Архитектура хранения и именования.md"
        good_doc.write_text("# Архитектура\n", encoding="utf-8")
        subprocess.run(["git", "add", "--", str(good_doc.relative_to(repo))], cwd=repo, check=True)
        chk_good = self._ag(repo, "check-staged", "--json")
        self.assertEqual(chk_good.returncode, 0, chk_good.stderr)
        good_payload = json.loads(chk_good.stdout)
        self.assertTrue(good_payload["ok"])
        self.assertEqual(good_payload["warnings"], [])
        self.assertEqual(
            self._ag(repo, "commit", "-m", "docs: add canonical nc6 doc", "--agent", "antigravity").returncode,
            0,
        )

        # Staged NFD blob inserted directly into Git index (`git update-index --cacheinfo`) must block
        blob_oid = _run(["git", "hash-object", "-w", str(good_doc)], cwd=repo).stdout.strip()
        nfd_index_path = unicodedata.normalize("NFD", "docs/2026-12-06 — Сценарий.md")
        subprocess.run(
            ["git", "update-index", "--add", "--cacheinfo", f"100644,{blob_oid},{nfd_index_path}"],
            cwd=repo,
            check=True,
        )
        chk_nfd = self._ag(repo, "check-staged")
        self.assertEqual(chk_nfd.returncode, 1)
        self.assertIn("Non-NFC filename staged", chk_nfd.stderr)
        subprocess.run(["git", "reset", "-q", "HEAD"], cwd=repo, check=True)

        # Rename (`R`) into a filename with `U+00A0` must block
        bad_nbsp = repo / "docs" / "2026-12-06 — Яндекс\u00a0Браузер.md"
        subprocess.run(
            ["git", "mv", str(good_doc.relative_to(repo)), str(bad_nbsp.relative_to(repo))],
            cwd=repo,
            check=True,
        )
        chk_rename = self._ag(repo, "check-staged")
        self.assertEqual(chk_rename.returncode, 1)
        self.assertIn("U+00A0", chk_rename.stderr)
        subprocess.run(
            ["git", "mv", str(bad_nbsp.relative_to(repo)), str(good_doc.relative_to(repo))],
            cwd=repo,
            check=True,
        )

        # Tail date in `docs/` in private repo is BLOCKED by NC-6-E1 on Added (`A`)
        tail_doc = repo / "docs" / "legacy-slug-2026-12-06.md"
        tail_doc.write_text("# Legacy\n", encoding="utf-8")
        subprocess.run(["git", "add", "--", "docs/legacy-slug-2026-12-06.md"], cwd=repo, check=True)
        chk_block = self._ag(repo, "check-staged")
        self.assertEqual(chk_block.returncode, 1, chk_block.stdout + chk_block.stderr)
        self.assertIn("NC-6-E1 date placement violation", chk_block.stderr)

        # Commit legacy file via --skip-check to simulate an already-tracked file, then modify (`M`)
        c_legacy = self._ag(repo, "commit", "--skip-check", "-m", "docs: seed legacy slug", "--agent", "antigravity")
        self.assertEqual(c_legacy.returncode, 0, c_legacy.stderr)

        # Modifying (`M`) an already-tracked file NEVER triggers NC-6-E1 block or warning
        tail_doc.write_text("# Legacy updated на русском языке для проверки статуса M\n", encoding="utf-8")
        subprocess.run(["git", "add", "--", "docs/legacy-slug-2026-12-06.md"], cwd=repo, check=True)
        chk_mod = self._ag(repo, "check-staged", "--json")
        self.assertEqual(chk_mod.returncode, 0, chk_mod.stdout + chk_mod.stderr)
        self.assertEqual(json.loads(chk_mod.stdout)["errors"], [])
        self.assertEqual(json.loads(chk_mod.stdout)["warnings"], [])

    def test_nc6_e1_russian_slugs_translit_exemptions_bypass_and_binary(self) -> None:
        repo = _init_repo(self.root, "nc6-e1-private")
        self.assertEqual(self._ag(repo, "start", "--slug", "nc6-e1", "--agent", "antigravity").returncode, 0)
        ru_body = "# Тестовый документ\n\nЭтот документ написан на русском языке для проверки привратника.\n"

        # 1. Russian doc with Latin kebab-case slug -> BLOCK
        (repo / "docs").mkdir()
        f1 = repo / "docs" / "2026-12-07-test-slug.md"
        f1.write_text(ru_body, encoding="utf-8")
        subprocess.run(["git", "add", "--", "docs/2026-12-07-test-slug.md"], cwd=repo, check=True)
        r1 = self._ag(repo, "check-staged")
        self.assertEqual(r1.returncode, 1)
        self.assertIn("NC-6-E1 filename language violation", r1.stderr)

        # Bypass via --allow-ascii-name -> PASS
        self.assertEqual(self._ag(repo, "check-staged", "--allow-ascii-name").returncode, 0)
        # Bypass via AGENT_GIT_ALLOW_ASCII_NAME=1 -> PASS
        self.assertEqual(
            self._ag(repo, "check-staged", env={"AGENT_GIT_ALLOW_ASCII_NAME": "1"}).returncode,
            0,
        )
        subprocess.run(["git", "reset", "-q", "HEAD"], cwd=repo, check=True)
        f1.unlink()

        # 2. Russian doc with translit name -> BLOCK
        f2 = repo / "docs" / "otchet-test.md"
        f2.write_text(ru_body, encoding="utf-8")
        subprocess.run(["git", "add", "--", "docs/otchet-test.md"], cwd=repo, check=True)
        r2 = self._ag(repo, "check-staged")
        self.assertEqual(r2.returncode, 1)
        self.assertIn("NC-6-E1", r2.stderr)
        subprocess.run(["git", "reset", "-q", "HEAD"], cwd=repo, check=True)
        f2.unlink()

        # 3. Canonical Cyrillic doc -> PASS
        f3 = repo / "docs" / "2026-12-07 — Тестовый отчёт.md"
        f3.write_text(ru_body, encoding="utf-8")
        subprocess.run(["git", "add", "--", "docs/2026-12-07 — Тестовый отчёт.md"], cwd=repo, check=True)
        r3 = self._ag(repo, "check-staged")
        self.assertEqual(r3.returncode, 0, r3.stderr)
        subprocess.run(["git", "reset", "-q", "HEAD"], cwd=repo, check=True)
        f3.unlink()

        # 4. English .md in exempt prefixes (corpus/en/, skills/) and reserved names -> PASS
        for rel in (
            "corpus/en/2026-12-07-english-guide.md",
            "skills/demo-skill/otchet-helper.md",
            "docs/FINANCE-DPF-0.3.md",
            "docs/AGENTS.md",
        ):
            target = repo / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text("# English Guide\n\nThis is purely English documentation.\n", encoding="utf-8")
            subprocess.run(["git", "add", "--", rel], cwd=repo, check=True)
        r4 = self._ag(repo, "check-staged")
        self.assertEqual(r4.returncode, 0, r4.stderr)
        subprocess.run(["git", "reset", "-q", "HEAD"], cwd=repo, check=True)

        # 5. Binary document in docs/reviews/ without Cyrillic -> BLOCK; with Cyrillic -> PASS
        (repo / "docs" / "reviews").mkdir(parents=True, exist_ok=True)
        bad_pdf = repo / "docs" / "reviews" / "report-summary.pdf"
        bad_pdf.write_bytes(b"%PDF-1.4\n")
        subprocess.run(["git", "add", "--", "docs/reviews/report-summary.pdf"], cwd=repo, check=True)
        r5 = self._ag(repo, "check-staged")
        self.assertEqual(r5.returncode, 1)
        self.assertIn("binary document", r5.stderr)
        subprocess.run(["git", "reset", "-q", "HEAD"], cwd=repo, check=True)
        bad_pdf.unlink()

        good_pdf = repo / "docs" / "reviews" / "2026-12-07 — Итоговый отчёт.pdf"
        good_pdf.write_bytes(b"%PDF-1.4\n")
        subprocess.run(["git", "add", "--", "docs/reviews/2026-12-07 — Итоговый отчёт.pdf"], cwd=repo, check=True)
        self.assertEqual(self._ag(repo, "check-staged").returncode, 0)

    def test_local_close_with_remote_ahead_does_not_require_network(self) -> None:
        bare = self.root / "origin.git"
        subprocess.run(["git", "init", "--bare", "-b", "main", str(bare)], check=True, capture_output=True)
        repo = _init_repo(self.root, "remote-ahead-repo")
        subprocess.run(["git", "remote", "add", "origin", str(bare)], cwd=repo, check=True, capture_output=True)
        subprocess.run(["git", "push", "-u", "origin", "main"], cwd=repo, check=True, capture_output=True)

        # Create task branch, commit, merge into local main (now local main is ahead of origin/main)
        self.assertEqual(self._ag(repo, "start", "--slug", "offline-close", "--agent", "antigravity").returncode, 0)
        (repo / "local.txt").write_text("ok\n", encoding="utf-8")
        self.assertEqual(
            self._ag(repo, "commit", "-m", "feat: offline", "--agent", "antigravity", "--", "local.txt").returncode,
            0,
        )
        tip = _run(["git", "rev-parse", "HEAD"], cwd=repo).stdout.strip()
        subprocess.run(["git", "switch", "main"], cwd=repo, check=True, capture_output=True)
        subprocess.run(["git", "merge", "--ff-only", "agent/antigravity/offline-close"], cwd=repo, check=True, capture_output=True)

        # Point origin to a nonexistent path to prove ls-remote is NOT called during local close
        subprocess.run(["git", "remote", "set-url", "origin", str(self.root / "unreachable.git")], cwd=repo, check=True)

        cls = self._ag(repo, "close", "--branch", "agent/antigravity/offline-close", "--tip", tip, "--base", "main")
        self.assertEqual(cls.returncode, 0, cls.stdout + cls.stderr)
        payload = json.loads(cls.stdout)
        self.assertEqual(payload["local_branch"]["status"], "deleted")
        self.assertEqual(payload["remote_branch"], "not_requested")

    def test_close_delete_remote_verifies_published_base_even_when_local_absent(self) -> None:
        bare = self.root / "origin-remote.git"
        subprocess.run(["git", "init", "--bare", "-b", "main", str(bare)], check=True, capture_output=True)
        repo = _init_repo(self.root, "remote-close-repo")
        subprocess.run(["git", "remote", "add", "origin", str(bare)], cwd=repo, check=True, capture_output=True)
        subprocess.run(["git", "push", "-u", "origin", "main"], cwd=repo, check=True, capture_output=True)

        self.assertEqual(self._ag(repo, "start", "--slug", "published-check", "--agent", "antigravity").returncode, 0)
        (repo / "work.txt").write_text("published\n", encoding="utf-8")
        self.assertEqual(
            self._ag(repo, "commit", "-m", "feat: work", "--agent", "antigravity", "--", "work.txt").returncode,
            0,
        )
        tip = _run(["git", "rev-parse", "HEAD"], cwd=repo).stdout.strip()
        subprocess.run(["git", "push", "origin", "agent/antigravity/published-check"], cwd=repo, check=True, capture_output=True)
        subprocess.run(["git", "switch", "main"], cwd=repo, check=True, capture_output=True)
        subprocess.run(["git", "merge", "--ff-only", "agent/antigravity/published-check"], cwd=repo, check=True, capture_output=True)

        # 1. Offline local close removes local branch while main is still unpublished on origin
        cls_local = self._ag(repo, "close", "--branch", "agent/antigravity/published-check", "--tip", tip, "--base", "main")
        self.assertEqual(cls_local.returncode, 0, cls_local.stdout + cls_local.stderr)

        # 2. Retry with --delete-remote MUST defer because origin/main does NOT contain tip yet
        cls_rem_fail = self._ag(
            repo, "close", "--branch", "agent/antigravity/published-check", "--tip", tip, "--base", "main", "--delete-remote",
        )
        self.assertEqual(cls_rem_fail.returncode, 1, cls_rem_fail.stdout + cls_rem_fail.stderr)
        data_fail = json.loads(cls_rem_fail.stdout)
        self.assertEqual(data_fail["local_branch"]["status"], "already_absent")
        self.assertIn("live_server_base_changed", data_fail["remote_branch"])
        # Remote branch must still exist!
        ls_still = _run(["git", "ls-remote", "--heads", "origin", "refs/heads/agent/antigravity/published-check"], cwd=repo)
        self.assertIn(tip, ls_still.stdout)

        # 3. Push main to origin, then --delete-remote succeeds and deletes the remote branch
        subprocess.run(["git", "push", "origin", "main"], cwd=repo, check=True, capture_output=True)
        cls_rem_ok = self._ag(
            repo, "close", "--branch", "agent/antigravity/published-check", "--tip", tip, "--base", "main", "--delete-remote",
        )
        self.assertEqual(cls_rem_ok.returncode, 0, cls_rem_ok.stdout + cls_rem_ok.stderr)
        data_ok = json.loads(cls_rem_ok.stdout)
        self.assertEqual(data_ok["remote_branch"], "deleted")
        ls_gone = _run(["git", "ls-remote", "--heads", "origin", "refs/heads/agent/antigravity/published-check"], cwd=repo)
        self.assertEqual(ls_gone.stdout.strip(), "")

    def test_close_honors_peer_lease_even_when_branch_matches(self) -> None:
        repo = _init_repo(self.root, "peer-lease-close")
        self.assertEqual(
            self._ag(repo, "start", "--slug", "peer-task", "--agent", "antigravity", "--session-id", "peer-sess").returncode,
            0,
        )
        (repo / "p.txt").write_text("peer\n", encoding="utf-8")
        self.assertEqual(
            self._ag(repo, "commit", "-m", "feat: peer", "--agent", "antigravity", "--", "p.txt").returncode,
            0,
        )
        tip = _run(["git", "rev-parse", "HEAD"], cwd=repo).stdout.strip()
        subprocess.run(["git", "switch", "main"], cwd=repo, check=True, capture_output=True)
        subprocess.run(["git", "merge", "--ff-only", "agent/antigravity/peer-task"], cwd=repo, check=True, capture_output=True)

        # Different session tries to close while peer's unexpired lease (naming same branch) is on main worktree -> DEFER & preserve lease!
        cls_other = self._ag(
            repo, "close", "--branch", "agent/antigravity/peer-task", "--tip", tip, "--base", "main", "--session-id", "other-sess",
        )
        self.assertEqual(cls_other.returncode, 1, cls_other.stdout + cls_other.stderr)
        data_other = json.loads(cls_other.stdout)
        self.assertEqual(data_other["local_branch"]["reason"], "active_peer_lease")
        self.assertFalse(data_other["lease_cleared"])
        self.assertIsNotNone(lib.read_lease(repo))

        # Original session succeeds and clears lease
        cls_owner = self._ag(
            repo, "close", "--branch", "agent/antigravity/peer-task", "--tip", tip, "--base", "main", "--session-id", "peer-sess",
        )
        self.assertEqual(cls_owner.returncode, 0, cls_owner.stdout + cls_owner.stderr)
        self.assertIsNone(lib.read_lease(repo))

    def test_nc6_e1_codex_review_edge_cases(self) -> None:
        ru_body = "# Отчёт\n\nЭтот документ написан на русском языке для проверки краевых случаев.\n"

        # 1. Dated stem with Latin title (`2026-12-07 — release-notes.md`) and uppercase (`FPF-review.md`) -> BLOCK
        for bad_name in ("docs/2026-12-07 — release-notes.md", "docs/FPF-review.md", ".scripts/otchet.md"):
            errs, _ = lib.check_filename_hygiene(bad_name, status="A", check_public=False, file_content=ru_body)
            self.assertTrue(errs, msg=f"expected NC-6-E1 block for {bad_name}")

        # 2. Leading dot preserved: `.github/` is exempt even with Russian body
        errs_gh, _ = lib.check_filename_hygiene(
            ".github/ISSUE_TEMPLATE/bug-report.md", status="A", check_public=False, file_content=ru_body,
        )
        self.assertEqual(errs_gh, [])

        # 3. Private repo WITH remote and hooks.checkPublicPaths=false applies NC-6-E1 consistently in CLI & hook
        repo = _init_repo(self.root, "private-with-remote")
        subprocess.run(["git", "remote", "add", "origin", "https://example.com/private.git"], cwd=repo, check=True)
        subprocess.run(["git", "config", "hooks.checkPublicPaths", "false"], cwd=repo, check=True)
        self.assertTrue(lib.repo_is_private_for_nc6(repo, check_public_paths=True))
        self.assertEqual(self._ag(repo, "start", "--slug", "edge", "--agent", "antigravity").returncode, 0)
        (repo / "docs").mkdir()
        f_rel = repo / "docs" / "2026-12-07 — release-notes.md"
        f_rel.write_text(ru_body, encoding="utf-8")
        subprocess.run(["git", "add", "--", "docs/2026-12-07 — release-notes.md"], cwd=repo, check=True)
        self.assertEqual(self._ag(repo, "check-staged").returncode, 1)

        # 4. Forward --allow-ascii-name to real installed pre-commit hook on `agent-git commit`
        sample_rel = Path("governance") / "layer-4-hooks" / "git-hooks" / "pre-commit.sample"
        sample_candidates = [
            *(p / sample_rel for p in Path(__file__).resolve().parents),
            *(p / "codex-skills-and-protocols" / sample_rel for p in Path(__file__).resolve().parents),
        ]
        sample = next((c for c in sample_candidates if c.is_file()), None)
        if sample is not None:
            hook = repo / ".git" / "hooks" / "pre-commit"
            hook.write_bytes(sample.read_bytes())
            hook.chmod(0o755)
            c_ok = self._ag(
                repo, "commit", "--allow-ascii-name", "-m", "docs: allow ascii attachment", "--agent", "antigravity",
                env={"AGENT_GIT_BIN": str(AGENT_GIT)},
            )
            self.assertEqual(c_ok.returncode, 0, c_ok.stdout + c_ok.stderr)

        # 5. Binary zone resolved via primary worktree even inside isolated worktree
        pub_repo = _init_repo(self.root / "50-publication-output", "demo-pack")
        iso_res = self._ag(pub_repo, "start", "--slug", "bin-zone", "--agent", "antigravity", "--isolated", "--session-id", "s-bin")
        self.assertEqual(iso_res.returncode, 0, iso_res.stderr)
        iso_wt = pub_repo.parent / "demo-pack-worktrees" / "bin-zone"
        (iso_wt / "report.pdf").write_bytes(b"%PDF-1.4\n")
        subprocess.run(["git", "add", "report.pdf"], cwd=iso_wt, check=True)
        self.assertEqual(self._ag(iso_wt, "check-staged").returncode, 1)

        # 6. P3: Skip blob read when Cyrillic title is already present or --allow-ascii-name is set
        self.assertFalse(lib._nc6_needs_content_language_check(
            "docs/2026-12-07 — Тестовый отчёт.md", status="A", check_public=False, allow_ascii_name=False,
        ))
        self.assertFalse(lib._nc6_needs_content_language_check(
            "docs/release-notes.md", status="A", check_public=False, allow_ascii_name=True,
        ))
        self.assertTrue(lib._nc6_needs_content_language_check(
            "docs/2026-12-07 — release-notes.md", status="A", check_public=False, allow_ascii_name=False,
        ))

        # 7. P2: GIT_INDEX_FILE preserved in check_staged_hygiene (path-limited temp index)
        temp_idx = self.root / "temp.index"
        env_idx = {**os.environ, "GIT_INDEX_FILE": str(temp_idx)}
        subprocess.run(["git", "read-tree", "HEAD"], cwd=repo, env=env_idx, check=True)
        bad_temp = repo / "docs" / "otchet-temp.md"
        bad_temp.write_text(ru_body, encoding="utf-8")
        subprocess.run(["git", "add", "--", "docs/otchet-temp.md"], cwd=repo, env=env_idx, check=True)
        # Main index is clean, temp index has bad file -> check-staged with GIT_INDEX_FILE MUST block!
        self.assertEqual(self._ag(repo, "check-staged").returncode, 0)
        self.assertEqual(self._ag(repo, "check-staged", env={"GIT_INDEX_FILE": str(temp_idx)}).returncode, 1)

    def test_resolve_worktrees_container_pool_env_and_fallback(self) -> None:
        ws = self.root / "ws"
        (ws / "40-tools-runtime").mkdir(parents=True)
        projects_dir = ws / "10-projects"
        repo = _init_repo(projects_dir, "ai-operations-manager-public")

        # 1. Workspace with 40-tools-runtime/ routes --isolated to 40-tools-runtime/worktrees/<repo>/<slug>
        res = self._ag(repo, "start", "--slug", "iso-pool", "--agent", "antigravity", "--isolated", "--session-id", "s-pool")
        self.assertEqual(res.returncode, 0, res.stderr)
        expected_wt = ws / "40-tools-runtime" / "worktrees" / "ai-operations-manager-public" / "iso-pool"
        self.assertTrue(expected_wt.is_dir())
        self.assertIn("ai-operations-manager-public", expected_wt.parts)
        self.assertFalse((projects_dir / "ai-operations-manager-public-worktrees").exists())

        # discover_workspace_repos skips 40-tools-runtime/worktrees/
        discovered = lib.discover_workspace_repos(ws, max_depth=4)
        self.assertEqual(discovered, [repo])

        # agent-git doctor checks incoming symlinks in the centralized pool
        doc_ok = self._ag(repo, "doctor", "--json", "--repo", str(repo))
        self.assertEqual(doc_ok.returncode, 0, doc_ok.stdout + doc_ok.stderr)
        by_name = {c["check"]: c for c in json.loads(doc_ok.stdout)["checks"]}
        self.assertEqual(by_name["symlinks_to_temp_worktrees"]["status"], "pass")

        # Close removes isolated worktree and branch cleanly
        tip = _run(["git", "rev-parse", "HEAD"], cwd=expected_wt).stdout.strip()
        cls = self._ag(
            repo, "close", "--branch", "agent/antigravity/iso-pool", "--tip", tip, "--base", "main", "--session-id", "s-pool",
        )
        self.assertEqual(cls.returncode, 0, cls.stdout + cls.stderr)
        self.assertFalse(expected_wt.exists())

        # 2. AGENT_GIT_WORKTREES_ROOT overrides pool root while preserving <repo> segment
        custom_root = self.root / "custom-pool"
        env_override = {"AGENT_GIT_WORKTREES_ROOT": str(custom_root)}
        res_env = self._ag(
            repo, "start", "--slug", "iso-env", "--agent", "antigravity", "--isolated", "--session-id", "s-env",
            env=env_override,
        )
        self.assertEqual(res_env.returncode, 0, res_env.stderr)
        expected_env_wt = custom_root / "ai-operations-manager-public" / "iso-env"
        self.assertTrue(expected_env_wt.is_dir())
        self.assertIn("ai-operations-manager-public", expected_env_wt.parts)
        cls_env = self._ag(
            repo, "close", "--branch", "agent/antigravity/iso-env", "--tip", tip, "--base", "main", "--session-id", "s-env",
            env=env_override,
        )
        self.assertEqual(cls_env.returncode, 0, cls_env.stdout + cls_env.stderr)
        self.assertFalse(expected_env_wt.exists())

        # 3. Repo outside any 40-tools-runtime ancestor falls back to <repo>-worktrees
        outside_repo = _init_repo(self.root / "standalone", "plain-repo")
        self.assertEqual(
            lib.resolve_worktrees_container(outside_repo, env={}),
            (self.root / "standalone" / "plain-repo-worktrees").resolve(),
        )

    def test_nc6_e1_exempt_prefixes_and_reserved_exact_wp14(self) -> None:
        ru_body = "Русский текст документа для проверки исключений префиксов и резервных имён."
        for rel in (
            "plugin/rules/editorial-voice.md",
            "codex/rules-summary.md",
            "dsh/AGENTS.md",
            "guides/FIN.G02-usage-guide.md",
            "manifests/workspace-notes.md",
            "evals/routing-cases.md",
            "TEMPLATES.md",
            "ARCHITECTURE.md",
            "DECISIONS.md",
            "QUANTUM-SOURCE-NOTE.md",
            "WEALTH-AND-UNCERTAINTY-SOURCE-NOTE.md",
        ):
            errs, _ = lib.check_filename_hygiene(
                rel, status="A", check_public=False, file_content=ru_body
            )
            self.assertEqual(errs, [], f"Expected exempt/reserved path to pass NC-6-E1: {rel} -> {errs}")

    def test_deepseek_active_runtime_and_claude_legacy_compat(self) -> None:
        self.assertEqual(lib.ACTIVE_LOCAL_RUNTIMES, frozenset({"antigravity", "codex", "deepseek"}))
        self.assertEqual(lib.LEGACY_COMPAT_RUNTIMES, frozenset({"claude"}))
        self.assertEqual(lib.RUNTIME_TRAILERS["deepseek"], "Co-Authored-By: DeepSeek <noreply@deepseek.com>")
        self.assertEqual(lib.RUNTIME_TRAILERS["claude"], "Co-Authored-By: Claude <noreply@anthropic.com>")

        dsh_env = {
            "AGENT_GIT_RUNTIME": "",
            "ANTIGRAVITY_AGENT": "",
            "ANTIGRAVITY_CONVERSATION_ID": "",
            "CODEX_THREAD_ID": "",
            "CODEX_SANDBOX": "",
            "CLAUDECODE": "",
            "CLAUDE_CODE_SESSION": "",
            "DSH_SHELL": "1",
            "DSH_SESSION_ID": "session-dsh-wp20",
        }
        with patch.dict(os.environ, dsh_env, clear=False):
            self.assertEqual(lib.detect_runtime(), "deepseek")
            self.assertEqual(lib.detect_runtime("dsh"), "deepseek")
            self.assertEqual(lib.current_session_hash(), lib.sha256_text("session-dsh-wp20")[:16])

        repo = _init_repo(self.root, "deepseek-active-repo")
        res = self._ag(repo, "start", "--slug", "deepseek-active", env=dsh_env)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("START_WORK_STATUS=ready", res.stdout)
        self.assertIn("START_WORK_BRANCH=agent/deepseek/deepseek-active", res.stdout)
        self.assertIn("START_WORK_RUNTIME=deepseek", res.stdout)

        (repo / "active.txt").write_text("hello from deepseek harness\n", encoding="utf-8")
        c_res = self._ag(repo, "commit", "-m", "feat: active deepseek commit", "--", "active.txt", env=dsh_env)
        self.assertEqual(c_res.returncode, 0, c_res.stderr)
        log = _run(["git", "log", "-1", "--pretty=%B"], cwd=repo).stdout
        self.assertIn("Co-Authored-By: DeepSeek <noreply@deepseek.com>", log)


if __name__ == "__main__":
    unittest.main(verbosity=2)
