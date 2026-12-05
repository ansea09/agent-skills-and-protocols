#!/usr/bin/env python3
"""Unit tests for portable Layer 4 git_worktree_guard.py."""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import git_worktree_guard as g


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

        # Peer agent trailer (Codex) is accepted without [no-trailer]; unknown trailer stays blocked
        res_peer = self._pre("run_command", {
            "CommandLine": 'git commit --trailer "Co-Authored-By: Codex <noreply@openai.com>" -m "chore: save codex"'
        })
        self.assertEqual(res_peer["decision"], "allow")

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
        # Peer agent trailer (Antigravity) is accepted without [no-trailer]
        self.assertEqual(
            self._send(
                "PreToolUse",
                tool_name="Bash",
                tool_input={"command": "git commit --trailer 'Co-Authored-By: Antigravity <noreply@google.com>' -m 'save'"},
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


if __name__ == "__main__":
    unittest.main(verbosity=2)
