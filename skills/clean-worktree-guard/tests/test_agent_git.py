#!/usr/bin/env python3
"""Unit and integration tests for the unified `agent-git` CLI orchestrator."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unicodedata
import unittest
from unittest.mock import patch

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

        cls = self._ag(repo, "close", "--branch", "agent/antigravity/my-feature", "--tip", tip, "--base", "main")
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


if __name__ == "__main__":
    unittest.main(verbosity=2)
