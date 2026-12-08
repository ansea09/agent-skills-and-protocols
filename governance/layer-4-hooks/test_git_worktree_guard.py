#!/usr/bin/env python3
"""Unit tests for portable Layer 4 git_worktree_guard.py."""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import git_worktree_guard as g
import portable_guard_common as pgc


def _init_repo(root: Path, name: str, branch: str = "main") -> Path:
    repo = root / name
    repo.mkdir(parents=True, exist_ok=True)
    for cmd in (
        ["git", "init", "-b", branch],
        ["git", "config", "user.email", "test@example.com"],
        ["git", "config", "user.name", "Test User"],
    ):
        subprocess.run(cmd, cwd=repo, check=True, capture_output=True, text=True)
    (repo / "README.md").write_text("initial\n", encoding="utf-8")
    subprocess.run(["git", "add", "README.md"], cwd=repo, check=True, capture_output=True, text=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo, check=True, capture_output=True, text=True)
    return repo


def _write_transcript(path: Path, entries: list[dict]) -> None:
    path.write_text("\n".join(json.dumps(e, ensure_ascii=False) for e in entries) + "\n", encoding="utf-8")


class AntigravityModeTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name).resolve()
        self.tx = self.root / "transcript.jsonl"
        self.artifacts = self.root / "artifacts"
        self.artifacts.mkdir()

    def _pre(self, name: str, args: dict) -> dict:
        return g.handle({
            "hookEventName": "PreToolUse",
            "transcriptPath": str(self.tx),
            "artifactDirectoryPath": str(self.artifacts),
            "toolCall": {"name": name, "args": args},
        })

    def test_2a_baseline_protected_detached_dirty_and_session_admission(self) -> None:
        _write_transcript(self.tx, [{"type": "USER_INPUT", "source": "USER_EXPLICIT", "content": "Edit file"}])
        # Non-Git dir allowed
        plain = self.root / "plain"
        plain.mkdir()
        self.assertEqual(self._pre("write_file", {"Path": str(plain / "a.md")})["decision"], "allow")

        # Main branch blocked
        repo = _init_repo(self.root, "repo-a", branch="main")
        res_main = self._pre("edit_file", {"Path": str(repo / "README.md")})
        self.assertEqual(res_main["decision"], "deny")
        self.assertIn("[GIT-WORKTREE]", res_main["reason"])

        # [allow-main-edit] allows main
        _write_transcript(self.tx, [{"type": "USER_INPUT", "source": "USER_EXPLICIT", "content": "[allow-main-edit] fix"}])
        self.assertEqual(self._pre("edit_file", {"Path": str(repo / "README.md")})["decision"], "allow")

        # Exempt repo allowed
        _write_transcript(self.tx, [{"type": "USER_INPUT", "source": "USER_EXPLICIT", "content": "fix"}])
        with patch.dict(os.environ, {"GIT_GUARD_EXEMPT_REPOS": str(repo)}):
            self.assertEqual(self._pre("edit_file", {"Path": str(repo / "README.md")})["decision"], "allow")

        # Detached HEAD blocked
        subprocess.run(["git", "checkout", "--detach", "HEAD"], cwd=repo, check=True, capture_output=True)
        res_det = self._pre("edit_file", {"Path": str(repo / "README.md")})
        self.assertEqual(res_det["decision"], "deny")
        self.assertIn("detached HEAD", res_det["reason"])

        # Clean task branch allowed, pre-existing dirty blocked, second edit in session allowed
        subprocess.run(["git", "checkout", "-b", "codex/task-1"], cwd=repo, check=True, capture_output=True)
        self.assertEqual(self._pre("edit_file", {"Path": str(repo / "README.md")})["decision"], "allow")

        (repo / "README.md").write_text("dirty\n", encoding="utf-8")
        res_dirty = self._pre("edit_file", {"Path": str(repo / "README.md")})
        self.assertEqual(res_dirty["decision"], "deny")
        self.assertIn("[GIT-WORKTREE]", res_dirty["reason"])

        _write_transcript(self.tx, [
            {"type": "USER_INPUT", "source": "USER_EXPLICIT", "content": "Continue"},
            {"type": "PLANNER_RESPONSE", "tool_calls": [{"name": "edit_file", "args": {"Path": str(repo / "README.md")}}]},
            {"type": "GENERIC", "status": "DONE", "content": "Made 1 replacement"},
        ])
        self.assertEqual(self._pre("write_file", {"Path": str(repo / "new.txt")})["decision"], "allow")

    def test_commit_attribution_and_sandbox_prune(self) -> None:
        _write_transcript(self.tx, [{"type": "USER_INPUT", "source": "USER_EXPLICIT", "content": "Commit"}])
        res_deny = self._pre("run_command", {"CommandLine": 'git commit -m "chore: save"'})
        self.assertEqual(res_deny["decision"], "deny")
        self.assertIn("[GIT-ATTR]", res_deny["reason"])

        res_ok = self._pre("run_command", {
            "CommandLine": 'git commit --trailer "Co-Authored-By: Antigravity <noreply@google.com>" -m "chore: save"'
        })
        self.assertEqual(res_ok["decision"], "allow")

        # Peer agent trailers (Codex, DeepSeek, legacy Claude) are accepted without [no-trailer]; unknown trailer stays blocked
        res_peer = self._pre("run_command", {
            "CommandLine": 'git commit --trailer "Co-Authored-By: Codex <noreply@openai.com>" -m "chore: save codex"'
        })
        self.assertEqual(res_peer["decision"], "allow")

        res_deepseek = self._pre("run_command", {
            "CommandLine": 'git commit --trailer "Co-Authored-By: DeepSeek <noreply@deepseek.com>" -m "chore: save deepseek"'
        })
        self.assertEqual(res_deepseek["decision"], "allow")

        res_deepseek_inline = self._pre("run_command", {
            "CommandLine": 'git commit -m "chore: save deepseek\n\nCo-Authored-By: DeepSeek <noreply@deepseek.com>"'
        })
        self.assertEqual(res_deepseek_inline["decision"], "allow")

        res_claude = self._pre("run_command", {
            "CommandLine": 'git commit --trailer "Co-Authored-By: Claude <noreply@anthropic.com>" -m "chore: save claude"'
        })
        self.assertEqual(res_claude["decision"], "allow")

        res_claude_inline = self._pre("run_command", {
            "CommandLine": 'git commit -m "chore: save claude\n\nCo-Authored-By: Claude <noreply@anthropic.com>"'
        })
        self.assertEqual(res_claude_inline["decision"], "allow")

        self.assertEqual(
            pgc.ACTIVE_AGENT_TRAILERS,
            (pgc.ANTIGRAVITY_TRAILER, pgc.CODEX_TRAILER, pgc.DEEPSEEK_TRAILER),
        )
        self.assertEqual(pgc.LEGACY_COMPAT_TRAILERS, (pgc.CLAUDE_TRAILER,))
        self.assertIn(pgc.DEEPSEEK_TRAILER, pgc.KNOWN_AGENT_TRAILERS)
        self.assertIn(pgc.CLAUDE_TRAILER, pgc.KNOWN_AGENT_TRAILERS)
        self.assertTrue(pgc.has_valid_agent_trailer(pgc.DEEPSEEK_TRAILER))
        self.assertTrue(pgc.has_valid_agent_trailer(pgc.CLAUDE_TRAILER))

        res_unknown = self._pre("run_command", {
            "CommandLine": 'git commit --trailer "Co-Authored-By: Other <o@example.com>" -m "chore: x"'
        })
        self.assertEqual(res_unknown["decision"], "deny")
        self.assertIn("[GIT-ATTR]", res_unknown["reason"])

        res_prune_deny = self._pre("run_command", {"CommandLine": "git worktree prune"})
        self.assertEqual(res_prune_deny["decision"], "deny")
        self.assertIn("[SANDBOX-WT]", res_prune_deny["reason"])

        self.assertEqual(self._pre("run_command", {"CommandLine": "git worktree prune --dry-run"})["decision"], "allow")
        self.assertEqual(self._pre("run_command", {"CommandLine": "git worktree prune", "BypassSandbox": True})["decision"], "allow")

    def test_git_dir_climb_resolves_repo_root(self) -> None:
        repo = _init_repo(self.root, "repo-git-dir", branch="main")
        hook_file = repo / ".git" / "hooks" / "pre-commit"
        _write_transcript(self.tx, [{"type": "USER_INPUT", "source": "USER_EXPLICIT", "content": "Update hook"}])

        # Editing inside .git/ on main must resolve repo_root and fail with [GIT-WORKTREE], not work-tree error
        res_main = self._pre("write_file", {"Path": str(hook_file)})
        self.assertEqual(res_main["decision"], "deny")
        self.assertIn("[GIT-WORKTREE]", res_main["reason"])
        self.assertNotIn("[GIT-WORKTREE-ERROR]", res_main["reason"])

        # Editing inside .git/ on a clean task branch is admitted without work-tree error
        subprocess.run(["git", "checkout", "-b", "codex/hook-test"], cwd=repo, check=True, capture_output=True)
        self.assertEqual(self._pre("write_file", {"Path": str(hook_file)})["decision"], "allow")

    def test_subagent_and_swarm_kill_guard(self) -> None:
        # 1. Ordinary `inherit` subagent kills and read-only actions proceed without friction
        _write_transcript(self.tx, [
            {"type": "USER_INPUT", "source": "USER_EXPLICIT", "content": "Run research"},
            {"type": "PLANNER_RESPONSE", "tool_calls": [
                {"name": "invoke_subagent", "args": {"TypeName": "research", "Role": "Reader", "Workspace": "inherit"}},
            ]},
            {"type": "GENERIC", "status": "DONE", "content": 'Started {"conversationId": "conv-inherit-1"}'},
        ])
        self.assertEqual(self._pre("manage_subagents", {"Action": "list"})["decision"], "allow")
        self.assertEqual(
            self._pre("manage_subagents", {"Action": "kill", "ConversationIds": ["conv-inherit-1"]})["decision"],
            "allow",
        )
        self.assertEqual(self._pre("manage_subagents", {"Action": "kill_all"})["decision"], "allow")
        self.assertEqual(self._pre("swarm", {"action": "status"})["decision"], "allow")

        # 2. Isolated `branch` subagent without integration blocks `kill` and `kill_all`
        _write_transcript(self.tx, [
            {"type": "USER_INPUT", "source": "USER_EXPLICIT", "content": "Implement worker"},
            {"type": "PLANNER_RESPONSE", "tool_calls": [
                {"name": "invoke_subagent", "args": {"TypeName": "self", "Role": "Coder", "Workspace": "branch"}},
            ]},
            {"type": "GENERIC", "status": "DONE", "content": "conversationId: conv-branch-1"},
        ])
        res_kill = self._pre("manage_subagents", {"Action": "kill", "ConversationIds": ["conv-branch-1"]})
        self.assertEqual(res_kill["decision"], "deny")
        self.assertIn("[SUBAGENT-KILL]", res_kill["reason"])

        res_kill_all = self._pre("manage_subagents", {"Action": "kill_all"})
        self.assertEqual(res_kill_all["decision"], "deny")
        self.assertIn("[SUBAGENT-KILL]", res_kill_all["reason"])

        # Unrelated `inherit` subagent in same session can still be killed freely
        _write_transcript(self.tx, [
            {"type": "USER_INPUT", "source": "USER_EXPLICIT", "content": "Check"},
            {"type": "PLANNER_RESPONSE", "tool_calls": [
                {"name": "invoke_subagent", "args": {"TypeName": "research", "Role": "Reader", "Workspace": "inherit"}},
                {"name": "invoke_subagent", "args": {"TypeName": "self", "Role": "Coder", "Workspace": "branch"}},
            ]},
            {"type": "GENERIC", "status": "DONE", "content": "conversationId: conv-inh-2"},
            {"type": "GENERIC", "status": "DONE", "content": "conversationId: conv-br-2"},
        ])
        self.assertEqual(
            self._pre("manage_subagents", {"Action": "kill", "ConversationIds": ["conv-inh-2"]})["decision"],
            "allow",
        )

        # Override [allow-kill-worktree] and env toggle allow kill
        _write_transcript(self.tx, [
            {"type": "USER_INPUT", "source": "USER_EXPLICIT", "content": "[allow-kill-worktree] clean up"},
            {"type": "PLANNER_RESPONSE", "tool_calls": [
                {"name": "invoke_subagent", "args": {"TypeName": "self", "Role": "Coder", "Workspace": "share"}},
            ]},
            {"type": "GENERIC", "status": "DONE", "content": "conversationId: conv-share-1"},
        ])
        self.assertEqual(
            self._pre("manage_subagents", {"Action": "kill", "ConversationIds": ["conv-share-1"]})["decision"],
            "allow",
        )
        with patch.dict(os.environ, {"GIT_GUARD_STRICT_SUBAGENT_KILL": "0"}):
            _write_transcript(self.tx, [
                {"type": "USER_INPUT", "source": "USER_EXPLICIT", "content": "clean up"},
                {"type": "PLANNER_RESPONSE", "tool_calls": [
                    {"name": "invoke_subagent", "args": {"TypeName": "self", "Role": "Coder", "Workspace": "share"}},
                ]},
                {"type": "GENERIC", "status": "DONE", "content": "conversationId: conv-share-1"},
            ])
            self.assertEqual(
                self._pre("manage_subagents", {"Action": "kill", "ConversationIds": ["conv-share-1"]})["decision"],
                "allow",
            )

        # 3. Failed merge does not unlock kill; successful merge unlocks kill
        _write_transcript(self.tx, [
            {"type": "USER_INPUT", "source": "USER_EXPLICIT", "content": "merge and kill"},
            {"type": "PLANNER_RESPONSE", "tool_calls": [
                {"name": "invoke_subagent", "args": {"TypeName": "self", "Role": "Coder", "Workspace": "branch"}},
            ]},
            {"type": "GENERIC", "status": "DONE", "content": "conversationId: conv-branch-3"},
            {"type": "PLANNER_RESPONSE", "tool_calls": [
                {"name": "run_command", "args": {"CommandLine": "git merge worker-branch"}},
            ]},
            {"type": "GENERIC", "status": "DONE", "content": "Command exited with code 1."},
        ])
        self.assertEqual(
            self._pre("manage_subagents", {"Action": "kill", "ConversationIds": ["conv-branch-3"]})["decision"],
            "deny",
        )
        _write_transcript(self.tx, [
            {"type": "USER_INPUT", "source": "USER_EXPLICIT", "content": "merge and kill"},
            {"type": "PLANNER_RESPONSE", "tool_calls": [
                {"name": "invoke_subagent", "args": {"TypeName": "self", "Role": "Coder", "Workspace": "branch"}},
            ]},
            {"type": "GENERIC", "status": "DONE", "content": "conversationId: conv-branch-4"},
            {"type": "PLANNER_RESPONSE", "tool_calls": [
                {"name": "run_command", "args": {"CommandLine": "git merge --no-ff worker-branch"}},
            ]},
            {"type": "GENERIC", "status": "DONE", "content": "Command exited with code 0."},
        ])
        self.assertEqual(
            self._pre("manage_subagents", {"Action": "kill", "ConversationIds": ["conv-branch-4"]})["decision"],
            "allow",
        )

        # 4. Swarm share/branch worker and dirty linked worktree detection
        _write_transcript(self.tx, [
            {"type": "USER_INPUT", "source": "USER_EXPLICIT", "content": "swarm work"},
            {"type": "PLANNER_RESPONSE", "tool_calls": [
                {"name": "swarm", "args": {"action": "add", "name": "worker-a", "workspace": "share"}},
            ]},
            {"type": "GENERIC", "status": "DONE", "content": "spawned worker-a"},
        ])
        res_swarm = self._pre("swarm", {"action": "kill", "name": "worker-a"})
        self.assertEqual(res_swarm["decision"], "deny")
        self.assertIn("[SUBAGENT-KILL]", res_swarm["reason"])

        # Dirty linked worktree matched by name blocks swarm(kill) even without swarm(add) in transcript
        repo = _init_repo(self.root, "swarm-repo", branch="main")
        wt_dir = self.root / "swarm-repo-worktrees" / "worker-b"
        wt_dir.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(
            ["git", "worktree", "add", "-b", "agent/antigravity/worker-b", str(wt_dir), "main"],
            cwd=repo, check=True, capture_output=True,
        )
        (wt_dir / "uncommitted.txt").write_text("wip\n", encoding="utf-8")
        _write_transcript(self.tx, [
            {"type": "USER_INPUT", "source": "USER_EXPLICIT", "content": "kill worker-b"},
            {"type": "PLANNER_RESPONSE", "tool_calls": [
                {"name": "run_command", "args": {"CommandLine": "git status", "Cwd": str(repo)}},
            ]},
            {"type": "GENERIC", "status": "DONE", "content": "Command exited with code 0."},
        ])
        res_wt_kill = self._pre("swarm", {"action": "kill", "name": "worker-b"})
        self.assertEqual(res_wt_kill["decision"], "deny")
        self.assertIn("[SUBAGENT-KILL]", res_wt_kill["reason"])

        # Verify example Antigravity hooks.json matcher includes manage_subagents|swarm
        example_cfg = json.loads(
            (Path(__file__).resolve().parent / "hooks.antigravity.example.json").read_text(encoding="utf-8")
        )
        matcher = example_cfg["hooks"]["PreToolUse"][0]["matcher"]
        self.assertIn("manage_subagents", matcher)
        self.assertIn("swarm", matcher)


class CodexModeTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name).resolve()
        self.state_dir = self.root / "state"
        self.ident = {"session_id": "s1", "turn_id": "t1"}

    def _send(self, event: str, **kwargs) -> dict:
        return g.handle(dict(self.ident, hook_event_name=event, **kwargs), state_dir=self.state_dir)

    def test_codex_worktree_privacy_attribution_and_prune(self) -> None:
        repo = _init_repo(self.root, "private-repo-999", branch="main")
        patch_cmd = f"*** Begin Patch\n*** Update File: {repo / 'README.md'}\n@@\n-initial\n+next\n*** End Patch"

        # Protected branch blocked
        self._send("UserPromptSubmit", prompt="Update README")
        res_main = self._send("PreToolUse", tool_name="apply_patch", tool_input={"command": patch_cmd}, cwd=str(repo))
        self.assertEqual(res_main["hookSpecificOutput"]["permissionDecision"], "deny")
        self.assertIn("[GIT-WORKTREE]", res_main["hookSpecificOutput"]["permissionDecisionReason"])

        # Task branch clean -> allowed on 1st and 2nd edit (when dirty)
        subprocess.run(["git", "checkout", "-b", "codex/secret-branch-999"], cwd=repo, check=True, capture_output=True)
        self.assertEqual(self._send("PreToolUse", tool_name="apply_patch", tool_input={"command": patch_cmd}, cwd=str(repo)), {})
        (repo / "README.md").write_text("dirty\n", encoding="utf-8")
        self.ident["turn_id"] = "t2"
        self._send("UserPromptSubmit", prompt="Update again")
        self.assertEqual(self._send("PreToolUse", tool_name="apply_patch", tool_input={"command": patch_cmd}, cwd=str(repo)), {})

        # SQLite privacy: no raw repo/branch names stored
        raw_db = (self.state_dir / "guard.sqlite3").read_bytes()
        self.assertNotIn(b"private-repo-999", raw_db)
        self.assertNotIn(b"secret-branch-999", raw_db)

        # Fresh session blocked on dirty repo until START_WORK_STATUS=ready
        self.ident = {"session_id": "s2", "turn_id": "t1"}
        self._send("UserPromptSubmit", prompt="Edit")
        res_dirty = self._send("PreToolUse", tool_name="apply_patch", tool_input={"command": patch_cmd}, cwd=str(repo))
        self.assertEqual(res_dirty["hookSpecificOutput"]["permissionDecision"], "deny")
        self._send(
            "PostToolUse",
            tool_name="Bash",
            tool_input={"command": "start-work.sh"},
            tool_response=f"START_WORK_STATUS=ready\nSTART_WORK_REPO={repo}\nSTART_WORK_BRANCH=codex/secret-branch-999\n",
        )
        self.assertEqual(self._send("PreToolUse", tool_name="apply_patch", tool_input={"command": patch_cmd}, cwd=str(repo)), {})

        # Commit trailer & worktree prune
        res_attr = self._send("PreToolUse", tool_name="Bash", tool_input={"command": "git commit -m 'save'"})
        self.assertEqual(res_attr["hookSpecificOutput"]["permissionDecision"], "deny")
        self.assertIn("[GIT-ATTR]", res_attr["hookSpecificOutput"]["permissionDecisionReason"])
        self.assertEqual(
            self._send(
                "PreToolUse",
                tool_name="Bash",
                tool_input={"command": "git commit --trailer 'Co-Authored-By: Codex <noreply@openai.com>' -m 'save'"},
            ),
            {},
        )
        # Peer agent trailers (Antigravity, Claude) are accepted on active commits without [no-trailer]
        self.assertEqual(
            self._send(
                "PreToolUse",
                tool_name="Bash",
                tool_input={"command": "git commit --trailer 'Co-Authored-By: Antigravity <noreply@google.com>' -m 'save'"},
            ),
            {},
        )
        self.assertEqual(
            self._send(
                "PreToolUse",
                tool_name="Bash",
                tool_input={"command": "git commit --trailer 'Co-Authored-By: Claude <noreply@anthropic.com>' -m 'save claude'"},
            ),
            {},
        )
        # Custom GIT_GUARD_ALLOWED_TRAILERS override
        with patch.dict(os.environ, {"GIT_GUARD_ALLOWED_TRAILERS": "Co-Authored-By: CustomBot <bot@example.com>"}):
            self.assertEqual(
                self._send(
                    "PreToolUse",
                    tool_name="Bash",
                    tool_input={"command": "git commit --trailer 'Co-Authored-By: CustomBot <bot@example.com>' -m 'save'"},
                ),
                {},
            )
        res_prune = self._send("PreToolUse", tool_name="Bash", tool_input={"command": "git worktree prune"})
        self.assertEqual(res_prune["hookSpecificOutput"]["permissionDecision"], "deny")
        self.assertIn("[SANDBOX-WT]", res_prune["hookSpecificOutput"]["permissionDecisionReason"])
        self.assertEqual(
            self._send(
                "PreToolUse",
                tool_name="Bash",
                tool_input={"command": "git worktree prune", "sandbox_permissions": "require_escalated"},
            ),
            {},
        )


class PreCommitSampleTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name).resolve()
        self.repo_root = Path(__file__).resolve().parents[2]
        self.sample = self.repo_root / "governance" / "layer-4-hooks" / "git-hooks" / "pre-commit.sample"
        self.cli_dir = self.repo_root / "skills" / "clean-worktree-guard" / "scripts"

    def test_pre_commit_sample_public_and_private_config(self) -> None:
        self.assertEqual(subprocess.run(["sh", "-n", str(self.sample)], check=False).returncode, 0)
        self.assertEqual(subprocess.run(["bash", "-n", str(self.sample)], check=False).returncode, 0)

        repo = _init_repo(self.root, "hook-demo", branch="main")
        scripts_dir = repo / "scripts"
        scripts_dir.mkdir(parents=True, exist_ok=True)
        shutil.copy2(self.cli_dir / "agent-git", scripts_dir / "agent-git")
        shutil.copy2(self.cli_dir / "agent_git_lib.py", scripts_dir / "agent_git_lib.py")

        hook = repo / ".git" / "hooks" / "pre-commit"
        shutil.copy2(self.sample, hook)
        hook.chmod(0o755)

        fake_checker = self.root / "fail-checker"
        fake_checker.write_text("#!/usr/bin/env sh\nexit 99\n", encoding="utf-8")
        fake_checker.chmod(0o755)

        # 1. Public default (repo with remote) blocks staged host path via built-in fallback when external checker is absent
        subprocess.run(["git", "remote", "add", "origin", "https://example.com/hook-demo.git"], cwd=repo, check=True)
        (repo / "docs").mkdir()
        synthetic_host_path = "/" + "Users/" + "alice/local.md"
        (repo / "docs" / "note.md").write_text(f"path: {synthetic_host_path}\n", encoding="utf-8")
        subprocess.run(["git", "add", "docs/note.md"], cwd=repo, check=True)
        env_no_ext = {**os.environ, "CLEAN_TREE_POLICY_CHECKER": str(self.root / "missing-checker")}
        res_pub = subprocess.run([str(hook)], cwd=repo, env=env_no_ext, capture_output=True, text=True, check=False)
        self.assertEqual(res_pub.returncode, 1)
        self.assertIn("Local absolute host path", res_pub.stderr)

        # 1b. Explicitly configured CLEAN_TREE_POLICY_CHECKER runs and its veto (exit 99) is preserved
        env_ext = {**os.environ, "CLEAN_TREE_POLICY_CHECKER": str(fake_checker)}
        res_ext = subprocess.run([str(hook)], cwd=repo, env=env_ext, capture_output=True, text=True, check=False)
        self.assertEqual(res_ext.returncode, 99)

        # 2. Private mode (hooks.checkPublicPaths=false) skips external checker and allows host path
        subprocess.run(["git", "config", "--local", "hooks.checkPublicPaths", "false"], cwd=repo, check=True)
        env_with_ext = {**os.environ, "CLEAN_TREE_POLICY_CHECKER": str(fake_checker)}
        res_priv = subprocess.run([str(hook)], cwd=repo, env=env_with_ext, capture_output=True, text=True, check=False)
        self.assertEqual(res_priv.returncode, 0, res_priv.stdout + res_priv.stderr)

        # 3. Private mode still blocks forbidden generated artifacts (.DS_Store)
        (repo / ".DS_Store").write_bytes(b"junk")
        subprocess.run(["git", "add", "-f", ".DS_Store"], cwd=repo, check=True)
        res_ds = subprocess.run([str(hook)], cwd=repo, env=env_with_ext, capture_output=True, text=True, check=False)
        self.assertEqual(res_ds.returncode, 1)
        self.assertIn("Forbidden generated artifact", res_ds.stderr)


class BranchDeleteReadonlyAndStopReminderTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name).resolve()
        self.tx = self.root / "transcript.jsonl"
        self.artifacts = self.root / "artifacts"
        self.artifacts.mkdir()
        self.state_dir = self.root / "state"

    def test_is_readonly_agent_git_tokens_rejects_mutating_doctor_flag(self) -> None:
        self.assertTrue(g.is_readonly_agent_git_tokens(["agent-git", "status"]))
        self.assertTrue(g.is_readonly_agent_git_tokens(["agent-git", "status", "--repo", "/tmp/r", "--json", "--no-conflicts"]))
        self.assertTrue(g.is_readonly_agent_git_tokens(["agent-git", "summary", "--check-remote", "--check-prs"]))
        self.assertTrue(g.is_readonly_agent_git_tokens(["agent-git", "doctor", "--repo=/tmp/r", "--json"]))
        self.assertTrue(g.is_readonly_agent_git_tokens(["agent-git", "--help"]))
        self.assertTrue(g.is_readonly_agent_git_tokens(["python3", "-B", "/path/inspect-branches.py"]))
        self.assertTrue(g.is_readonly_agent_git_tokens(["python3", "-B", "/path/inspect-branches.py", "--repo", ".", "--base", "main", "--local-only"]))
        self.assertFalse(g.is_readonly_agent_git_tokens(["agent-git", "doctor", "--apply-recommended-git-config"]))
        self.assertFalse(g.is_readonly_agent_git_tokens(["agent-git", "doctor", "--json", "--apply-recommended-git-config"]))
        self.assertFalse(g.is_readonly_agent_git_tokens(["agent-git", "status", "--unknown-flag"]))
        self.assertFalse(g.is_readonly_agent_git_tokens(["agent-git", "close", "--branch", "codex/x"]))

    def test_lift_above_dot_git(self) -> None:
        self.assertEqual(g.lift_above_dot_git(Path("/repo/.git/hooks/pre-commit")), Path("/repo"))
        self.assertEqual(g.lift_above_dot_git(Path("/repo/src/a.py")), Path("/repo/src/a.py"))

    def test_branch_delete_guard_antigravity_and_codex(self) -> None:
        _write_transcript(self.tx, [{"type": "USER_INPUT", "source": "USER_EXPLICIT", "content": "Clean up"}])
        res = g.handle({
            "hookEventName": "PreToolUse",
            "transcriptPath": str(self.tx),
            "artifactDirectoryPath": str(self.artifacts),
            "toolCall": {"name": "run_command", "args": {"CommandLine": "git branch -d agent/antigravity/foo"}},
        })
        self.assertEqual(res["decision"], "deny")
        self.assertIn("[GIT-BRANCH-DELETE]", res["reason"])

        # Non-task branch is allowed
        res_other = g.handle({
            "hookEventName": "PreToolUse",
            "transcriptPath": str(self.tx),
            "artifactDirectoryPath": str(self.artifacts),
            "toolCall": {"name": "run_command", "args": {"CommandLine": "git branch -d feature/demo"}},
        })
        self.assertEqual(res_other["decision"], "allow")

        # Override allows direct delete for current turn
        _write_transcript(self.tx, [{"type": "USER_INPUT", "source": "USER_EXPLICIT", "content": "[allow-branch-delete] ok"}])
        res_ok = g.handle({
            "hookEventName": "PreToolUse",
            "transcriptPath": str(self.tx),
            "artifactDirectoryPath": str(self.artifacts),
            "toolCall": {"name": "run_command", "args": {"CommandLine": "git branch -D codex/old"}},
        })
        self.assertEqual(res_ok["decision"], "allow")

        # Codex mode
        base = {"session_id": "s1", "turn_id": "t1"}
        g.handle({**base, "hook_event_name": "UserPromptSubmit", "prompt": "delete"}, state_dir=self.state_dir)
        res_c = g.handle({
            **base,
            "hook_event_name": "PreToolUse",
            "tool_name": "Bash",
            "tool_input": {"command": "git branch -d codex/old"},
        }, state_dir=self.state_dir)
        self.assertEqual(res_c["hookSpecificOutput"]["permissionDecision"], "deny")
        self.assertIn("[GIT-BRANCH-DELETE]", res_c["hookSpecificOutput"]["permissionDecisionReason"])

    def test_stop_uncommitted_reminder_antigravity_and_codex(self) -> None:
        repo = _init_repo(self.root, "dirty-repo", branch="main")
        subprocess.run(["git", "checkout", "-b", "agent/antigravity/demo"], cwd=repo, check=True, capture_output=True)
        (repo / "README.md").write_text("edited\n", encoding="utf-8")

        _write_transcript(self.tx, [
            {"type": "USER_INPUT", "source": "USER_EXPLICIT", "content": "Edit file"},
            {"type": "PLANNER_RESPONSE", "tool_calls": [{"name": "edit_file", "args": {"Path": str(repo / "README.md")}}]},
            {"type": "GENERIC", "status": "DONE", "content": "Made 1 replacement"},
        ])
        res_stop = g.handle({
            "hookEventName": "Stop",
            "transcriptPath": str(self.tx),
            "artifactDirectoryPath": str(self.artifacts),
        })
        self.assertIn("[GIT-UNCOMMITTED]", res_stop.get("systemMessage", ""))

        # [keep-dirty] suppresses reminder
        _write_transcript(self.tx, [
            {"type": "USER_INPUT", "source": "USER_EXPLICIT", "content": "Оставь как черновик [keep-dirty]"},
            {"type": "PLANNER_RESPONSE", "tool_calls": [{"name": "edit_file", "args": {"Path": str(repo / "README.md")}}]},
            {"type": "GENERIC", "status": "DONE", "content": "Made 1 replacement"},
        ])
        self.assertEqual(g.handle({
            "hookEventName": "Stop",
            "transcriptPath": str(self.tx),
            "artifactDirectoryPath": str(self.artifacts),
        }), {})

        # Codex Stop reminder after admitted apply_patch
        base = {"session_id": "s2", "turn_id": "t2", "cwd": str(repo)}
        g.handle({**base, "hook_event_name": "UserPromptSubmit", "prompt": "edit"}, state_dir=self.state_dir)
        g.handle({
            **base,
            "hook_event_name": "PostToolUse",
            "tool_name": "Bash",
            "tool_response": f"START_WORK_STATUS=ready\nSTART_WORK_REPO={repo}\nSTART_WORK_BRANCH=agent/antigravity/demo\n",
        }, state_dir=self.state_dir)
        res_c_stop = g.handle({**base, "hook_event_name": "Stop"}, state_dir=self.state_dir)
        self.assertIn("[GIT-UNCOMMITTED]", res_c_stop.get("systemMessage", ""))


if __name__ == "__main__":
    unittest.main(verbosity=2)
