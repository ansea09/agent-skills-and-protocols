#!/usr/bin/env python3
"""Portable Layer 4 Git Worktree & Commit Attribution Guard.

Supports both Antigravity (`hookEventName`, `toolCall`) and Codex
(`hook_event_name`, `tool_name`, `tool_input`) JSON hook payloads over stdin/stdout.

Guardrails enforced:
- [GIT-WORKTREE] (2A-baseline): blocks first file edit in a Git repository when
  on a protected branch, in detached HEAD, or in a pre-existing dirty worktree.
- [GIT-ATTR]: blocks `git commit` without a required `Co-Authored-By` trailer.
- [SANDBOX-WT] (P1): blocks `git worktree prune` inside a sandbox unless
  `--dry-run` / `-n` or sandbox escalation is used.
- [GIT-BRANCH-DELETE]: blocks direct `git branch -d/-D/--delete` on managed
  task branches (`agent/*`, `codex/*`), advising `agent-git close` unless
  overridden via `[allow-branch-delete]`.
- [GIT-UNCOMMITTED]: soft `Stop` reminder when a mutated task repository still
  has uncommitted changes (unless `[keep-dirty]` / `черновик` is specified).
- [SUBAGENT-KILL] (optional, `manage_subagents|swarm`): blocks `kill` / `kill_all`
  for isolated (`branch`/`share`) subagents or dirty/unmerged worker worktrees
  until integrated or overridden via `[allow-kill-worktree]`.

No external dependencies (Python 3.9+ standard library only).
Codex state persists only SHA-256 digests and boolean flags (never raw paths or prompts).
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import sqlite3
import subprocess
import sys
import time
from typing import Any

DEFAULT_ANTIGRAVITY_TRAILER = "Co-Authored-By: Antigravity <noreply@google.com>"
DEFAULT_CODEX_TRAILER = "Co-Authored-By: Codex <noreply@openai.com>"
DEFAULT_CLAUDE_TRAILER = "Co-Authored-By: Claude <noreply@anthropic.com>"
DEFAULT_ALLOWED_TRAILERS: tuple[str, ...] = (
    DEFAULT_ANTIGRAVITY_TRAILER,
    DEFAULT_CODEX_TRAILER,
    DEFAULT_CLAUDE_TRAILER,
)
MANAGED_BRANCH_RE = re.compile(r"^(?:agent/[a-z0-9][a-z0-9._-]*/.+|codex/.+)$")

PROTECTED_BRANCHES = frozenset({"main", "master", "trunk", "release", "production"})
ANTIGRAVITY_MUTATING_TOOLS = frozenset({
    "edit_file",
    "write_file",
    "write_to_file",
    "replace_file_content",
    "multi_replace_file_content",
})
GIT_GLOBAL_VALUE_FLAGS = frozenset({
    "-C", "-c", "--git-dir", "--work-tree", "--namespace",
    "--super-prefix", "--config-env", "--exec-path",
})
SHELL_SEGMENT_OPS = frozenset({"&&", "||", ";", "|", "&", "\n"})

NO_TRAILER_RE = re.compile(r"(?i)(?:\[no-trailer\]|\bбез\s+трейлера\b)")
ALLOW_PRUNE_RE = re.compile(r"(?i)(?:\[allow-prune\]|\bразреши\s+worktree\s+prune\b)")
ALLOW_MAIN_EDIT_RE = re.compile(
    r"(?i)(?:\[allow-main-edit\]|\bпрямо\s+в\s+(?:main|master)\b)"
)
ALLOW_DIRTY_RE = re.compile(r"(?i)(?:\[allow-dirty\]|\bразреши\s+грязное\s+дерево\b)")
ALLOW_KILL_WORKTREE_RE = re.compile(
    r"(?i)(?:\[allow[-_\s]?kill[-_\s]?worktree\]|\bразреши\s+удалить\s+worktree\b)"
)
ALLOW_BRANCH_DELETE_RE = re.compile(
    r"(?i)(?:\[allow[-_\s]?branch[-_\s]?delete\]|\bразреши\s+удалени\w*\s+ветк\w*\b)"
)
SKIP_UNCOMMITTED_REMINDER_RE = re.compile(
    r"(?i)(?:\[(?:keep[-_\s]?dirty|no[-_\s]?commit[-_\s]?reminder)\]|"
    r"\b(?:черновик|не\s+коммить|без\s+коммита|оставь\s+(?:незакоммиченн\w*|как\s+черновик))\b)"
)

READONLY_AGENT_GIT_SUBCOMMANDS = frozenset({"status", "summary", "doctor", "-h", "--help"})
_AGENT_GIT_VALUE_FLAGS = frozenset({"--repo", "--base", "--cleanup-base", "--prefix", "--runtime", "--format"})
_AGENT_GIT_SUBCOMMAND_BOOL_FLAGS: dict[str, frozenset[str]] = {
    "status": frozenset({"--no-conflicts", "--json", "-h", "--help"}),
    "summary": frozenset({"--check-remote", "--check-prs", "--json", "-h", "--help"}),
    "doctor": frozenset({"--json", "-h", "--help"}),
}
_AGENT_GIT_SUBCOMMAND_VALUE_FLAGS: dict[str, frozenset[str]] = {
    "status": frozenset({"--repo", "--base"}),
    "summary": frozenset({"--repo"}),
    "doctor": frozenset({"--repo"}),
}
_BRANCH_DELETE_VALUE_FLAGS = frozenset({
    "--format", "--sort", "--color", "--abbrev",
    "--contains", "--no-contains", "--merged", "--no-merged", "--points-at",
})

ISOLATED_WORKSPACES = frozenset({"branch", "share"})
SUBAGENT_CONVERSATION_ID_RE = re.compile(
    r"(?:conversation[_-]?id|conversationId)[\"'` :=]+([A-Za-z0-9][A-Za-z0-9._-]{3,})",
    re.IGNORECASE,
)
INTEGRATION_CMD_RE = re.compile(
    r"(?:^|[;&|\n])\s*(?:[^\s;|&]*/)?git(?:\s+[^\n;|&]+)?\s+(?:merge|cherry-pick|rebase|pull|am|apply)\b"
)

GIT_COMMIT_CANDIDATE_RE = re.compile(r"(?:^|[\s;&|(])git(?:\s+[^\n;&|]+)?\s+commit(?:\s|$)")
GIT_WORKTREE_PRUNE_RE = re.compile(
    r"(?:^|[\s;&|(])git(?:\s+[^\n;&|]+)?\s+worktree\s+prune(?:\s|$)"
)


def digest(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode("utf-8")).hexdigest()


def _default_state_dir() -> Path:
    env_dir = os.environ.get("GIT_GUARD_STATE_DIR", "").strip()
    if env_dir:
        return Path(env_dir).expanduser()
    xdg = os.environ.get("XDG_STATE_HOME", "").strip()
    base = Path(xdg).expanduser() if xdg else (Path.home() / ".local" / "state")
    return base / "git-worktree-guard"


def _exempt_git_repos() -> set[str]:
    result: set[str] = set()
    extra = os.environ.get("GIT_GUARD_EXEMPT_REPOS", "")
    for item in extra.split(os.pathsep):
        item = item.strip()
        if not item:
            continue
        try:
            result.add(os.path.realpath(os.path.expanduser(item)))
        except OSError:
            result.add(item)
    return result


def _is_path_inside(path_str: str, parent_str: str) -> bool:
    if not path_str or not parent_str:
        return False
    try:
        target = Path(path_str).resolve()
        parent = Path(parent_str).resolve()
        return target == parent or parent in target.parents
    except OSError:
        return False


def _nearest_existing_dir(path_str: str) -> Path | None:
    try:
        p = Path(path_str).expanduser()
        if not p.is_absolute():
            p = Path.cwd() / p
        cur = p if p.is_dir() else p.parent
        while not cur.exists() and cur != cur.parent:
            cur = cur.parent
        return cur if cur.is_dir() else None
    except OSError:
        return None


def lift_above_dot_git(path: Path) -> Path:
    """If path is or lies inside a `.git` segment, return its parent above `.git`."""
    parts = path.parts
    for idx, part in enumerate(parts):
        if part == ".git":
            return Path("/") if idx == 0 else Path(*parts[:idx])
    return path


def _git_probe_dir(path_str: str) -> Path | None:
    cur = _nearest_existing_dir(path_str)
    if cur is None:
        return None
    cur = lift_above_dot_git(cur)
    while not cur.exists() and cur != cur.parent:
        cur = cur.parent
    return cur if cur.is_dir() else None


def is_readonly_agent_git_tokens(tokens: list[str]) -> bool:
    """Return True only for strictly read-only `agent-git` calls or `inspect-branches.py`."""
    if not tokens:
        return False
    idx = 0
    while idx < len(tokens) and re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", tokens[idx]):
        idx += 1
    if idx >= len(tokens):
        return False

    head = Path(tokens[idx]).name
    rest = tokens[idx + 1 :]
    if head in ("python", "python3"):
        pos = 0
        while pos < len(rest) and rest[pos].startswith("-"):
            if rest[pos] in ("-c", "-m"):
                return False
            pos += 1
        if pos >= len(rest):
            return False
        head = Path(rest[pos]).name
        rest = rest[pos + 1 :]

    if head == "inspect-branches.py":
        return True
    if head != "agent-git":
        return False

    pos = 0
    while pos < len(rest):
        tok = rest[pos]
        if tok in ("-h", "--help"):
            return True
        if tok in ("status", "summary", "doctor"):
            sub = tok
            tail = rest[pos + 1 :]
            bool_flags = _AGENT_GIT_SUBCOMMAND_BOOL_FLAGS[sub]
            val_flags = _AGENT_GIT_SUBCOMMAND_VALUE_FLAGS[sub]
            t_idx = 0
            while t_idx < len(tail):
                arg = tail[t_idx]
                if arg in bool_flags:
                    t_idx += 1
                    continue
                if arg in val_flags:
                    if t_idx + 1 >= len(tail):
                        return False
                    t_idx += 2
                    continue
                if any(arg.startswith(f + "=") for f in val_flags):
                    t_idx += 1
                    continue
                return False
            return True
        if tok in _AGENT_GIT_VALUE_FLAGS:
            if pos + 1 >= len(rest):
                return False
            pos += 2
            continue
        if any(tok.startswith(flag + "=") for flag in _AGENT_GIT_VALUE_FLAGS):
            pos += 1
            continue
        return False
    return False


def _is_branch_delete_flag(arg: str) -> bool:
    if arg in ("-d", "-D", "--delete"):
        return True
    if arg.startswith("-") and not arg.startswith("--") and len(arg) > 2:
        chars = set(arg[1:])
        return bool(chars & {"d", "D"}) and chars <= {"d", "D", "f", "r", "q", "v"}
    return False


def extract_direct_task_branch_deletes(tokens: list[str]) -> list[str]:
    """Return managed task branch names (`agent/*`, `codex/*`) targeted by `git branch -d/-D/--delete`."""
    sub, sub_args, _ = _extract_git_subcommand(tokens)
    if sub != "branch":
        return []
    has_delete = False
    positionals: list[str] = []
    i = 0
    after_dd = False
    while i < len(sub_args):
        arg = sub_args[i]
        if after_dd:
            positionals.append(arg)
            i += 1
            continue
        if arg == "--":
            after_dd = True
            i += 1
            continue
        if _is_branch_delete_flag(arg):
            has_delete = True
            i += 1
            continue
        if arg in _BRANCH_DELETE_VALUE_FLAGS:
            i += 2
            continue
        if arg.startswith("-"):
            i += 1
            continue
        positionals.append(arg)
        i += 1
    if not has_delete:
        return []
    return [b for b in positionals if MANAGED_BRANCH_RE.match(b)]


def check_git_branch_delete(cmd: str, *, allow_branch_delete: bool) -> str:
    if os.environ.get("GIT_GUARD_STRICT_BRANCH_DELETE") == "0" or allow_branch_delete:
        return ""
    if not cmd or "branch" not in cmd or "git" not in cmd:
        return ""
    try:
        for seg in _split_shell_segments(cmd):
            targets = extract_direct_task_branch_deletes(seg)
            if targets:
                names = ", ".join(f"`{b}`" for b in targets)
                return (
                    f"[GIT-BRANCH-DELETE] Blocked direct `git branch -d/-D` on task branch(es) {names}. "
                    "Use `agent-git close --branch <branch> --tip <SHA>` for guarded closure "
                    "or pass `[allow-branch-delete]` for this turn."
                )
    except ValueError:
        return ""
    return ""


def _find_dirty_repos(paths: list[str]) -> list[tuple[str, str]]:
    exempt = _exempt_git_repos()
    checked: set[str] = set()
    dirty: list[tuple[str, str]] = []
    for raw_path in paths:
        probe = _git_probe_dir(raw_path)
        if probe is None:
            continue
        try:
            top = _run_git_check(probe, "rev-parse", "--show-toplevel")
            if top.returncode != 0:
                continue
            repo_root = os.path.realpath(top.stdout.strip())
            if not repo_root or repo_root in checked or repo_root in exempt:
                continue
            checked.add(repo_root)
            st = _run_git_check(Path(repo_root), "status", "--porcelain=v1", "--untracked-files=all")
            if st.returncode == 0 and st.stdout.strip():
                sym = _run_git_check(Path(repo_root), "symbolic-ref", "--quiet", "--short", "HEAD")
                branch = sym.stdout.strip() if sym.returncode == 0 else "detached HEAD"
                dirty.append((repo_root, branch))
        except (OSError, subprocess.SubprocessError):
            continue
    return dirty


def format_uncommitted_reminder(dirty: list[tuple[str, str]]) -> str:
    if not dirty:
        return ""
    parts = ", ".join(f"`{Path(repo).name}` (`{branch}`)" for repo, branch in dirty)
    return (
        f"[GIT-UNCOMMITTED] Uncommitted changes remain in {parts}. "
        "Commit via `agent-git commit` or explicitly report intentional drafts to the user "
        "(suppress with `[keep-dirty]`)."
    )


def _run_git_check(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env["GIT_OPTIONAL_LOCKS"] = "0"
    env["GIT_TERMINAL_PROMPT"] = "0"
    return subprocess.run(
        ["git", "-C", str(cwd), *args],
        capture_output=True,
        text=True,
        timeout=3,
        env=env,
        check=False,
    )


def _split_shell_segments(command: str) -> list[list[str]]:
    lexer = shlex.shlex(command, posix=True, punctuation_chars=";&|")
    lexer.whitespace_split = True
    lexer.commenters = "#"
    lexer.whitespace = " \t\r"
    segments: list[list[str]] = []
    current: list[str] = []
    for token in lexer:
        if token in SHELL_SEGMENT_OPS or token.startswith(("\n", ";", "&", "|")):
            if current:
                segments.append(current)
                current = []
        else:
            current.append(token)
    if current:
        segments.append(current)
    return segments


def _extract_git_subcommand(tokens: list[str]) -> tuple[str | None, list[str], str | None]:
    idx = 0
    while idx < len(tokens) and re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", tokens[idx]):
        idx += 1
    if idx >= len(tokens):
        return None, [], None
    if os.path.basename(tokens[idx]) != "git":
        return None, [], None
    idx += 1
    git_dir_arg: str | None = None
    while idx < len(tokens):
        tok = tokens[idx]
        if tok == "--":
            idx += 1
            break
        if tok in GIT_GLOBAL_VALUE_FLAGS:
            if tok == "-C" and idx + 1 < len(tokens):
                git_dir_arg = tokens[idx + 1]
            idx += 2
            continue
        if tok.startswith("-C") and len(tok) > 2:
            git_dir_arg = tok[2:]
            idx += 1
            continue
        if any(tok.startswith(flag + "=") for flag in GIT_GLOBAL_VALUE_FLAGS):
            idx += 1
            continue
        if tok.startswith("-"):
            idx += 1
            continue
        return tok, tokens[idx + 1:], git_dir_arg
    return None, [], git_dir_arg


def _allowed_trailers(required_trailer: str) -> tuple[str, ...]:
    raw_extra = os.environ.get("GIT_GUARD_ALLOWED_TRAILERS", "")
    items: list[str] = [required_trailer.strip()]
    if raw_extra.strip():
        for part in re.split(r"[;\n]+", raw_extra):
            part = part.strip()
            if part and part not in items:
                items.append(part)
    else:
        for default_item in DEFAULT_ALLOWED_TRAILERS:
            if default_item not in items:
                items.append(default_item)
    return tuple(items)


def _trailer_matches(
    text: str,
    allowed_trailers: str | tuple[str, ...],
    *,
    line_anchored: bool = True,
) -> bool:
    if not text:
        return False
    trailers = (allowed_trailers,) if isinstance(allowed_trailers, str) else allowed_trailers
    for trailer in trailers:
        cleaned = trailer.strip()
        if not cleaned:
            continue
        if line_anchored:
            pattern = re.compile(r"(?im)^\s*" + re.escape(cleaned) + r"\s*$")
        else:
            pattern = re.compile(re.escape(cleaned), re.IGNORECASE)
        if pattern.search(text):
            return True
    return False


def _commit_segment_needs_trailer(
    commit_args: list[str],
    full_command: str,
    git_dir_arg: str | None,
    cwd: str,
    allowed_trailers: tuple[str, ...],
) -> bool:
    is_amend = False
    has_no_edit = False
    is_dry_run = False
    message_parts: list[str] = []
    message_files: list[str] = []
    trailer_values: list[str] = []
    i = 0
    while i < len(commit_args):
        arg = commit_args[i]
        if arg == "--":
            break
        if arg == "--amend":
            is_amend = True
        elif arg == "--no-edit":
            has_no_edit = True
        elif arg in ("--dry-run", "--short", "--porcelain", "--long"):
            is_dry_run = True
        elif arg in ("-m", "--message") and i + 1 < len(commit_args):
            message_parts.append(commit_args[i + 1])
            i += 1
        elif arg.startswith("--message="):
            message_parts.append(arg.split("=", 1)[1])
        elif arg.startswith("-m") and len(arg) > 2:
            message_parts.append(arg[2:])
        elif arg == "--trailer" and i + 1 < len(commit_args):
            trailer_values.append(commit_args[i + 1])
            i += 1
        elif arg.startswith("--trailer="):
            trailer_values.append(arg.split("=", 1)[1])
        elif arg in ("-F", "--file") and i + 1 < len(commit_args):
            message_files.append(commit_args[i + 1])
            i += 1
        elif arg.startswith("--file="):
            message_files.append(arg.split("=", 1)[1])
        elif arg.startswith("-F") and len(arg) > 2:
            message_files.append(arg[2:])
        i += 1

    if is_dry_run or (is_amend and has_no_edit and not message_parts and not message_files):
        return False
    for val in trailer_values:
        if _trailer_matches(val, allowed_trailers):
            return False
    for part in message_parts:
        if _trailer_matches(part, allowed_trailers):
            return False
    for msg_file in message_files:
        if msg_file == "-":
            if _trailer_matches(full_command, allowed_trailers, line_anchored=False):
                return False
            continue
        try:
            p = Path(msg_file).expanduser()
            if not p.is_absolute():
                base = git_dir_arg or cwd
                if base:
                    p = Path(base).expanduser() / p
            if p.is_file() and _trailer_matches(
                p.read_text(encoding="utf-8", errors="replace"), allowed_trailers
            ):
                return False
        except (OSError, RuntimeError, ValueError):
            pass
    return True


def check_sandbox_worktree_prune(
    cmd: str,
    *,
    escalated: bool,
    allow_prune: bool,
) -> str:
    if os.environ.get("GIT_GUARD_ALLOW_PRUNE") == "1" or allow_prune or escalated:
        return ""
    if not cmd or "worktree" not in cmd or "prune" not in cmd:
        return ""
    reason = (
        "[SANDBOX-WT] Blocked `git worktree prune` inside sandbox (external worktrees may appear "
        "prunable). Use `--dry-run`, run outside the sandbox, or pass `[allow-prune]`."
    )
    try:
        for seg in _split_shell_segments(cmd):
            sub, sub_args, _ = _extract_git_subcommand(seg)
            if sub == "worktree" and sub_args and sub_args[0] == "prune":
                if not (set(sub_args[1:]) & {"-n", "--dry-run"}):
                    return reason
        return ""
    except ValueError:
        if GIT_WORKTREE_PRUNE_RE.search(cmd) and not re.search(
            r"(?:^|\s)(?:-n|--dry-run)(?:\s|$)", cmd
        ):
            return reason
        return ""


def check_git_commit_attribution(
    cmd: str,
    *,
    cwd: str,
    required_trailer: str,
    no_trailer: bool,
    allowed_trailers: tuple[str, ...] | None = None,
) -> str:
    if os.environ.get("GIT_GUARD_STRICT_COMMIT_TRAILER") == "0" or no_trailer:
        return ""
    if not cmd or "commit" not in cmd or "git" not in cmd:
        return ""
    accepted = allowed_trailers or _allowed_trailers(required_trailer)
    reason = (
        f"[GIT-ATTR] Commit must include a valid agent trailer (default `{required_trailer}`; "
        f'pass `--trailer "{required_trailer}"` or include it in `-m`/`-F`). '
        "To skip explicitly for this turn, add `[no-trailer]`."
    )
    try:
        for seg in _split_shell_segments(cmd):
            sub, sub_args, git_dir_arg = _extract_git_subcommand(seg)
            if sub == "commit":
                if _commit_segment_needs_trailer(
                    sub_args, cmd, git_dir_arg, cwd, accepted
                ):
                    return reason
        return ""
    except ValueError:
        if GIT_COMMIT_CANDIDATE_RE.search(cmd) and not _trailer_matches(
            cmd, accepted, line_anchored=False
        ):
            return reason
        return ""
    except Exception as exc:
        if GIT_COMMIT_CANDIDATE_RE.search(cmd):
            return (
                f"[GIT-ATTR-ERROR] Commit trailer check failed ({type(exc).__name__}). "
                f'Use `--trailer "{required_trailer}"` or `[no-trailer]`.'
            )
        return ""


def check_git_worktree_edit_guard(
    paths: list[str],
    *,
    admitted_map: dict[str, str],
    allow_main: bool,
    allow_dirty: bool,
) -> tuple[str, dict[str, str]]:
    if os.environ.get("GIT_GUARD_STRICT_GIT") == "0" or not paths:
        return "", {}
    exempt = _exempt_git_repos()
    checked: set[str] = set()
    to_admit: dict[str, str] = {}

    for target_path in paths:
        probe_dir = _git_probe_dir(target_path)
        if probe_dir is None:
            continue
        try:
            top = _run_git_check(probe_dir, "rev-parse", "--show-toplevel")
        except (OSError, subprocess.SubprocessError) as exc:
            return (
                f"[GIT-WORKTREE-ERROR] Failed to inspect Git repository for `{target_path}` "
                f"({type(exc).__name__}).",
                {},
            )
        if top.returncode != 0:
            if "not a git repository" in (top.stderr or "").lower():
                continue
            return (
                f"[GIT-WORKTREE-ERROR] `git rev-parse` failed for `{target_path}`: "
                f"{(top.stderr or '').strip() or f'exit {top.returncode}'}.",
                {},
            )

        repo_root = os.path.realpath(top.stdout.strip())
        if not repo_root or repo_root in checked:
            continue
        checked.add(repo_root)
        if repo_root in exempt:
            continue

        try:
            sym = _run_git_check(Path(repo_root), "symbolic-ref", "--quiet", "--short", "HEAD")
        except (OSError, subprocess.SubprocessError) as exc:
            return (
                f"[GIT-WORKTREE-ERROR] Failed to read current branch ({type(exc).__name__}).",
                {},
            )
        branch = sym.stdout.strip() if sym.returncode == 0 else ""

        if not branch and not allow_main:
            return (
                "[GIT-WORKTREE] Blocked file edit in `detached HEAD`. "
                "Create/select a task branch via `start-work.sh --slug <task-slug>` "
                "or pass `[allow-main-edit]`.",
                {},
            )
        if branch in PROTECTED_BRANCHES and not allow_main:
            return (
                f"[GIT-WORKTREE] Blocked direct file edit on protected branch `{branch}`. "
                "Create a task branch `agent/<runtime>/<slug>` via `agent-git start --slug <slug>` "
                "or pass `[allow-main-edit]`.",
                {},
            )
        if not MANAGED_BRANCH_RE.match(branch) and admitted_map.get(digest(repo_root)) != digest(branch) and not allow_main:
            return (
                f"[GIT-WORKTREE] Blocked first edit on non-task branch `{branch}`. "
                "Start a managed branch `agent/<runtime>/<slug>` via `agent-git start --slug <slug>` "
                "or pass `[allow-main-edit]`.",
                {},
            )

        repo_key = digest(repo_root)
        branch_key = digest(branch)
        if admitted_map.get(repo_key) != branch_key and not allow_dirty:
            try:
                st = _run_git_check(Path(repo_root), "status", "--porcelain=v1", "--untracked-files=all")
            except (OSError, subprocess.SubprocessError) as exc:
                return (
                    f"[GIT-WORKTREE-ERROR] Failed to check clean worktree ({type(exc).__name__}).",
                    {},
                )
            if st.returncode != 0:
                return (
                    f"[GIT-WORKTREE-ERROR] `git status` exited with {st.returncode}.",
                    {},
                )
            if st.stdout.strip():
                return (
                    f"[GIT-WORKTREE] Blocked first edit on `{branch or 'detached HEAD'}`: "
                    "worktree already has uncommitted changes. Inspect `git status`, "
                    "use a clean worktree, or pass `[allow-dirty]`.",
                    {},
                )
        to_admit[repo_key] = branch_key

    return "", to_admit


# ---------------------------------------------------------------------------
# Antigravity adapter
# ---------------------------------------------------------------------------

def _unquote(val: Any) -> str:
    if not isinstance(val, str):
        return ""
    s = val.strip()
    if len(s) >= 2 and s[0] == s[-1] and s[0] in ("'", '"'):
        return s[1:-1]
    return s


def _parse_worktree_list(repo_dir: Path) -> list[dict[str, str]]:
    try:
        res = _run_git_check(repo_dir, "worktree", "list", "--porcelain", "-z")
    except (OSError, subprocess.SubprocessError):
        return []
    if res.returncode != 0:
        return []
    entries: list[dict[str, str]] = []
    cur: dict[str, str] | None = None
    for field in res.stdout.split("\0"):
        if field == "":
            if cur is not None:
                entries.append(cur)
                cur = None
            continue
        if field.startswith("worktree "):
            if cur is not None:
                entries.append(cur)
            cur = {"path": field[9:], "head": "", "branch": ""}
        elif cur is not None:
            if field.startswith("HEAD "):
                cur["head"] = field[5:]
            elif field.startswith("branch "):
                cur["branch"] = field[7:]
    if cur is not None:
        entries.append(cur)
    return entries


def _linked_worktree_issue(wt: dict[str, str], main_root: Path) -> str | None:
    wt_path = Path(wt.get("path", ""))
    if not wt.get("path") or not wt_path.is_dir():
        return None
    try:
        st = _run_git_check(wt_path, "status", "--porcelain=v1", "--untracked-files=all")
        if st.returncode == 0 and st.stdout.strip():
            return f"worktree `{wt_path}` has uncommitted changes"
    except (OSError, subprocess.SubprocessError):
        return None
    head_sha = wt.get("head", "")
    if head_sha:
        try:
            anc = _run_git_check(main_root, "merge-base", "--is-ancestor", head_sha, "HEAD")
            if anc.returncode != 0:
                bname = wt.get("branch", "").removeprefix("refs/heads/") or head_sha[:8]
                return f"worktree `{wt_path}` (`{bname}`) has commits not integrated into `HEAD`"
        except (OSError, subprocess.SubprocessError):
            return None
    return None


def _parse_antigravity_transcript(transcript_path: str, artifact_dir: str) -> dict[str, Any]:
    info: dict[str, Any] = {
        "user_text": "",
        "admitted_map": {},
        "mutated_paths": [],
        "subagents": [],
        "subagents_by_id": {},
        "swarm_workers": {},
        "last_integration_step": -1,
        "repo_hints": [],
    }
    if not transcript_path:
        return info
    path = Path(transcript_path)
    if not path.is_file():
        return info
    pending_paths: list[str] = []
    pending_calls: list[dict[str, Any]] = []
    try:
        with path.open("r", encoding="utf-8", errors="replace") as fh:
            for step_idx, raw_line in enumerate(fh):
                raw_line = raw_line.strip()
                if not raw_line:
                    continue
                try:
                    entry = json.loads(raw_line)
                except json.JSONDecodeError:
                    continue
                if not isinstance(entry, dict):
                    continue
                etype = entry.get("type", "")
                content = str(entry.get("content", ""))
                if etype == "USER_INPUT" and entry.get("source") == "USER_EXPLICIT":
                    match = re.search(r"<USER_REQUEST>\s*(.*?)\s*</USER_REQUEST>", content, re.DOTALL)
                    info["user_text"] = (match.group(1) if match else content).strip()
                elif etype == "PLANNER_RESPONSE":
                    pending_paths.clear()
                    pending_calls.clear()
                    for tc in entry.get("tool_calls") or []:
                        if not isinstance(tc, dict):
                            continue
                        tname = str(tc.get("name", ""))
                        args = tc.get("args") if isinstance(tc.get("args"), dict) else {}
                        if tname in ANTIGRAVITY_MUTATING_TOOLS:
                            mpath = _unquote(args.get("Path") or args.get("TargetFile"))
                            if mpath and not _is_path_inside(mpath, artifact_dir):
                                pending_paths.append(mpath)
                        elif tname == "invoke_subagent":
                            ws = (_unquote(args.get("Workspace")) or "inherit").lower()
                            rec = {
                                "workspace": ws,
                                "role": _unquote(args.get("Role")),
                                "last_step": step_idx,
                                "conversation_id": None,
                            }
                            info["subagents"].append(rec)
                            pending_calls.append({"kind": "invoke_subagent", "record": rec, "step": step_idx})
                        elif tname == "send_message":
                            recip = _unquote(args.get("Recipient"))
                            if recip and recip in info["subagents_by_id"]:
                                info["subagents_by_id"][recip]["last_step"] = step_idx
                            pending_calls.append({"kind": "other", "step": step_idx})
                        elif tname == "swarm":
                            act = _unquote(args.get("action") or args.get("Action")).lower()
                            if act == "add":
                                ws = (_unquote(args.get("workspace")) or "inherit").lower()
                                wname = _unquote(args.get("name"))
                                tasks = args.get("tasks")
                                count = args.get("n")
                                names: list[str] = []
                                if wname:
                                    if isinstance(tasks, list) and tasks:
                                        names = [f"{wname}-{i}" for i in range(1, len(tasks) + 1)]
                                    elif isinstance(count, int) and count > 1:
                                        names = [f"{wname}-{i}" for i in range(1, count + 1)]
                                    else:
                                        names = [wname]
                                for nm in names:
                                    info["swarm_workers"][nm] = {"workspace": ws, "last_step": step_idx}
                            pending_calls.append({"kind": "other", "step": step_idx})
                        elif tname == "run_command":
                            cmdline = _unquote(args.get("CommandLine") or args.get("command"))
                            cwd_arg = _unquote(args.get("Cwd"))
                            if cwd_arg:
                                info["repo_hints"].append(cwd_arg)
                            pending_calls.append({
                                "kind": "run_command",
                                "cmdline": cmdline,
                                "step": step_idx,
                            })
                        else:
                            pending_calls.append({"kind": "other", "step": step_idx})
                elif etype == "GENERIC":
                    if pending_paths:
                        p0 = pending_paths.pop(0)
                        if entry.get("status") != "ERROR" and "tool call denied by pre-tool hook" not in content:
                            info["mutated_paths"].append(p0)
                    call_meta = pending_calls.pop(0) if pending_calls else None
                    ok = entry.get("status") != "ERROR" and "tool call denied by pre-tool hook" not in content
                    if ok and call_meta:
                        if call_meta["kind"] == "invoke_subagent":
                            m_cid = SUBAGENT_CONVERSATION_ID_RE.search(content)
                            if m_cid:
                                cid = m_cid.group(1)
                                call_meta["record"]["conversation_id"] = cid
                                info["subagents_by_id"][cid] = call_meta["record"]
                        elif call_meta["kind"] == "run_command":
                            cmd_ok = (
                                "Command exited with code 0." in content
                                or "Command exited with code" not in content
                            )
                            if cmd_ok and INTEGRATION_CMD_RE.search(call_meta["cmdline"]):
                                info["last_integration_step"] = step_idx
                    if "START_WORK_STATUS=ready" in content and "Command exited with code 0." in content:
                        sw_repo, sw_branch = "", ""
                        for line in content.splitlines():
                            line_s = line.strip()
                            if line_s.startswith("START_WORK_REPO="):
                                sw_repo = line_s.split("=", 1)[1].strip()
                            elif line_s.startswith("START_WORK_BRANCH="):
                                sw_branch = line_s.split("=", 1)[1].strip()
                        if sw_repo:
                            try:
                                sw_repo = os.path.realpath(sw_repo)
                            except OSError:
                                pass
                            info["admitted_map"][digest(sw_repo)] = digest(sw_branch)
                            info["repo_hints"].append(sw_repo)
    except OSError:
        return info
    return info


def check_subagent_kill_guard(
    tool_name: str,
    args: dict[str, Any],
    tx: dict[str, Any],
    *,
    allow_kill: bool,
) -> str:
    """Optional `[SUBAGENT-KILL]` guard preventing workspace loss before integrating worker edits."""
    if os.environ.get("GIT_GUARD_STRICT_SUBAGENT_KILL") == "0" or allow_kill:
        return ""

    if tool_name == "manage_subagents":
        action = _unquote(args.get("Action") or args.get("action")).lower()
        if action not in ("kill", "kill_all"):
            return ""
        raw_ids = args.get("ConversationIds")
        target_ids = [str(cid).strip() for cid in raw_ids if str(cid).strip()] if isinstance(raw_ids, list) else []
        targets: list[dict[str, Any]] = []
        has_unmapped_id = False
        if action == "kill" and target_ids:
            for cid in target_ids:
                if cid in tx["subagents_by_id"]:
                    targets.append(tx["subagents_by_id"][cid])
                else:
                    has_unmapped_id = True
        else:
            targets = list(tx["subagents"])
        if has_unmapped_id:
            targets.extend(
                rec for rec in tx["subagents"]
                if rec.get("workspace") in ISOLATED_WORKSPACES and rec not in targets
            )
        isolated_pending = [
            rec for rec in targets
            if rec.get("workspace") in ISOLATED_WORKSPACES
            and tx["last_integration_step"] <= int(rec.get("last_step", -1))
        ]
        if isolated_pending:
            labels = ", ".join(
                f"{r.get('conversation_id') or r.get('role') or 'worker'} ({r['workspace']})"
                for r in isolated_pending
            )
            return (
                f"[SUBAGENT-KILL] Blocked `manage_subagents({action})` for isolated workspace(s): {labels}. "
                "Integrate or cherry-pick worker commits first (`kill` deletes shared/branched workspaces), "
                "or pass `[allow-kill-worktree]`."
            )
        # Inspect linked worktrees only when killing all or targeting an isolated/unmapped subagent
        check_wt = (
            action == "kill_all"
            or has_unmapped_id
            or any(rec.get("workspace") in ISOLATED_WORKSPACES for rec in targets)
        )
        if check_wt and any(rec.get("workspace") in ISOLATED_WORKSPACES for rec in tx["subagents"]):
            checked_repos: set[str] = set()
            for hint in [*tx["mutated_paths"], *tx["repo_hints"], os.getcwd()]:
                pdir = _git_probe_dir(hint)
                if not pdir:
                    continue
                try:
                    top = _run_git_check(pdir, "rev-parse", "--show-toplevel")
                except (OSError, subprocess.SubprocessError):
                    continue
                if top.returncode != 0:
                    continue
                repo_root = os.path.realpath(top.stdout.strip())
                if not repo_root or repo_root in checked_repos:
                    continue
                checked_repos.add(repo_root)
                worktrees = _parse_worktree_list(Path(repo_root))
                if len(worktrees) <= 1:
                    continue
                for wt in worktrees[1:]:
                    issue = _linked_worktree_issue(wt, Path(repo_root))
                    if issue:
                        return (
                            f"[SUBAGENT-KILL] Blocked `manage_subagents({action})`: {issue}. "
                            "Integrate worker edits first, or pass `[allow-kill-worktree]`."
                        )
        return ""

    if tool_name == "swarm":
        action = _unquote(args.get("action") or args.get("Action")).lower()
        if action != "kill":
            return ""
        wname = _unquote(args.get("name"))
        worker = tx["swarm_workers"].get(wname) if wname else None
        if worker and worker.get("workspace") in ISOLATED_WORKSPACES:
            if tx["last_integration_step"] <= int(worker.get("last_step", -1)):
                return (
                    f"[SUBAGENT-KILL] Blocked `swarm(kill)` for isolated worker `{wname}` "
                    f"(workspace={worker['workspace']}). Merge/integrate its branch first, "
                    "or pass `[allow-kill-worktree]`."
                )
        # Also inspect any matching linked worktree in known repos (e.g. `<repo>-worktrees/<name>`)
        if wname:
            checked_repos = set()
            for hint in [*tx["mutated_paths"], *tx["repo_hints"], os.getcwd()]:
                pdir = _git_probe_dir(hint)
                if not pdir:
                    continue
                try:
                    top = _run_git_check(pdir, "rev-parse", "--show-toplevel")
                except (OSError, subprocess.SubprocessError):
                    continue
                if top.returncode != 0:
                    continue
                repo_root = os.path.realpath(top.stdout.strip())
                if not repo_root or repo_root in checked_repos:
                    continue
                checked_repos.add(repo_root)
                worktrees = _parse_worktree_list(Path(repo_root))
                for wt in worktrees[1:]:
                    wt_path = Path(wt.get("path", ""))
                    wt_branch = wt.get("branch", "")
                    if wt_path.name == wname or wt_branch.endswith(f"/{wname}"):
                        issue = _linked_worktree_issue(wt, Path(repo_root))
                        if issue:
                            return (
                                f"[SUBAGENT-KILL] Blocked `swarm(kill)` for `{wname}`: {issue}. "
                                "Integrate worker edits first, or pass `[allow-kill-worktree]`."
                            )
        return ""

    return ""


def handle_antigravity(payload: dict[str, Any]) -> dict[str, Any]:
    event = payload.get("hookEventName")
    artifact_dir = str(payload.get("artifactDirectoryPath") or "")
    tx = _parse_antigravity_transcript(str(payload.get("transcriptPath") or ""), artifact_dir)
    user_text = tx["user_text"]

    if event == "Stop":
        if (
            os.environ.get("GIT_GUARD_UNCOMMITTED_REMINDER") == "0"
            or payload.get("stop_hook_active")
            or SKIP_UNCOMMITTED_REMINDER_RE.search(user_text)
        ):
            return {}
        dirty = _find_dirty_repos(tx["mutated_paths"])
        msg = format_uncommitted_reminder(dirty)
        return {"systemMessage": msg} if msg else {}

    if event != "PreToolUse":
        return {}
    tc = payload.get("toolCall") if isinstance(payload.get("toolCall"), dict) else {}
    tname = str(tc.get("name", ""))
    args = tc.get("args") if isinstance(tc.get("args"), dict) else {}

    if tname in ("manage_subagents", "swarm"):
        kill_err = check_subagent_kill_guard(
            tname,
            args,
            tx,
            allow_kill=bool(ALLOW_KILL_WORKTREE_RE.search(user_text)),
        )
        if kill_err:
            return {"decision": "deny", "reason": kill_err}
        return {"decision": "allow"}

    if tname == "run_command":
        cmd = _unquote(args.get("CommandLine"))
        prune_err = check_sandbox_worktree_prune(
            cmd,
            escalated=bool(args.get("BypassSandbox")),
            allow_prune=bool(ALLOW_PRUNE_RE.search(user_text)),
        )
        if prune_err:
            return {"decision": "deny", "reason": prune_err}
        del_err = check_git_branch_delete(
            cmd,
            allow_branch_delete=bool(ALLOW_BRANCH_DELETE_RE.search(user_text)),
        )
        if del_err:
            return {"decision": "deny", "reason": del_err}
        trailer = os.environ.get("GIT_GUARD_TRAILER") or DEFAULT_ANTIGRAVITY_TRAILER
        attr_err = check_git_commit_attribution(
            cmd,
            cwd=str(args.get("Cwd") or ""),
            required_trailer=trailer,
            no_trailer=bool(NO_TRAILER_RE.search(user_text)),
        )
        if attr_err:
            return {"decision": "deny", "reason": attr_err}
        return {"decision": "allow"}

    if tname in ANTIGRAVITY_MUTATING_TOOLS:
        target_path = _unquote(args.get("Path") or args.get("TargetFile"))
        if not target_path or _is_path_inside(target_path, artifact_dir):
            return {"decision": "allow"}
        admitted_map = dict(tx["admitted_map"])
        # Any repo that already completed a mutation in this session is admitted for its current branch
        for prev_path in tx["mutated_paths"]:
            pdir = _git_probe_dir(prev_path)
            if not pdir:
                continue
            try:
                top = _run_git_check(pdir, "rev-parse", "--show-toplevel")
                if top.returncode == 0:
                    root = os.path.realpath(top.stdout.strip())
                    sym = _run_git_check(Path(root), "symbolic-ref", "--quiet", "--short", "HEAD")
                    br = sym.stdout.strip() if sym.returncode == 0 else ""
                    admitted_map[digest(root)] = digest(br)
            except (OSError, subprocess.SubprocessError):
                pass
        wt_err, _ = check_git_worktree_edit_guard(
            [target_path],
            admitted_map=admitted_map,
            allow_main=bool(ALLOW_MAIN_EDIT_RE.search(user_text)),
            allow_dirty=bool(ALLOW_DIRTY_RE.search(user_text)),
        )
        if wt_err:
            return {"decision": "deny", "reason": wt_err}

    return {"decision": "allow"}


# ---------------------------------------------------------------------------
# Codex adapter
# ---------------------------------------------------------------------------

def _codex_deny(reason: str) -> dict[str, Any]:
    return {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": reason,
        }
    }


def _apply_patch_paths(payload: dict[str, Any]) -> list[str]:
    if payload.get("tool_name") != "apply_patch":
        return []
    args = payload.get("tool_input")
    if not isinstance(args, dict):
        return []
    cmd = args.get("command")
    if not isinstance(cmd, str):
        return []
    cwd = str(args.get("workdir") or payload.get("cwd") or "")
    paths: list[str] = []
    for line in cmd.splitlines():
        if line.startswith(("*** Add File: ", "*** Update File: ", "*** Delete File: ", "*** Move to: ")):
            raw = line.split(": ", 1)[1].strip()
            if not raw or "\0" in raw:
                continue
            if os.path.isabs(raw):
                paths.append(os.path.realpath(raw))
            elif os.path.isabs(cwd):
                paths.append(os.path.realpath(os.path.join(cwd, raw)))
    return paths


def _observe_start_work(reply: Any, admitted: dict[str, str]) -> None:
    if isinstance(reply, dict):
        if reply.get("exit_code") not in (None, 0):
            return
        reply = reply.get("stdout", reply.get("output"))
    if not isinstance(reply, str) or "START_WORK_STATUS=ready" not in reply:
        return
    repo, branch = "", ""
    for line in reply.splitlines():
        if line.startswith("START_WORK_REPO="):
            repo = line.split("=", 1)[1].strip()
        elif line.startswith("START_WORK_BRANCH="):
            branch = line.split("=", 1)[1].strip()
    if repo and branch:
        try:
            repo = os.path.realpath(repo)
        except OSError:
            pass
        admitted[digest(repo)] = digest(branch)


def handle_codex(payload: dict[str, Any], state_dir: Path | None = None) -> dict[str, Any]:
    event = payload.get("hook_event_name")
    if event not in ("UserPromptSubmit", "PreToolUse", "PostToolUse", "Stop"):
        return {}
    session_id = payload.get("session_id")
    turn_id = payload.get("turn_id")
    if not session_id or not turn_id:
        raise ValueError("missing session_id or turn_id")

    directory = state_dir or _default_state_dir()
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    turn_key = digest([session_id, turn_id, payload.get("agent_id")])
    scope_key = digest([session_id, payload.get("agent_id")])

    conn = sqlite3.connect(str(directory / "guard.sqlite3"), timeout=2)
    try:
        with conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute("CREATE TABLE IF NOT EXISTS flags (id TEXT PRIMARY KEY, updated INTEGER, data TEXT)")
            conn.execute("CREATE TABLE IF NOT EXISTS admitted (scope TEXT PRIMARY KEY, updated INTEGER, data TEXT)")
            now = int(time.time())
            if event == "UserPromptSubmit":
                conn.execute("DELETE FROM flags WHERE updated < ?", (now - 7 * 86400,))
                conn.execute("DELETE FROM admitted WHERE updated < ?", (now - 7 * 86400,))
                prompt = payload.get("prompt") if isinstance(payload.get("prompt"), str) else ""
                is_user = not payload.get("agent_id")
                flags = {
                    "no_trailer": bool(is_user and NO_TRAILER_RE.search(prompt)),
                    "allow_prune": bool(is_user and ALLOW_PRUNE_RE.search(prompt)),
                    "allow_main_edit": bool(is_user and ALLOW_MAIN_EDIT_RE.search(prompt)),
                    "allow_dirty": bool(is_user and ALLOW_DIRTY_RE.search(prompt)),
                    "allow_branch_delete": bool(is_user and ALLOW_BRANCH_DELETE_RE.search(prompt)),
                    "skip_uncommitted_reminder": bool(is_user and SKIP_UNCOMMITTED_REMINDER_RE.search(prompt)),
                }
                conn.execute("INSERT OR REPLACE INTO flags VALUES (?,?,?)", (turn_key, now, json.dumps(flags)))
                return {}

            row_f = conn.execute("SELECT data FROM flags WHERE id=?", (turn_key,)).fetchone()
            flags = json.loads(row_f[0]) if row_f else {}
            row_a = conn.execute("SELECT data FROM admitted WHERE scope=?", (scope_key,)).fetchone()
            admitted: dict[str, str] = json.loads(row_a[0]) if row_a else {}

            if event == "Stop":
                if (
                    os.environ.get("GIT_GUARD_UNCOMMITTED_REMINDER") == "0"
                    or payload.get("stop_hook_active")
                    or flags.get("skip_uncommitted_reminder")
                ):
                    return {}
                cwd = str(payload.get("cwd") or "")
                if not cwd or not admitted:
                    return {}
                dirty = [
                    (repo, branch)
                    for repo, branch in _find_dirty_repos([cwd])
                    if digest(repo) in admitted
                ]
                msg = format_uncommitted_reminder(dirty)
                return {"systemMessage": msg} if msg else {}

            if event == "PostToolUse":
                if payload.get("tool_name") == "Bash":
                    before = dict(admitted)
                    _observe_start_work(payload.get("tool_response"), admitted)
                    if admitted != before:
                        conn.execute(
                            "INSERT OR REPLACE INTO admitted VALUES (?,?,?)",
                            (scope_key, now, json.dumps(admitted)),
                        )
                return {}

            tname = payload.get("tool_name", "")
            args = payload.get("tool_input") if isinstance(payload.get("tool_input"), dict) else {}
            if tname == "Bash":
                cmd = args.get("command") if isinstance(args.get("command"), str) else ""
                prune_err = check_sandbox_worktree_prune(
                    cmd,
                    escalated=args.get("sandbox_permissions") == "require_escalated",
                    allow_prune=bool(flags.get("allow_prune")),
                )
                if prune_err:
                    return _codex_deny(prune_err)
                del_err = check_git_branch_delete(
                    cmd,
                    allow_branch_delete=bool(flags.get("allow_branch_delete")),
                )
                if del_err:
                    return _codex_deny(del_err)
                trailer = os.environ.get("GIT_GUARD_TRAILER") or DEFAULT_CODEX_TRAILER
                attr_err = check_git_commit_attribution(
                    cmd,
                    cwd=str(args.get("workdir") or payload.get("cwd") or ""),
                    required_trailer=trailer,
                    no_trailer=bool(flags.get("no_trailer")),
                )
                if attr_err:
                    return _codex_deny(attr_err)
                return {}

            if tname == "apply_patch":
                wt_err, to_admit = check_git_worktree_edit_guard(
                    _apply_patch_paths(payload),
                    admitted_map=admitted,
                    allow_main=bool(flags.get("allow_main_edit")),
                    allow_dirty=bool(flags.get("allow_dirty")),
                )
                if wt_err:
                    return _codex_deny(wt_err)
                if to_admit:
                    admitted.update(to_admit)
                    conn.execute(
                        "INSERT OR REPLACE INTO admitted VALUES (?,?,?)",
                        (scope_key, now, json.dumps(admitted)),
                    )
            return {}
    finally:
        conn.close()


def handle(payload: dict[str, Any], state_dir: Path | None = None) -> dict[str, Any]:
    if os.environ.get("GIT_GUARD_DISABLED") == "1":
        return {"decision": "allow"} if "hookEventName" in payload else {}
    if "hookEventName" in payload:
        return handle_antigravity(payload)
    if "hook_event_name" in payload:
        return handle_codex(payload, state_dir=state_dir)
    return {}


def main() -> int:
    os.umask(0o077)
    raw = sys.stdin.read()
    try:
        payload = json.loads(raw) if raw.strip() else {}
        if not isinstance(payload, dict):
            payload = {}
        result = handle(payload)
    except Exception as exc:
        msg = f"[GIT-GUARD-ERROR] Hook failed closed ({type(exc).__name__})."
        if '"hook_event_name"' in raw:
            result = _codex_deny(msg)
        else:
            result = {"decision": "deny", "reason": msg}
    sys.stdout.write(json.dumps(result, ensure_ascii=False) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
