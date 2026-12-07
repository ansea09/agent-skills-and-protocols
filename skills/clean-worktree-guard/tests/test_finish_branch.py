"""Exercise local branch closure using temporary repositories and a local bare remote."""
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
FINISH = SCRIPTS / "finish-branch.py"
INSPECT = SCRIPTS / "inspect-branches.py"
TASK = "codex/done"
REF = "refs/heads/" + TASK


class CloseBranchTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory(prefix="codex-branch-test-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.repo = self.root / "repo"
        self.repo.mkdir()
        self.remote = self.root / "remote.git"
        env = {k: v for k, v in os.environ.items() if not k.startswith(("GIT_", "CODEX_SANDBOX_"))}
        env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull,
                   GIT_AUTHOR_NAME="Fixture", GIT_COMMITTER_NAME="Fixture",
                   GIT_AUTHOR_EMAIL="fixture@example.invalid", GIT_COMMITTER_EMAIL="fixture@example.invalid",
                   GIT_TEMPLATE_DIR=str(self.root / "templates"), GIT_TERMINAL_PROMPT="0")
        (self.root / "templates").mkdir()
        self.addCleanup(patch.stopall)
        patch.dict(os.environ, env, clear=True).start()
        self.git("init", "--bare", "-b", "main", str(self.remote))
        self.git("init", "-b", "main")
        self.git("commit", "--allow-empty", "-m", "Base")
        self.git("switch", "-c", TASK)
        self.git("commit", "--allow-empty", "-m", "Completed task")
        self.tip = self.git("rev-parse", "HEAD")
        self.git("switch", "main")
        self.git("merge", "--no-ff", TASK, "-m", "Merge task")
        self.base = self.git("rev-parse", "main")
        self.git("remote", "add", "team", str(self.remote))
        self.git("push", "-u", "team", "main")
        self.git("push", "team", TASK)
        self.git("remote", "set-head", "team", "-a")
        self.git("branch", "codex/also-merged")

    def git(self, *args):
        return subprocess.check_output(["git", "-C", str(self.repo), *args], text=True,
                                       stderr=subprocess.PIPE, timeout=20).strip()

    def finish(self, branch=TASK, tip=None, code=0, repo=None, local_only=False):
        cmd = [sys.executable, "-B", str(FINISH), "--repo", str(repo or self.repo), "--branch", branch,
               "--tip", tip or self.tip, "--base", "main"]
        if local_only:
            cmd.append("--local-only")
        run = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
        self.assertEqual(run.returncode, code, run.stdout + run.stderr)
        return json.loads(run.stdout)

    def finish_batch(self, items, code=0, repo=None):
        batch_file = self.root / "batch.json"
        batch_file.write_text(json.dumps(items), encoding="utf-8")
        cmd = [sys.executable, "-B", str(FINISH), "--repo", str(repo or self.repo),
               "--batch-json", str(batch_file), "--base", "main"]
        run = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
        self.assertEqual(run.returncode, code, run.stdout + run.stderr)
        return json.loads(run.stdout)

    def test_only_the_finished_branch_is_removed_and_retry_is_harmless(self):
        refs = self.git("ls-remote", "--refs", "team")
        settings = self.git("config", "--local", "--list")
        self.git("pack-refs", "--all")
        self.assertEqual(self.finish()["status"], "deleted")
        self.assertEqual(self.finish()["status"], "already_absent")
        self.assertEqual(self.git("rev-parse", "codex/also-merged"), self.base)
        self.assertEqual(self.git("ls-remote", "--refs", "team"), refs)
        self.assertEqual(self.git("config", "--local", "--list"), settings)

    def test_keep_and_other_worktree_take_precedence(self):
        self.git("config", "--add", "codex.guard.keepBranch", TASK)
        self.assertEqual(self.finish(code=1)["reason"], "explicitly_kept")
        self.git("config", "--unset-all", "codex.guard.keepBranch")
        worktree = self.root / "other"
        self.git("worktree", "add", str(worktree), TASK)
        self.git("worktree", "lock", str(worktree))
        self.assertEqual(self.finish(code=1)["reason"], "used_by_worktree")
        self.assertEqual(self.git("rev-parse", REF), self.tip)

    def test_current_branch_and_dirty_files_are_preserved(self):
        self.git("switch", TASK)
        pending = self.repo / "pending"
        pending.write_text("local work")
        self.assertEqual(self.finish(code=1)["reason"], "current_branch")
        self.assertEqual(pending.read_text(), "local work")
        self.assertEqual(self.git("symbolic-ref", "HEAD"), REF)
        pending.unlink()
        self.git("switch", "main")
        self.assertEqual(self.finish()["status"], "deleted")

    def test_head_not_on_base_branch_reports_base_worktree_hint(self):
        other_wt = self.root / "other-branch-wt"
        self.git("worktree", "add", "-b", "codex/other-active", str(other_wt), self.base)
        res = self.finish(repo=other_wt, code=1)
        self.assertEqual(res["status"], "deferred")
        self.assertEqual(res["reason"], "head_not_on_base_branch")
        self.assertEqual(Path(res["base_worktree"]).resolve(), self.repo.resolve())
        self.assertIn(str(self.repo.name), res["hint"])
        self.assertEqual(self.git("rev-parse", REF), self.tip)

    def test_new_work_and_reused_branch_names_are_retained(self):
        self.git("switch", TASK)
        self.git("commit", "--allow-empty", "-m", "Later task work")
        new_tip = self.git("rev-parse", "HEAD")
        self.git("switch", "main")
        self.assertEqual(self.finish(code=1)["reason"], "ancestry_not_confirmed")
        self.assertEqual(self.git("rev-parse", REF), new_tip)
        self.git("branch", "-f", TASK, self.base)
        self.assertEqual(self.finish(code=1)["reason"], "accepted_tip_changed")

    def test_stale_remote_tracking_ref_is_not_server_evidence(self):
        self.git("--git-dir=" + str(self.remote), "update-ref", "refs/heads/main", self.tip, self.base)
        self.assertEqual(self.git("rev-parse", "team/main"), self.base)
        self.assertEqual(self.finish(code=1)["reason"], "live_server_base_changed")
        self.assertEqual(self.git("rev-parse", REF), self.tip)

    def test_local_only_close_guards_clean_tree_canonical_base_and_basis(self):
        self.git("switch", "-c", "codex/local-ahead")
        self.git("commit", "--allow-empty", "-m", "Ahead work")
        ahead_tip = self.git("rev-parse", "HEAD")
        self.git("switch", "main")
        self.git("merge", "--no-ff", "codex/local-ahead", "-m", "Merge ahead")
        # Break remote URL to prove ls-remote is not invoked with --local-only
        self.git("remote", "set-url", "team", str(self.root / "missing-remote.git"))

        # inspect-branches.py --local-only reports honest local-only basis
        listing = subprocess.check_output([
            sys.executable, "-B", str(INSPECT), "--repo", str(self.repo), "--base", "main", "--local-only",
        ])
        rep = json.loads(listing)
        self.assertEqual(rep["status"], "checked")
        cand = next(c for c in rep["candidates"] if c["branch"] == "codex/local-ahead")
        self.assertEqual(cand["basis"], "tip_reachable_from_local_base_tip")

        # Non-canonical base branch is rejected in --local-only mode
        self.git("branch", "codex/fake-base")
        bad_base = subprocess.check_output([
            sys.executable, "-B", str(INSPECT), "--repo", str(self.repo), "--base", "codex/fake-base", "--local-only",
        ])
        self.assertEqual(json.loads(bad_base)["errors"], ["selected_local_base_not_canonical"])

        # Dirty base worktree blocks --local-only deletion
        dirty_file = self.repo / "dirty.tmp"
        dirty_file.write_text("wip", encoding="utf-8")
        self.assertEqual(self.finish("codex/local-ahead", ahead_tip, code=1, local_only=True)["reason"], "worktree_dirty")
        dirty_file.unlink()

        # Clean base worktree succeeds offline with --local-only
        self.assertEqual(self.finish("codex/local-ahead", ahead_tip, local_only=True)["status"], "deleted")

    def test_squash_needs_review_even_when_the_files_match(self):
        branch = "codex/squashed"
        self.git("switch", "-c", branch)
        (self.repo / "change").write_text("finished work")
        self.git("add", "change")
        self.git("commit", "-m", "Task head")
        head = self.git("rev-parse", "HEAD")
        self.git("switch", "main")
        self.git("merge", "--squash", branch)
        self.git("commit", "-m", "Publish squash")
        self.git("push", "team", "main")
        self.assertEqual(self.git("diff", "main", branch), "")
        self.assertEqual(self.finish(branch, head, code=1)["reason"], "ancestry_not_confirmed")
        self.assertEqual(self.git("rev-parse", branch), head)

    def test_explicit_checkout_prevails_over_an_inherited_git_directory(self):
        with patch.dict(os.environ, {"GIT_DIR": str(self.remote)}):
            self.assertEqual(self.finish()["status"], "deleted")
        self.assertEqual(self.git("ls-remote", "--heads", "team", REF).split()[0], self.tip)

    def test_other_finished_branches_are_only_listed(self):
        tree = str(self.root / "task-worktree")
        self.git("worktree", "add", tree, TASK)
        self.git("-C", tree, "switch", "--detach", self.tip)
        self.assertEqual(self.finish()["status"], "deleted")
        self.assertEqual(self.git("-C", tree, "rev-parse", "HEAD"), self.tip)
        self.git("branch", "feature/retained")
        self.assertEqual(self.finish("feature/retained", self.base, code=1)["reason"],
                         "not_a_local_codex_task_branch")
        listing = subprocess.check_output([sys.executable, "-B", str(INSPECT),
                                           "--repo", str(self.repo), "--base", "main"])
        report = json.loads(listing)
        self.assertEqual(report["status"], "checked", report["errors"])
        self.assertEqual([item["branch"] for item in report["candidates"]], ["codex/also-merged"])
        self.assertEqual(self.git("rev-parse", "codex/also-merged"), self.base)

    def test_existing_repository_hook_can_veto(self):
        hooks = self.root / "hooks"
        hooks.mkdir()
        hook = hooks / "reference-transaction"
        hook.write_text('#!/bin/sh\ncat >/dev/null\n[ "$1" != prepared ]\n')
        hook.chmod(0o755)
        self.git("config", "core.hooksPath", str(hooks))
        self.assertEqual(self.finish(code=1)["status"], "deferred")
        self.assertEqual(self.git("rev-parse", REF), self.tip)

    def test_last_moment_tip_change_is_rejected_by_git_transaction(self):
        spec = importlib.util.spec_from_file_location("finish_branch", FINISH)
        finisher = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(finisher)
        ordinary = finisher.git

        def change_before_deletion(repo, *args, **kwargs):
            if "branch" in args and "-d" in args:
                # The new head is also in main, so ancestry alone would admit it.
                self.git("branch", "-f", TASK, self.base)
            return ordinary(repo, *args, **kwargs)

        with patch.object(finisher, "git", change_before_deletion):
            with self.assertRaises(finisher.Retain):
                finisher.finish(self.repo, TASK, self.tip, "main")
        self.assertEqual(self.git("rev-parse", REF), self.base)

    def test_batch_mode_deletes_verified_branches_with_single_ls_remote_and_filters_invalid(self):
        self.git("switch", "-c", "codex/unmerged")
        self.git("commit", "--allow-empty", "-m", "Unmerged work")
        unmerged_tip = self.git("rev-parse", "HEAD")
        self.git("switch", "main")

        spec = importlib.util.spec_from_file_location("finish_branch_batch", FINISH)
        finisher = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(finisher)
        ordinary = finisher.git
        ls_remote_calls = []

        def counting_git(repo, *args, **kwargs):
            if "ls-remote" in args:
                ls_remote_calls.append(args)
            return ordinary(repo, *args, **kwargs)

        items = [
            {"branch": TASK, "tip": self.tip},
            {"branch": "codex/also-merged", "tip": self.base},
            {"branch": "codex/unmerged", "tip": unmerged_tip},
            {"branch": "codex/missing-already", "tip": self.base},
        ]
        with patch.object(finisher, "git", counting_git):
            report = finisher.finish_batch(self.repo, items, "main")

        self.assertEqual(len(ls_remote_calls), 1)
        self.assertEqual(report["status"], "partial")
        self.assertEqual(report["summary"], {"total": 4, "deleted": 2, "already_absent": 1, "deferred": 1})
        by_branch = {r["branch"]: r for r in report["results"]}
        self.assertEqual(by_branch[TASK]["status"], "deleted")
        self.assertEqual(by_branch["codex/also-merged"]["status"], "deleted")
        self.assertEqual(by_branch["codex/missing-already"]["status"], "already_absent")
        self.assertEqual(by_branch["codex/unmerged"]["status"], "deferred")
        self.assertEqual(by_branch["codex/unmerged"]["reason"], "ancestry_not_confirmed")
        self.assertEqual(self.git("rev-parse", "codex/unmerged"), unmerged_tip)

    def test_batch_mode_rejects_head_not_on_base_and_last_moment_tip_change(self):
        other_wt = self.root / "other-wt"
        self.git("worktree", "add", "-b", "codex/side", str(other_wt), self.base)
        items = [{"branch": TASK, "tip": self.tip}, {"branch": "codex/also-merged", "tip": self.base}]
        deferred = self.finish_batch(items, code=1, repo=other_wt)
        self.assertEqual(deferred["status"], "deferred")
        self.assertEqual(Path(deferred["base_worktree"]).resolve(), self.repo.resolve())
        self.assertTrue(all(r["reason"] == "head_not_on_base_branch" for r in deferred["results"]))

        spec = importlib.util.spec_from_file_location("finish_branch_batch_race", FINISH)
        finisher = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(finisher)
        ordinary = finisher.git

        def mutate_before_delete(repo, *args, **kwargs):
            if "branch" in args and "-d" in args:
                self.git("branch", "-f", TASK, self.base)
            return ordinary(repo, *args, **kwargs)

        with patch.object(finisher, "git", mutate_before_delete):
            race_report = finisher.finish_batch(self.repo, items, "main")
        by_branch = {r["branch"]: r for r in race_report["results"]}
        self.assertEqual(by_branch[TASK]["status"], "deferred")
        self.assertEqual(self.git("rev-parse", REF), self.base)

    def test_inspect_reports_clean_merged_worktrees_advisory_only(self):
        wt_container = self.root / "repo-worktrees"
        wt_container.mkdir()
        clean_wt = wt_container / "done"
        dirty_wt = wt_container / "dirty"
        locked_wt = wt_container / "locked"
        outside_wt = self.root / "outside-wt"

        self.git("branch", "codex/dirty-merged", self.base)
        self.git("branch", "codex/locked-merged", self.base)
        self.git("branch", "codex/outside-merged", self.base)
        self.git("worktree", "add", str(clean_wt), TASK)
        self.git("worktree", "add", str(dirty_wt), "codex/dirty-merged")
        (dirty_wt / "untracked.txt").write_text("wip", encoding="utf-8")
        self.git("worktree", "add", str(locked_wt), "codex/locked-merged")
        self.git("worktree", "lock", str(locked_wt))
        self.git("worktree", "add", str(outside_wt), "codex/outside-merged")

        listing = subprocess.check_output([sys.executable, "-B", str(INSPECT),
                                           "--repo", str(self.repo), "--base", "main"])
        report = json.loads(listing)
        self.assertEqual(report["status"], "checked", report["errors"])
        clean_list = report["clean_merged_worktrees"]
        self.assertEqual(len(clean_list), 1)
        self.assertEqual(clean_list[0]["branch"], TASK)
        self.assertEqual(clean_list[0]["tip_sha"], self.tip)
        self.assertEqual(Path(clean_list[0]["worktree_path"]).resolve(), clean_wt.resolve())
        # Advisory only: worktree must still exist
        self.assertTrue(clean_wt.is_dir())

    def test_inspect_reports_clean_merged_worktrees_in_central_pool_and_env_override(self):
        pool_wt = self.root / "40-tools-runtime" / "worktrees" / self.repo.name / "done-pool"
        pool_wt.parent.mkdir(parents=True)
        outside_wt = self.root / "outside-wt-pool"

        self.git("branch", "codex/outside-merged", self.base)
        self.git("worktree", "add", str(pool_wt), TASK)
        self.git("worktree", "add", str(outside_wt), "codex/outside-merged")

        listing = subprocess.check_output([sys.executable, "-B", str(INSPECT),
                                           "--repo", str(self.repo), "--base", "main"])
        report = json.loads(listing)
        self.assertEqual(report["status"], "checked", report["errors"])
        clean_list = report["clean_merged_worktrees"]
        self.assertEqual(len(clean_list), 1)
        self.assertEqual(clean_list[0]["branch"], TASK)
        self.assertEqual(Path(clean_list[0]["worktree_path"]).resolve(), pool_wt.resolve())

        # Also recognize AGENT_GIT_WORKTREES_ROOT override
        custom_root = self.root / "custom-wt-root"
        env_wt = custom_root / self.repo.name / "done-env"
        env_wt.parent.mkdir(parents=True)
        self.git("branch", "codex/env-merged", self.base)
        self.git("worktree", "add", str(env_wt), "codex/env-merged")

        env = dict(os.environ, AGENT_GIT_WORKTREES_ROOT=str(custom_root))
        listing_env = subprocess.check_output(
            [sys.executable, "-B", str(INSPECT), "--repo", str(self.repo), "--base", "main"],
            env=env,
        )
        report_env = json.loads(listing_env)
        self.assertEqual(report_env["status"], "checked", report_env["errors"])
        found_paths = {Path(item["worktree_path"]).resolve() for item in report_env["clean_merged_worktrees"]}
        self.assertEqual(found_paths, {pool_wt.resolve(), env_wt.resolve()})


if __name__ == "__main__":
    unittest.main()
