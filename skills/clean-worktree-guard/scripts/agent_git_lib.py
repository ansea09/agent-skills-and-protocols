#!/usr/bin/env python3
"""Core standard-library primitives for the unified `agent-git` CLI orchestrator.

Zero external dependencies (Python 3.9+ standard library only).
Supports both faceted `agent/<runtime>/<slug>` branches and legacy `codex/<slug>` branches.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import stat
from typing import Any
import unicodedata
from uuid import uuid4

PROTECTED_BRANCHES = frozenset({
    "main",
    "master",
    "trunk",
    "release",
    "production",
    "develop",
    "development",
    "staging",
})

ACTIVE_LOCAL_RUNTIMES = frozenset({"antigravity", "codex", "deepseek"})
LEGACY_COMPAT_RUNTIMES = frozenset({"claude"})

RUNTIME_TRAILERS: dict[str, str] = {
    "antigravity": "Co-Authored-By: Antigravity <noreply@google.com>",
    "codex": "Co-Authored-By: Codex <noreply@openai.com>",
    "deepseek": "Co-Authored-By: DeepSeek <noreply@deepseek.com>",
    "dsh": "Co-Authored-By: DeepSeek <noreply@deepseek.com>",
    "claude": "Co-Authored-By: Claude <noreply@anthropic.com>",  # legacy_compat
}

FACETED_BRANCH_RE = re.compile(r"^agent/([a-z0-9][a-z0-9._-]*)/(.+)$")
LEGACY_BRANCH_RE = re.compile(r"^codex/(.+)$")
OID_RE = re.compile(r"^(?:[0-9a-f]{40}|[0-9a-f]{64})$")
HOST_ABS_PATH_RE = re.compile(r"(?:file://)?/(?:Users|home)/[A-Za-z0-9._-]+/")
FORBIDDEN_FILENAME_PUNCT = frozenset({
    ":", '"', "'", "«", "»", "?", "*", "|", "<", ">", "#", "%", "\\",
})
INVISIBLE_UNICODE_SPACES = frozenset({
    "\t", "\n", "\r", "\v", "\f",
    "\u00a0",  # NO-BREAK SPACE
    "\u00ad",  # SOFT HYPHEN
    "\u1680",  # OGHAM SPACE MARK
    "\u180e",  # MONGOLIAN VOWEL SEPARATOR
    "\u2000", "\u2001", "\u2002", "\u2003", "\u2004",
    "\u2005", "\u2006", "\u2007", "\u2008", "\u2009", "\u200a",
    "\u200b",  # ZERO WIDTH SPACE
    "\u200c",  # ZERO WIDTH NON-JOINER
    "\u200d",  # ZERO WIDTH JOINER
    "\u2028",  # LINE SEPARATOR
    "\u2029",  # PARAGRAPH SEPARATOR
    "\u202f",  # NARROW NO-BREAK SPACE
    "\u205f",  # MEDIUM MATHEMATICAL SPACE
    "\u2060",  # WORD JOINER
    "\u3000",  # IDEOGRAPHIC SPACE
    "\ufeff",  # ZERO WIDTH NO-BREAK SPACE (BOM)
})
SPACE_BEFORE_EXT_RE = re.compile(r" \.[^./\s]+$")
NC6_SOFT_GATE_DIRS = frozenset({"docs", "50-publication-output", "20-client-work"})
NC6_REPO_SOFT_GATE_DIRS = frozenset({"50-publication-output", "20-client-work"})
NC6_E1_DOC_EXTENSIONS = frozenset({".md", ".docx", ".xlsx", ".pptx", ".pdf", ".html"})
NC6_E1_BINARY_EXTENSIONS = frozenset({".docx", ".xlsx", ".pptx", ".pdf"})
NC6_E1_EXEMPT_PREFIXES: tuple[str, ...] = (
    "skills/",
    "40-tools-runtime/",
    "corpus/en/",
    "contracts/",
    "schemas/",
    "scripts/",
    "tests/",
    "cmd/",
    "internal/",
    "pkg/",
    ".github/",
    "plugin/",
    "codex/",
    "dsh/",
    "guides/",
    "manifests/",
    "evals/",
)
NC6_E1_RESERVED_EXACT = frozenset({
    "README.md",
    "AGENTS.md",
    "SKILL.md",
    "SOURCE.md",
    "HANDOFF.md",
    "CHANGELOG.md",
    "WORKSPACE-INDEX.md",
    "SOURCE-MAP.md",
    "SOURCES.md",
    "VALIDATION.md",
    "MONETIZATION-MODELS.md",
    "TEMPLATES.md",
    "ARCHITECTURE.md",
    "DECISIONS.md",
    "QUANTUM-SOURCE-NOTE.md",
    "WEALTH-AND-UNCERTAINTY-SOURCE-NOTE.md",
})
NC6_E1_BINARY_CYRILLIC_ZONES: tuple[str, ...] = (
    "docs/reviews/",
    "docs/private/",
    "50-publication-output/",
    "10-projects/Блог/",
)
DMY_DATE_IN_NAME_RE = re.compile(
    r"(?<!\d)(?:0[1-9]|[12]\d|3[01])\.(?:0[1-9]|1[0-2])\.(?:\d{2}|\d{4})(?!\d)"
)
TAIL_ISO_DATE_MD_RE = re.compile(
    r".+[-_\s]\d{4}-(?:0[1-9]|1[0-2])-(?:0[1-9]|[12]\d|3[01])\.md$",
    re.IGNORECASE,
)
TAIL_ISO_DATE_STEM_RE = re.compile(
    r".+[-_\s](?:\d{4}-(?:0[1-9]|1[0-2])-(?:0[1-9]|[12]\d|3[01])|\d{4}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01]))$",
    re.IGNORECASE,
)
PURE_LATIN_SLUG_RE = re.compile(r"^[0-9a-z][0-9a-z._-]*$")
NC6_E1_TRANSLIT_RE = re.compile(
    r"(?<![a-z0-9])(?:"
    r"otchet|analiz|razbor|politika|arhiv|arkhiv|plan[-_]realizacii|plan[-_]realizatsii|"
    r"struktura|arhitektura|arkhitektura|millenialy|sravnenie|obzor|instrukciya|instruktsiya|"
    r"vstrecha|zametka|zametki|spisok|proekt|zadacha|zadachi|rezultat|itogi|svodka|"
    r"karta|skhema|reestr|opisanie|trebovaniya|stsenariy|scenariy|dogovor|spravka|pamyatka"
    r")(?![a-z0-9])",
    re.IGNORECASE,
)
ALLOW_ASCII_NAME_ENV = "AGENT_GIT_ALLOW_ASCII_NAME"

ACTIVE_OP_MARKERS = (
    "MERGE_HEAD",
    "REBASE_HEAD",
    "CHERRY_PICK_HEAD",
    "REVERT_HEAD",
    "BISECT_LOG",
    "rebase-merge",
    "rebase-apply",
)

LEASE_FILENAME = "agent-lease.json"
DEFAULT_LEASE_TTL_HOURS = 8
WIP_TARGET_LIMIT = 3
AGE_GREEN_HOURS = 24.0
AGE_YELLOW_HOURS = 72.0
AGE_RED_HOURS = 168.0  # 7 days
ANTIGRAVITY_RULE_BYTE_LIMIT = 24000
WORKTREES_ROOT_ENV = "AGENT_GIT_WORKTREES_ROOT"
RUNTIME_ZONE_DIRNAME = "40-tools-runtime"
WORKTREES_POOL_DIRNAME = "worktrees"

GH_FALLBACK_CANDIDATES: tuple[str, ...] = (
    "~/.local/bin/gh",
    "/opt/homebrew/bin/gh",
    "/usr/local/bin/gh",
)


def resolve_gh_binary(candidates: tuple[str, ...] | None = None) -> str | None:
    """Locate the `gh` binary in `PATH`, `~/.local/bin`, or standard Homebrew/local fallback paths."""
    found = shutil.which("gh")
    if found:
        return found
    for candidate in (GH_FALLBACK_CANDIDATES if candidates is None else candidates):
        try:
            expanded = os.path.expanduser(candidate)
            if os.path.isfile(expanded) and os.access(expanded, os.X_OK):
                return expanded
        except (OSError, RuntimeError, ValueError):
            continue
    return None


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def run_git(
    repo: str | Path,
    *args: str,
    env: dict[str, str] | None = None,
    timeout: float | None = 15,
) -> subprocess.CompletedProcess[str]:
    merged_env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    if env:
        merged_env.update(env)
    merged_env.setdefault("GIT_OPTIONAL_LOCKS", "0")
    merged_env.setdefault("GIT_TERMINAL_PROMPT", "0")
    merged_env.setdefault("GIT_NO_REPLACE_OBJECTS", "1")
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        errors="surrogateescape",
        env=merged_env,
        timeout=timeout,
        stdin=subprocess.DEVNULL,
        check=False,
    )


def sanitize_slug(raw: str) -> str:
    cleaned = re.sub(r"[^a-z0-9._-]+", "-", raw.strip().lower())
    cleaned = re.sub(r"-{2,}", "-", cleaned).strip("-")
    return cleaned


def detect_runtime(explicit: str | None = None) -> str:
    if explicit and explicit.strip():
        rt = sanitize_slug(explicit) or "codex"
        return "deepseek" if rt == "dsh" else rt
    env_rt = os.environ.get("AGENT_GIT_RUNTIME", "").strip()
    if env_rt:
        rt = sanitize_slug(env_rt) or "codex"
        return "deepseek" if rt == "dsh" else rt
    if os.environ.get("ANTIGRAVITY_AGENT") or os.environ.get("ANTIGRAVITY_CONVERSATION_ID"):
        return "antigravity"
    if (
        os.environ.get("DSH_SESSION_ID")
        or os.environ.get("DSH_SHELL")
        or os.environ.get("DEEPSEEK_HARNESS_SESSION")
    ):
        return "deepseek"
    if os.environ.get("CLAUDECODE") or os.environ.get("CLAUDE_CODE_SESSION"):
        return "claude"
    if os.environ.get("CODEX_THREAD_ID") or os.environ.get("CODEX_SANDBOX"):
        return "codex"
    return "codex"


def current_session_hash(explicit_session: str | None = None) -> str:
    raw = (
        explicit_session
        or os.environ.get("AGENT_GIT_SESSION_ID")
        or os.environ.get("ANTIGRAVITY_CONVERSATION_ID")
        or os.environ.get("CODEX_THREAD_ID")
        or os.environ.get("DSH_SESSION_ID")
        or os.environ.get("DEEPSEEK_HARNESS_SESSION")
        or os.environ.get("CLAUDE_CODE_SESSION")
        or f"ppid:{os.getppid()}"
    )
    return sha256_text(str(raw))[:16]


def is_managed_task_branch(branch: str, *, extra_prefix: str | None = None) -> bool:
    if not branch or branch in PROTECTED_BRANCHES:
        return False
    if FACETED_BRANCH_RE.match(branch) or LEGACY_BRANCH_RE.match(branch):
        return True
    if extra_prefix and branch.startswith(extra_prefix.rstrip("/") + "/"):
        return True
    return False


def make_task_branch(
    slug: str,
    *,
    runtime: str | None = None,
    legacy_prefix: bool = False,
    branch_prefix: str | None = None,
) -> str:
    safe_slug = sanitize_slug(slug)
    if not safe_slug:
        raise ValueError("Task slug must contain at least one ASCII alphanumeric character.")
    if branch_prefix:
        return f"{branch_prefix.rstrip('/')}/{safe_slug}"
    if legacy_prefix:
        return f"codex/{safe_slug}"
    rt = detect_runtime(runtime)
    return f"agent/{rt}/{safe_slug}"


def repo_toplevel(path: str | Path) -> Path:
    res = run_git(path, "rev-parse", "--show-toplevel")
    if res.returncode != 0 or not res.stdout.strip():
        raise RuntimeError(f"Not inside a Git repository: {path}")
    return Path(os.path.realpath(res.stdout.strip()))


def repo_git_dir(repo: str | Path) -> Path:
    res = run_git(repo, "rev-parse", "--git-dir")
    if res.returncode != 0 or not res.stdout.strip():
        raise RuntimeError(f"Cannot resolve git-dir for: {repo}")
    raw = res.stdout.strip()
    p = Path(raw)
    if not p.is_absolute():
        p = Path(repo) / p
    return Path(os.path.realpath(str(p)))


def lease_path(repo: str | Path) -> Path:
    return repo_git_dir(repo) / LEASE_FILENAME


def read_lease(repo: str | Path) -> dict[str, Any] | None:
    try:
        lp = lease_path(repo)
    except RuntimeError:
        return None
    if not lp.is_file():
        return None
    try:
        data = json.loads(lp.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (OSError, json.JSONDecodeError):
        return None


def write_lease(
    repo: str | Path,
    *,
    runtime: str,
    session_hash: str,
    task_slug: str,
    branch: str,
    base_sha: str,
    ttl_hours: int = DEFAULT_LEASE_TTL_HOURS,
    adopted_from_sha: str | None = None,
) -> dict[str, Any]:
    now = utc_now()
    payload: dict[str, Any] = {
        "schema_version": 1,
        "agent_runtime": runtime,
        "session_hash": session_hash,
        "task_slug": task_slug,
        "branch": branch,
        "base_sha": base_sha,
        "acquired_at": now.isoformat(),
        "expires_at": (now + timedelta(hours=ttl_hours)).isoformat(),
    }
    if adopted_from_sha is not None:
        payload["adopted_from_sha"] = adopted_from_sha
    lp = lease_path(repo)
    fd, tmp_name = tempfile.mkstemp(prefix=".agent-lease.", dir=lp.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as tmp:
            tmp.write(json.dumps(payload, indent=2, sort_keys=True) + "\n")
        os.replace(tmp_name, lp)
    finally:
        Path(tmp_name).unlink(missing_ok=True)
    return payload


def clear_lease(repo: str | Path) -> bool:
    try:
        lp = lease_path(repo)
    except RuntimeError:
        return False
    if lp.is_file():
        try:
            lp.unlink()
            return True
        except OSError:
            return False
    return False


def classify_lease(
    lease: dict[str, Any] | None,
    *,
    session_hash: str,
    now: datetime | None = None,
) -> str:
    if not lease:
        return "none"
    if lease.get("session_hash") == session_hash:
        return "current_session"
    now_dt = now or utc_now()
    exp_raw = lease.get("expires_at")
    if isinstance(exp_raw, str):
        try:
            exp_dt = datetime.fromisoformat(exp_raw)
            if exp_dt.tzinfo is None:
                exp_dt = exp_dt.replace(tzinfo=timezone.utc)
            if now_dt > exp_dt:
                return "orphaned_expired"
            return "active_peer"
        except ValueError:
            pass
    return "orphaned_expired"


def inspect_worktree_leases(
    repo: str | Path,
    *,
    session_hash: str | None = None,
    now: datetime | None = None,
) -> list[dict[str, Any]]:
    """Inspect agent-lease.json across all worktrees of `repo`, flagging zombie/expired leases."""
    root = repo_toplevel(repo)
    sess = session_hash or current_session_hash()
    now_dt = now or utc_now()
    findings: list[dict[str, Any]] = []
    for wt in parse_worktrees(root):
        wt_path = wt.get("path")
        if not wt_path or not os.path.isdir(wt_path):
            continue
        lease = read_lease(wt_path)
        if not lease:
            continue
        lease_branch = str(lease.get("branch") or "")
        branch_exists = False
        if lease_branch:
            branch_exists = run_git(root, "show-ref", "--verify", "--quiet", f"refs/heads/{lease_branch}").returncode == 0
        raw_status = classify_lease(lease, session_hash=sess, now=now_dt)
        if not branch_exists:
            status = "zombie_branch_absent"
        else:
            status = raw_status
        findings.append({
            "worktree": wt_path,
            "lease_path": str(lease_path(wt_path)),
            "branch": lease_branch,
            "branch_exists": branch_exists,
            "agent_runtime": lease.get("agent_runtime"),
            "task_slug": lease.get("task_slug"),
            "session_hash": lease.get("session_hash"),
            "expires_at": lease.get("expires_at"),
            "status": status,
        })
    return findings


def parse_worktrees(repo: str | Path) -> list[dict[str, Any]]:
    res = run_git(repo, "worktree", "list", "--porcelain", "-z")
    if res.returncode != 0:
        return []
    entries: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    for field in res.stdout.split("\0"):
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


def is_worktree_clean(wt_path: str | Path) -> bool:
    if not os.path.isdir(wt_path):
        return False
    st = run_git(wt_path, "status", "--porcelain=v1", "--untracked-files=all")
    if st.returncode != 0 or st.stdout.strip():
        return False
    try:
        gd = repo_git_dir(wt_path)
    except RuntimeError:
        return False
    for marker in ACTIVE_OP_MARKERS:
        if (gd / marker).exists():
            return False
    return True


def detect_base_branch(repo: str | Path, explicit_base: str | None = None) -> dict[str, Any]:
    """Detect local base branch and optional remote upstream (supports local-only repos)."""
    refs_res = run_git(
        repo,
        "for-each-ref",
        "--format=%(refname)%00%(objectname)%00%(symref)%00%(upstream)",
        "refs/heads/",
        "refs/remotes/",
    )
    if refs_res.returncode != 0:
        raise RuntimeError("Failed to enumerate Git refs")
    refs: dict[str, dict[str, str]] = {}
    for line in refs_res.stdout.splitlines():
        parts = line.split("\0")
        if len(parts) == 4:
            refs[parts[0]] = {"oid": parts[1], "symref": parts[2], "upstream": parts[3]}

    remotes_res = run_git(repo, "remote")
    remotes = [r.strip() for r in remotes_res.stdout.splitlines() if r.strip()]

    candidates: list[str] = []
    if explicit_base:
        candidates.append(
            explicit_base if explicit_base.startswith("refs/heads/") else f"refs/heads/{explicit_base}"
        )
    else:
        cfg = run_git(repo, "config", "--local", "--get", "codex.guard.cleanupBase")
        if cfg.returncode == 0 and cfg.stdout.strip():
            raw = cfg.stdout.strip()
            candidates.append(raw if raw.startswith("refs/heads/") else f"refs/heads/{raw}")
        # Remote HEAD tracking pair
        remote_defaults = {
            data["symref"]
            for ref, data in refs.items()
            if ref.startswith("refs/remotes/") and ref.endswith("/HEAD") and data["symref"] in refs
        }
        for ref, data in refs.items():
            if ref.startswith("refs/heads/") and data["upstream"] in remote_defaults:
                candidates.append(ref)
        for default_name in ("refs/heads/main", "refs/heads/master"):
            if default_name in refs:
                candidates.append(default_name)

    local_ref = next((c for c in candidates if c in refs), None)
    if not local_ref:
        raise RuntimeError("Cannot determine local base branch (expected main or master).")

    upstream_ref = refs[local_ref]["upstream"]
    has_upstream = bool(upstream_ref and upstream_ref in refs)
    return {
        "local_ref": local_ref,
        "local_name": local_ref[len("refs/heads/"):],
        "local_sha": refs[local_ref]["oid"],
        "remote_ref": upstream_ref if has_upstream else None,
        "remote_sha": refs[upstream_ref]["oid"] if has_upstream else None,
        "has_remotes": bool(remotes),
        "remotes": remotes,
        "local_only": not has_upstream,
    }


def find_incoming_symlinks(
    target_dir: str | Path,
    scan_roots: list[Path] | None = None,
) -> dict[str, Any]:
    """Check whether permanent tool/skill symlink roots point into `target_dir`."""
    resolved_target = Path(os.path.realpath(str(target_dir)))
    roots = scan_roots if scan_roots is not None else [
        Path.home() / ".codex" / "skills",
        Path.home() / ".gemini" / "config" / "plugins",
        Path.home() / ".local" / "bin",
    ]
    hits: list[dict[str, str]] = []
    unreadable: list[str] = []

    for root in roots:
        try:
            if not root.exists():
                continue
        except OSError:
            unreadable.append(str(root))
            continue
        try:
            for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
                dp = Path(dirpath)
                for name in list(dirnames) + list(filenames):
                    entry = dp / name
                    try:
                        if entry.is_symlink():
                            resolved = Path(os.path.realpath(str(entry)))
                            if resolved == resolved_target or resolved_target in resolved.parents:
                                hits.append({"symlink": str(entry), "target": str(resolved)})
                            if name in dirnames:
                                dirnames.remove(name)
                    except OSError:
                        unreadable.append(str(entry))
        except OSError:
            unreadable.append(str(root))

    return {
        "hits": hits,
        "unreadable_roots": sorted(set(unreadable)),
    }


def check_in_memory_merge(repo: str | Path, base_ref: str, branch_ref: str) -> dict[str, Any]:
    """Use `git merge-tree --write-tree` to test merge conflicts and tree equivalence in memory."""
    res = run_git(repo, "merge-tree", "--write-tree", base_ref, branch_ref)
    if res.returncode == 0:
        merged_tree = res.stdout.splitlines()[0].strip() if res.stdout.strip() else ""
        base_tree_res = run_git(repo, "rev-parse", f"{base_ref}^{{tree}}")
        base_tree = base_tree_res.stdout.strip() if base_tree_res.returncode == 0 else ""
        return {
            "status": "clean",
            "conflict": False,
            "tree_equals_base": bool(merged_tree and base_tree and merged_tree == base_tree),
        }
    if res.returncode == 1:
        return {"status": "conflict", "conflict": True, "tree_equals_base": False}
    return {"status": "unknown", "conflict": None, "tree_equals_base": False}


def check_patch_equivalence(repo: str | Path, base_ref: str, branch_ref: str) -> bool:
    """Return True if every commit in `branch_ref` is patch-equivalent (`-`) to `base_ref`."""
    res = run_git(repo, "cherry", base_ref, branch_ref)
    if res.returncode != 0:
        return False
    lines = [ln.strip() for ln in res.stdout.splitlines() if ln.strip()]
    if not lines:
        return True
    return all(ln.startswith("- ") for ln in lines)


def branch_diff_stats(repo: str | Path, base_ref: str, branch_ref: str) -> dict[str, int]:
    res = run_git(repo, "diff", "--numstat", f"{base_ref}...{branch_ref}")
    if res.returncode != 0:
        return {"files": 0, "insertions": 0, "deletions": 0}
    files = 0
    ins = 0
    dels = 0
    for line in res.stdout.splitlines():
        parts = line.split("\t")
        if len(parts) >= 3:
            files += 1
            if parts[0].isdigit():
                ins += int(parts[0])
            if parts[1].isdigit():
                dels += int(parts[1])
    return {"files": files, "insertions": ins, "deletions": dels}


def age_zone(age_hours: float | None) -> str:
    if age_hours is None:
        return "unknown"
    if age_hours <= AGE_GREEN_HOURS:
        return "green"
    if age_hours <= AGE_YELLOW_HOURS:
        return "yellow"
    if age_hours > AGE_RED_HOURS:
        return "red"
    return "yellow_aging"


def collect_repo_health(
    repo: str | Path,
    *,
    explicit_base: str | None = None,
    session_hash: str | None = None,
    check_conflicts: bool = True,
) -> dict[str, Any]:
    """Collect operational health signals: WIP, Branch Age, leases, review load, conflicts."""
    root = repo_toplevel(repo)
    now = utc_now()
    sess = session_hash or current_session_hash()
    base = detect_base_branch(root, explicit_base=explicit_base)
    worktrees = parse_worktrees(root)
    wt_by_branch = {wt["branch"]: wt for wt in worktrees if wt.get("branch")}

    refs_res = run_git(
        root,
        "for-each-ref",
        "--format=%(refname)%00%(objectname)%00%(committerdate:iso-strict)%00%(upstream)",
        "refs/heads/",
    )
    branches_info: list[dict[str, Any]] = []
    if refs_res.returncode == 0:
        for line in refs_res.stdout.splitlines():
            parts = line.split("\0")
            if len(parts) != 4:
                continue
            ref, oid, committed_at, upstream = parts
            bname = ref[len("refs/heads/"):]
            if not is_managed_task_branch(bname):
                continue
            try:
                cdt = datetime.fromisoformat(committed_at)
                if cdt.tzinfo is None:
                    cdt = cdt.replace(tzinfo=timezone.utc)
                hours = round(max(0.0, (now - cdt).total_seconds() / 3600.0), 1)
            except ValueError:
                hours = None

            is_anc = run_git(root, "merge-base", "--is-ancestor", oid, base["local_sha"]).returncode == 0
            wt = wt_by_branch.get(ref)
            lease = read_lease(wt["path"]) if wt and os.path.isdir(wt["path"]) else None
            lease_state = classify_lease(lease, session_hash=sess, now=now)
            wt_clean = is_worktree_clean(wt["path"]) if wt and os.path.isdir(wt["path"]) else None
            diff_stats = branch_diff_stats(root, base["local_sha"], oid)
            merge_info = (
                check_in_memory_merge(root, base["local_sha"], oid)
                if (check_conflicts and not is_anc)
                else {"status": "merged" if is_anc else "skipped", "conflict": False, "tree_equals_base": is_anc}
            )
            branches_info.append({
                "branch": bname,
                "tip_sha": oid,
                "last_commit_at": committed_at,
                "age_hours": hours,
                "age_zone": age_zone(hours),
                "merged_into_base": is_anc,
                "tree_equals_base": merge_info.get("tree_equals_base", False),
                "conflict_with_base": merge_info.get("conflict"),
                "diff_stats": diff_stats,
                "worktree_path": wt["path"] if wt else None,
                "worktree_clean": wt_clean,
                "worktree_locked": wt["locked"] if wt else False,
                "lease_status": lease_state,
                "lease_runtime": lease.get("agent_runtime") if lease else None,
                "upstream": upstream or None,
            })

    active_wip = [b for b in branches_info if not b["merged_into_base"]]
    stale_red = [b["branch"] for b in active_wip if b["age_zone"] == "red"]
    conflicting = [b["branch"] for b in active_wip if b["conflict_with_base"] is True]

    return {
        "schema_version": 1,
        "observed_at": now.isoformat(),
        "repo": str(root),
        "base": base,
        "wip_count": len(active_wip),
        "wip_limit": WIP_TARGET_LIMIT,
        "wip_exceeded": len(active_wip) > WIP_TARGET_LIMIT,
        "stale_red_branches": stale_red,
        "conflicting_branches": conflicting,
        "review_load": {
            "files": sum(b["diff_stats"]["files"] for b in active_wip),
            "insertions": sum(b["diff_stats"]["insertions"] for b in active_wip),
            "deletions": sum(b["diff_stats"]["deletions"] for b in active_wip),
        },
        "branches": branches_info,
    }


def repo_allows_host_paths(repo_root: str | Path) -> bool:
    """Return True if host absolute paths are permitted in staged files for `repo_root`.

    Allowed when either:
    (a) `git config harness.guard.allowHostPaths=true` is explicitly set, or
    (b) `git remote` is empty AND `git config codex.guard.publicRepo=true` is not set.
    """
    root = repo_toplevel(repo_root)
    allow_cfg = run_git(root, "config", "--bool", "--get", "harness.guard.allowHostPaths")
    if allow_cfg.returncode == 0:
        val = allow_cfg.stdout.strip().lower()
        if val == "true":
            return True
        if val == "false":
            return False
    pub_cfg = run_git(root, "config", "--bool", "--get", "codex.guard.publicRepo")
    if pub_cfg.returncode == 0 and pub_cfg.stdout.strip().lower() == "true":
        return False
    remotes_res = run_git(root, "remote")
    remotes = [r.strip() for r in remotes_res.stdout.splitlines() if r.strip()]
    return len(remotes) == 0


def resolve_worktrees_container(
    repo_root: str | Path,
    *,
    env: dict[str, str] | None = None,
) -> Path:
    """Resolve the isolated worktrees container for `repo_root`, preserving `<repo_name>` in Path.parts."""
    root = Path(os.path.realpath(str(repo_root)))
    env_map = os.environ if env is None else env
    raw_override = (env_map.get(WORKTREES_ROOT_ENV) or "").strip()
    if raw_override:
        return Path(os.path.realpath(os.path.expanduser(raw_override))) / root.name
    for ancestor in root.parents:
        if (ancestor / RUNTIME_ZONE_DIRNAME).is_dir():
            return ancestor / RUNTIME_ZONE_DIRNAME / WORKTREES_POOL_DIRNAME / root.name
    return root.parent / f"{root.name}-worktrees"


def discover_workspace_repos(workspace: str | Path, *, max_depth: int = 3) -> list[Path]:
    """Return working Git repositories under `<workspace>` (up to `max_depth` levels)."""
    ws = Path(os.path.realpath(str(workspace)))
    repos: list[Path] = []
    skip_names = {".git", "__pycache__", "node_modules", ".venv", "venv"}

    def _walk(cur: Path, depth: int) -> None:
        if depth > max_depth:
            return
        try:
            children = sorted(cur.iterdir(), key=lambda p: p.name)
        except OSError:
            return
        for child in children:
            if not child.is_dir() or child.is_symlink():
                continue
            if child.name in skip_names or child.name.endswith("-worktrees"):
                continue
            if cur.name == RUNTIME_ZONE_DIRNAME and child.name == WORKTREES_POOL_DIRNAME:
                continue
            if (child / ".git").exists():
                repos.append(child)
                continue
            _walk(child, depth + 1)

    if ws.is_dir():
        _walk(ws, 1)
    return repos


def resolve_hook_templates_dir(
    *,
    repo: str | Path | None = None,
    workspace: str | Path | None = None,
    explicit_dir: str | Path | None = None,
) -> Path | None:
    """Locate the directory containing `pre-commit.sample` and `pre-push.sample`."""
    candidates: list[Path] = []
    if explicit_dir:
        candidates.append(Path(explicit_dir))
    script_root = Path(__file__).resolve()
    for parent in script_root.parents:
        candidates.append(parent / "governance" / "layer-4-hooks" / "git-hooks")
    if repo:
        rp = Path(os.path.realpath(str(repo)))
        candidates.append(rp / "governance" / "layer-4-hooks" / "git-hooks")
        candidates.append(rp.parent / "codex-skills-and-protocols" / "governance" / "layer-4-hooks" / "git-hooks")
    if workspace:
        ws = Path(os.path.realpath(str(workspace)))
        candidates.append(ws / "10-projects" / "codex-skills-and-protocols" / "governance" / "layer-4-hooks" / "git-hooks")
    for cand in candidates:
        if (cand / "pre-commit.sample").is_file() and (cand / "pre-push.sample").is_file():
            return cand
    return None


def install_repo_hooks(repo: str | Path, templates_dir: str | Path) -> dict[str, Any]:
    """Atomically install executable `pre-commit` and `pre-push` hooks into `repo`."""
    root = repo_toplevel(repo)
    hooks_dir = repo_git_dir(root) / "hooks"
    hooks_dir.mkdir(parents=True, exist_ok=True)
    tdir = Path(templates_dir)
    installed: list[str] = []
    for hook_name in ("pre-commit", "pre-push"):
        src = tdir / f"{hook_name}.sample"
        if not src.is_file():
            raise FileNotFoundError(f"Missing hook template: {src}")
        content = src.read_bytes()
        dst = hooks_dir / hook_name
        fd, tmp_name = tempfile.mkstemp(prefix=f".{hook_name}.", dir=str(hooks_dir))
        try:
            with os.fdopen(fd, "wb") as fh:
                fh.write(content)
            os.chmod(tmp_name, 0o755)
            os.replace(tmp_name, dst)
        except Exception:
            if os.path.exists(tmp_name):
                os.unlink(tmp_name)
            raise
        installed.append(hook_name)
    return {"repo": str(root), "hooks_dir": str(hooks_dir), "installed": installed}


def _is_invisible_unicode_space(ch: str) -> bool:
    if ch == " ":
        return False
    return ch in INVISIBLE_UNICODE_SPACES or unicodedata.category(ch) in ("Zs", "Zl", "Zp", "Cc")


def _normalize_rel_path(rel_path: str) -> str:
    norm = rel_path.replace("\\", "/")
    while norm.startswith("./"):
        norm = norm[2:]
    return norm


_TITLE_DATE_PREFIX_RE = re.compile(
    r"^(?:\d{4}-(?:0[1-9]|1[0-2])-(?:0[1-9]|[12]\d|3[01])|ADR-\d{3,5})\s*(?:—|–|-|_)\s*",
    re.IGNORECASE,
)


def _strip_title_prefix(stem: str) -> str:
    return _TITLE_DATE_PREFIX_RE.sub("", stem).strip()


def _is_nc6_e1_reserved_name(name: str) -> bool:
    if name in NC6_E1_RESERVED_EXACT:
        return True
    if name.startswith("LICENSE"):
        return True
    if name.endswith(".md") and (name.startswith("FINANCE-DPF") or name.startswith("MARKETING-DPF")):
        return True
    return False


def _is_nc6_e1_exempt_path(rel_path: str) -> bool:
    norm = _normalize_rel_path(rel_path)
    if norm.startswith(NC6_E1_EXEMPT_PREFIXES):
        return True
    if "/corpus/en/" in f"/{norm}":
        return True
    return False


def _has_cyrillic(text: str) -> bool:
    return any("\u0400" <= ch <= "\u04ff" for ch in text)


def _cyrillic_alpha_ratio(text: str) -> float:
    cyr = 0
    alpha = 0
    for ch in text:
        if ch.isalpha():
            alpha += 1
            if "\u0400" <= ch <= "\u04ff":
                cyr += 1
    return (cyr / alpha) if alpha > 0 else 0.0


def primary_worktree_root(repo_root: Path | None) -> Path | None:
    if repo_root is None:
        return None
    try:
        wts = parse_worktrees(repo_root)
        if wts and wts[0].get("path"):
            return Path(os.path.realpath(wts[0]["path"]))
    except (RuntimeError, OSError):
        pass
    return repo_root


def repo_is_private_for_nc6(repo_root: str | Path, *, check_public_paths: bool = True) -> bool:
    """Resolve NC-6-E1 private-repo applicability consistently between CLI and pre-commit hook."""
    if not check_public_paths:
        return True
    root = repo_toplevel(repo_root)
    hook_pub = run_git(root, "config", "--bool", "--get", "hooks.checkPublicPaths")
    if hook_pub.returncode == 0:
        val = hook_pub.stdout.strip().lower()
        if val == "false":
            return True
        if val == "true":
            return False
    return repo_allows_host_paths(root)


def _in_binary_cyrillic_zone(rel_path: str, repo_root: Path | None) -> bool:
    norm = _normalize_rel_path(rel_path)
    if norm.startswith(NC6_E1_BINARY_CYRILLIC_ZONES):
        return True
    logical_root = primary_worktree_root(repo_root)
    if logical_root is not None:
        parts = logical_root.parts
        if "50-publication-output" in parts or logical_root.name == "Блог":
            return True
        if len(parts) >= 2 and parts[-2:] == ("docs", "private"):
            return True
        if len(parts) >= 3 and parts[-3:-1] == ("docs", "private"):
            return True
    return False


def _nc6_needs_content_language_check(
    rel_path: str,
    *,
    status: str,
    check_public: bool,
    allow_ascii_name: bool,
) -> bool:
    if status != "A" or check_public or allow_ascii_name:
        return False
    p = Path(rel_path)
    if p.suffix.lower() not in (".md", ".html"):
        return False
    if _is_nc6_e1_exempt_path(rel_path) or _is_nc6_e1_reserved_name(p.name):
        return False
    meaningful = _strip_title_prefix(p.stem)
    return not _has_cyrillic(meaningful)


def check_filename_hygiene(
    rel_path: str,
    *,
    repo_root: Path | None = None,
    status: str = "A",
    check_public: bool = False,
    file_content: str | None = None,
    allow_ascii_name: bool = False,
) -> tuple[list[str], list[str]]:
    """Validate added/renamed staged path against NC-6 / NC-6-E1 / Y5 filename hygiene rules.

    Returns `(errors, warnings)` where `errors` block the commit and `warnings` are advisory.
    """
    errors: list[str] = []
    warnings: list[str] = []
    p = Path(rel_path)

    if any(0xD800 <= ord(ch) <= 0xDFFF for ch in rel_path):
        errors.append(
            f"Non-UTF-8 filename staged (normalize filename to valid UTF-8 NFC): {rel_path!r}"
        )
        return errors, warnings

    if not unicodedata.is_normalized("NFC", rel_path):
        nfc_fixed = unicodedata.normalize("NFC", rel_path)
        errors.append(
            f"Non-NFC filename staged: `{rel_path}` "
            f"(normalize path to Unicode NFC via `unicodedata.normalize('NFC', path)` -> `{nfc_fixed}`)"
        )

    bad_punct = list(dict.fromkeys(ch for ch in rel_path if ch in FORBIDDEN_FILENAME_PUNCT))
    if bad_punct:
        rendered = ", ".join(repr(ch) for ch in bad_punct)
        errors.append(f"Forbidden character(s) {rendered} in staged filename: `{rel_path}`")

    bad_spaces = list(dict.fromkeys(ch for ch in rel_path if _is_invisible_unicode_space(ch)))
    if bad_spaces:
        codes = ", ".join(f"U+{ord(ch):04X}" for ch in bad_spaces)
        errors.append(
            f"Invisible or non-breaking Unicode whitespace ({codes}) in staged filename: `{rel_path}`"
        )

    if "  " in rel_path:
        errors.append(f"Double space (`  `) in staged filename: `{rel_path}`")

    if SPACE_BEFORE_EXT_RE.search(p.name):
        errors.append(f"Space before file extension in staged filename: `{rel_path}`")

    ext = p.suffix.lower()
    effective_allow_ascii = allow_ascii_name or (os.environ.get(ALLOW_ASCII_NAME_ENV, "").strip() == "1")

    # NC-6-E1 hard gate for newly Added (`status == "A"`) meaningful documents in private Russian repos
    if (
        status == "A"
        and not check_public
        and ext in NC6_E1_DOC_EXTENSIONS
        and not _is_nc6_e1_exempt_path(rel_path)
        and not _is_nc6_e1_reserved_name(p.name)
    ):
        has_bad_date = bool(DMY_DATE_IN_NAME_RE.search(p.stem) or TAIL_ISO_DATE_STEM_RE.match(p.stem))
        if has_bad_date:
            hint = "ADR-NNNN — Название.md" if "adr" in p.parts[:-1] else f"YYYY-MM-DD — Название{p.suffix}"
            errors.append(
                f"NC-6-E1 date placement violation for `{rel_path}`: "
                f"use `{hint}` (or `ADR-NNNN — Название.md` in `docs/adr/`) instead of trailing or dotted dates"
            )

        if not effective_allow_ascii:
            if ext in (".md", ".html"):
                meaningful = _strip_title_prefix(p.stem)
                is_translit = bool(NC6_E1_TRANSLIT_RE.search(p.stem))
                has_cyr_title = _has_cyrillic(meaningful)
                is_latin_title = (not has_cyr_title) and (
                    bool(PURE_LATIN_SLUG_RE.match(p.stem))
                    or bool(re.search(r"[A-Za-z]", meaningful))
                )
                if file_content is not None:
                    ratio = _cyrillic_alpha_ratio(file_content)
                    if ratio >= 0.20 and (is_latin_title or is_translit):
                        errors.append(
                            f"NC-6-E1 filename language violation for `{rel_path}`: "
                            f"Russian document ({int(ratio * 100)}% Cyrillic) must use a Cyrillic title "
                            f"(`YYYY-MM-DD — Название{p.suffix}`), not Latin slug/translit "
                            f"(use --allow-ascii-name or {ALLOW_ASCII_NAME_ENV}=1 for intentional English attachments)"
                        )
                elif is_translit:
                    errors.append(
                        f"NC-6-E1 translit filename violation for `{rel_path}`: "
                        f"use Cyrillic title (`YYYY-MM-DD — Название{p.suffix}`) instead of Latin translit "
                        f"(use --allow-ascii-name or {ALLOW_ASCII_NAME_ENV}=1 for intentional English attachments)"
                    )
            elif ext in NC6_E1_BINARY_EXTENSIONS:
                meaningful = _strip_title_prefix(p.stem)
                if _in_binary_cyrillic_zone(rel_path, repo_root) and not _has_cyrillic(meaningful):
                    errors.append(
                        f"NC-6-E1 filename language violation for binary document `{rel_path}`: "
                        f"require Cyrillic in the meaningful part of the filename "
                        f"(use --allow-ascii-name or {ALLOW_ASCII_NAME_ENV}=1 for intentional English attachments)"
                    )
    elif ext == ".md":
        in_doc_zone = bool(NC6_SOFT_GATE_DIRS.intersection(p.parts[:-1])) or (
            repo_root is not None and bool(NC6_REPO_SOFT_GATE_DIRS.intersection(repo_root.parts))
        )
        if in_doc_zone and (
            DMY_DATE_IN_NAME_RE.search(p.stem) or TAIL_ISO_DATE_MD_RE.match(p.name)
        ):
            warnings.append(
                f"NC-6 date placement warning for `{rel_path}`: "
                "prefer `YYYY-MM-DD — Название.md` over `DD.MM.YY` or trailing `-YYYY-MM-DD.md`"
            )

    return errors, warnings


def check_staged_hygiene(
    repo: str | Path,
    *,
    scope: str = "any",
    check_public_paths: bool = True,
    allow_ascii_name: bool = False,
    index_file: Path | None = None,
) -> dict[str, Any]:
    """Sandbox-safe staged-changes hygiene gate (no external tools required)."""
    root = repo_toplevel(repo)
    effective_public_check = check_public_paths and not repo_allows_host_paths(root)
    nc6_check_public = not repo_is_private_for_nc6(root, check_public_paths=check_public_paths)
    effective_allow_ascii = allow_ascii_name or (os.environ.get(ALLOW_ASCII_NAME_ENV, "").strip() == "1")
    index_path = index_file or os.environ.get("GIT_INDEX_FILE")
    index_env = {"GIT_INDEX_FILE": str(index_path)} if index_path else None

    res = run_git(root, "diff", "--cached", "--name-status", "-z", env=index_env)
    if res.returncode != 0:
        return {
            "ok": False,
            "errors": [f"git diff --cached failed: {res.stderr.strip()}"],
            "warnings": [],
            "checked_files": 0,
        }

    tokens = [t for t in res.stdout.split("\0") if t]
    staged_files: list[tuple[str, str]] = []
    i = 0
    while i < len(tokens):
        status = tokens[i]
        if status.startswith(("R", "C")) and i + 2 < len(tokens):
            staged_files.append((status, tokens[i + 2]))
            i += 3
        elif i + 1 < len(tokens):
            staged_files.append((status, tokens[i + 1]))
            i += 2
        else:
            break

    errors: list[str] = []
    warnings: list[str] = []
    public_prefixes = ("docs/", "skills/", "plugins/", "governance/", "claude-code/", "README")

    for status, rel_path in staged_files:
        if status.startswith("D"):
            continue
        p = Path(rel_path)
        if p.name == ".DS_Store" or p.suffix == ".pyc" or "__pycache__" in p.parts:
            errors.append(f"Forbidden generated artifact staged: {rel_path}")
            continue
        if status.startswith(("A", "R")):
            file_content: str | None = None
            if _nc6_needs_content_language_check(
                rel_path,
                status=status,
                check_public=nc6_check_public,
                allow_ascii_name=effective_allow_ascii,
            ):
                blob_nc6 = run_git(root, "show", f":{rel_path}", env=index_env)
                if blob_nc6.returncode == 0:
                    file_content = blob_nc6.stdout
                else:
                    errors.append(
                        f"NC-6-E1 failed to read staged blob for `{rel_path}`: "
                        f"{blob_nc6.stderr.strip() or 'git show failed'}"
                    )
            fn_errors, fn_warnings = check_filename_hygiene(
                rel_path,
                repo_root=root,
                status=status,
                check_public=nc6_check_public,
                file_content=file_content,
                allow_ascii_name=effective_allow_ascii,
            )
            errors.extend(fn_errors)
            warnings.extend(fn_warnings)
        if scope.startswith("skill:"):
            skill_name = scope.split(":", 1)[1].strip()
            allowed_roots = (f"skills/{skill_name}/", f"plugins/{skill_name}/")
            if rel_path.startswith(("skills/", "plugins/")) and not rel_path.startswith(allowed_roots):
                errors.append(f"File outside declared scope `{scope}`: {rel_path}")
        if effective_public_check and rel_path.startswith(public_prefixes):
            # Skip unit test files that may construct synthetic paths for negative tests
            if p.name.startswith("test_") or "/tests/" in f"/{rel_path}":
                continue
            blob = run_git(root, "show", f":{rel_path}", env=index_env)
            if blob.returncode == 0 and HOST_ABS_PATH_RE.search(blob.stdout):
                errors.append(f"Local absolute host path detected in public file: {rel_path}")

    return {
        "ok": not errors,
        "errors": errors,
        "warnings": warnings,
        "checked_files": len(staged_files),
    }


def _git_bytes(root: Path, *args: str, index: Path | None = None) -> bytes:
    """Git's byte counts, blobs and NUL-delimited paths must survive text translation."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_OPTIONAL_LOCKS="0", GIT_NO_REPLACE_OBJECTS="1", GIT_TERMINAL_PROMPT="0")
    if index:
        env["GIT_INDEX_FILE"] = str(index)
    result = subprocess.run(["git", "-C", str(root), "--literal-pathspecs", *args],
                            capture_output=True, stdin=subprocess.DEVNULL, env=env, check=False)
    if result.returncode:
        raise ValueError(result.stderr.decode(errors="replace").strip() or f"git {args[0]} failed")
    return result.stdout


def _index_entries(root: Path, index: Path | None = None) -> tuple[str, dict[str, dict[str, str]]]:
    raw = _git_bytes(root, "ls-files", "--stage", "-z", index=index)
    entries = {}
    for row in raw.rstrip(b"\0").split(b"\0") if raw else ():
        metadata, name = row.split(b"\t", 1)
        mode, oid, stage = metadata.decode("ascii").split()
        if stage != "0":
            raise ValueError("unmerged index")
        entries[os.fsdecode(name)] = {"mode": mode, "oid": oid}
    return hashlib.sha256(raw).hexdigest(), entries


def _work_version(root: Path, rel: str) -> dict[str, str] | None:
    path = root / rel
    if path.parent.resolve() != path.parent:
        raise ValueError(f"directory traverses a symbolic link: {rel}")
    try:
        mode = path.lstat().st_mode
    except FileNotFoundError:
        return None
    if stat.S_ISLNK(mode):
        data, git_mode = os.fsencode(os.readlink(path)), "120000"
    elif stat.S_ISREG(mode):
        data, git_mode = path.read_bytes(), "100755" if mode & stat.S_IXUSR else "100644"
    else:
        raise ValueError(f"expected a file or symbolic link: {rel}")
    return {"mode": git_mode, "sha256": hashlib.sha256(data).hexdigest()}


def _turn_identity(root: Path, state: dict[str, Any], allow_main: bool) -> None:
    if not isinstance(state, dict) or state.get("schema_version") != 1 or not isinstance(state.get("turn_id"), str) or not state["turn_id"].strip():
        raise ValueError("a versioned turn record with a turn_id is required")
    main_root = primary_worktree_root(root)
    if str(root) != state.get("worktree") or str(main_root) != state.get("repo"):
        raise ValueError("turn belongs to a different repository or worktree")
    branch = _git_bytes(root, "symbolic-ref", "--short", "HEAD").decode().strip()
    if branch != state.get("branch"):
        raise ValueError("turn branch changed")
    base = detect_base_branch(root)["local_name"]
    if branch == base or not is_managed_task_branch(branch):
        # The private overlay identifies its one base exception by the workspace registry.
        if not (allow_main and branch == base == "main" and root == main_root
                and root.parts[-3:] == ("docs", "private", "agent-feedback")):
            raise ValueError("automatic commit requires a managed task branch")
        registry = root.parents[2] / RUNTIME_ZONE_DIRNAME / "harness-state" / "workspace-registry.json"
        registered = json.loads(registry.read_bytes())["repositories"]
        if not any(r.get("path") == "docs/private/agent-feedback" and r.get("custody_class") == "personal-private" for r in registered):
            raise ValueError("feedback repository is not identified in the workspace registry")
    if not isinstance(state.get("head"), str) or not OID_RE.fullmatch(state["head"]):
        raise ValueError("invalid starting commit")
    if not isinstance(state.get("paths"), list) or not state["paths"]:
        raise ValueError("no paths attributed to the turn")
    names = set()
    for item in state["paths"]:
        if not isinstance(item, dict) or not {"path", "before", "after", "index_before"} <= item.keys():
            raise ValueError("incomplete path evidence")
        rel = item["path"]
        if not isinstance(rel, str) or not rel or Path(rel).as_posix() != rel or Path(rel).is_absolute() or "\0" in rel:
            raise ValueError("invalid repository-relative path")
        if rel in names or rel == "." or ".." in Path(rel).parts or any(x.casefold() == ".git" for x in Path(rel).parts):
            raise ValueError(f"ambiguous turn path: {rel}")
        names.add(rel)


def _blob_work_version(root: Path, rel: str, entry: dict[str, str] | None) -> dict[str, str] | None:
    if entry is None:
        return None
    mode, oid = entry["mode"], entry["oid"]
    args = ("blob", oid) if mode == "120000" else ("--filters", f"--path={rel}", oid)
    data = _git_bytes(root, "cat-file", *args)
    return {"mode": mode, "sha256": hashlib.sha256(data).hexdigest()}


def _check_turn_observations(root: Path, state: dict[str, Any]) -> dict[str, dict[str, str]]:
    if _git_bytes(root, "rev-parse", "HEAD").decode().strip() != state["head"]:
        raise ValueError("starting HEAD changed")
    signature, staged = _index_entries(root)
    if signature != state.get("index_sha256"):
        raise ValueError("observed Git index changed")
    for item in state["paths"]:
        rel = item["path"]
        row = _git_bytes(root, "ls-tree", "-z", state["head"], "--", rel)
        entry = None
        if row:
            meta, name = row.rstrip(b"\0").split(b"\t", 1)
            mode, kind, oid = meta.decode("ascii").split()
            if kind != "blob" or os.fsdecode(name) != rel:
                raise ValueError(f"unsupported tree entry: {rel}")
            entry = {"mode": mode, "oid": oid}
        before = _blob_work_version(root, rel, entry)
        if item["index_before"] != entry or item["before"] != before:
            raise ValueError(f"pre-existing edits on turn path: {rel}")
        if item["after"] == before or _work_version(root, rel) != item["after"]:
            raise ValueError(f"working version changed or has no attributable change: {rel}")
    return staged


def _store_turn(path: Path, payload: dict[str, Any]) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=True), encoding="utf-8")
    os.replace(tmp, path)


def verify_turn_transaction(phase: str, updates: bytes) -> None:
    if phase != "prepared":
        return
    pending = Path(os.environ["AGENT_GIT_TURN_PENDING"])
    record = json.loads(pending.read_bytes())
    state, root = record["state"], Path(record["state"]["worktree"])
    ref = os.fsencode("refs/heads/" + state["branch"])
    changes = {name: (old, new) for old, new, name in (row.split(b" ", 2) for row in updates.splitlines())}
    if ref not in changes or set(changes) - {ref, b"HEAD"}:
        raise ValueError("unexpected branch transaction")
    old, new = changes[ref]
    if old.decode() not in (state["head"], "0" * len(state["head"])) or not OID_RE.fullmatch(new.decode()):
        raise ValueError("unexpected branch tip in transaction")
    _turn_identity(root, state, record["allow_main"])
    _check_turn_observations(root, state)
    commit = new.decode()
    identity = _git_bytes(root, "show", "-s", "--format=%P %T", commit).decode().strip()
    if identity != f"{state['head']} {record['tree']}":
        raise ValueError("Git candidate has an unexpected parent or tree")
    record["commit"] = commit
    _store_turn(pending, record)


def _finish_pending(root: Path, directory: Path, index: Path, fingerprint: str) -> str | None:
    pending = directory / "pending.json"
    if not pending.exists():
        return None
    record = json.loads(pending.read_bytes())
    if record["fingerprint"] != fingerprint:
        raise ValueError("turn identifier already used with different evidence")
    commit = record.get("commit")
    if not commit:
        return None
    reachable = run_git(root, "merge-base", "--is-ancestor", commit, "HEAD")
    if reachable.returncode == 1:
        return None  # Git vetoed the prepared transaction; the reference was never updated.
    if reachable.returncode != 0:
        raise ValueError("cannot determine whether the pending commit was published")
    actual = _index_entries(root)[0]
    if actual != record["post_index_sha256"]:
        if actual != record["state"]["index_sha256"] or _git_bytes(root, "rev-parse", "HEAD").decode().strip() != commit:
            raise ValueError("index changed after commit; saved index and recovery record retained")
        os.replace(directory / "post-index", index)
    _store_turn(directory / "receipt.json", {"commit": commit, "fingerprint": fingerprint})
    return commit


def commit_turn(root: Path, state_path: Path, message: str, trailer: str, *, scope: str,
                allow_main: bool, allow_ascii_name: bool) -> str:
    """Hold Git's real index lock while Git commits a separate, turn-only index.

    The normal commit hooks still run. An additional prepared-reference hook checks
    the exact parent/tree and the working versions under Git's reference locks.
    The receipt and prepared index allow an interrupted publication to be retried.
    """
    try:
        import fcntl
    except ImportError as exc:
        raise ValueError("this host cannot lock the turn's recovery journal") from exc
    state = json.loads(state_path.read_bytes())
    _turn_identity(root, state, allow_main)
    fingerprint = sha256_text(json.dumps(state, sort_keys=True))
    gd = repo_git_dir(root)
    directory = gd / "agent-turns" / sha256_text(state["turn_id"])
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    index, index_lock = gd / "index", gd / "index.lock"
    owner = directory / "lock-owner"
    with owner.open("ab") as mutex:
        fcntl.flock(mutex, fcntl.LOCK_EX | fcntl.LOCK_NB)
        receipt = directory / "receipt.json"
        if receipt.exists():
            saved = json.loads(receipt.read_bytes())
            if saved["fingerprint"] != fingerprint or run_git(root, "merge-base", "--is-ancestor", saved["commit"], "HEAD").returncode != 0:
                raise ValueError("previous turn receipt does not match this request or branch history")
            if index_lock.exists() and owner.samefile(index_lock):
                index_lock.unlink()
            return saved["commit"]
        try:
            os.link(owner, index_lock)
        except FileExistsError:
            if not owner.samefile(index_lock):
                raise ValueError("worktree index is locked by another operation")
        pending = directory / "pending.json"
        try:
            replay = _finish_pending(root, directory, index, fingerprint)
            if replay:
                return replay
            if any((gd / name).exists() for name in ACTIVE_OP_MARKERS):
                raise ValueError("Git operation in progress")
            staged = _check_turn_observations(root, state)
            candidate, post = directory / "candidate-index", directory / "post-index"
            candidate.unlink(missing_ok=True)
            _git_bytes(root, "read-tree", state["head"], index=candidate)
            names = [item["path"] for item in state["paths"]]
            _git_bytes(root, "add", "-A", "--", *names, index=candidate)
            _, expected = _index_entries(root, candidate)
            changed = set(os.fsdecode(path) for path in _git_bytes(root, "diff", "--cached", "--no-renames", "--name-only", "-z", state["head"], index=candidate).split(b"\0") if path)
            if changed != set(names):
                raise ValueError("Git staged an unexpected set of paths")
            hygiene = check_staged_hygiene(root, scope=scope, allow_ascii_name=allow_ascii_name, index_file=candidate)
            if not hygiene["ok"]:
                raise ValueError("\n".join(hygiene["errors"]))
            for warning in hygiene["warnings"]:
                print(f"WARNING: {warning}", file=sys.stderr)
            shutil.copy2(index, post)
            for item in state["paths"]:
                rel = item["path"]
                new = expected.get(rel)
                if _blob_work_version(root, rel, new) != item["after"]:
                    raise ValueError(f"staged blob differs from observed version: {rel}")
                if staged.get(rel) not in (item["index_before"], new):
                    raise ValueError(f"partially staged or foreign changes on turn path: {rel}")
                if new is None:
                    _git_bytes(root, "update-index", "--force-remove", "--", rel, index=post)
                else:
                    _git_bytes(root, "update-index", "--add", "--cacheinfo", new["mode"], new["oid"], rel, index=post)
            post_hash, post_entries = _index_entries(root, post)
            foreign = {k: v for k, v in staged.items() if k not in changed}
            if {k: v for k, v in post_entries.items() if k not in changed} != foreign:
                raise ValueError("prepared index would change another path")
            tree = _git_bytes(root, "write-tree", index=candidate).decode().strip()
            _store_turn(pending, {"fingerprint": fingerprint, "state": state, "allow_main": allow_main,
                                  "tree": tree, "post_index_sha256": post_hash})
            guard = "agent-turn-" + uuid4().hex
            command = shlex.join([sys.executable, "-IB", str(Path(__file__).with_name("agent-git")), "_turn-verify"])
            opts = ["-c", f"hook.{guard}.event=reference-transaction", "-c", f"hook.{guard}.command={command}"]
            if guard not in run_git(root, *opts, "hook", "list", "reference-transaction").stdout.splitlines():
                raise ValueError("Git cannot verify the expected tree under the reference lock")
            env = {"GIT_INDEX_FILE": str(candidate), "AGENT_GIT_TURN_PENDING": str(pending)}
            if allow_ascii_name:
                env[ALLOW_ASCII_NAME_ENV] = "1"
            result = run_git(root, *opts, "commit", "-m", message, "--trailer", trailer, env=env, timeout=60)
            commit = _finish_pending(root, directory, index, fingerprint)
            if not commit:
                raise ValueError(result.stderr.strip() or result.stdout.strip() or "Git did not commit the verified tree")
            return commit
        finally:
            # Keep a recovery record even on a hook veto or process interruption.
            if index_lock.exists() and owner.samefile(index_lock):
                index_lock.unlink()
            if receipt.exists():
                for name in ("candidate-index", "post-index", "pending.json"):
                    (directory / name).unlink(missing_ok=True)


def format_git_summary(
    repo: str | Path,
    *,
    check_remote: bool = False,
    check_prs: bool = False,
) -> dict[str, Any]:
    """Produce the canonical one-line output Git summary required by Layer 2."""
    root = repo_toplevel(repo)
    sym = run_git(root, "symbolic-ref", "--quiet", "--short", "HEAD")
    branch = sym.stdout.strip() if sym.returncode == 0 else "detached HEAD"
    st = run_git(root, "status", "--porcelain=v1", "--untracked-files=all")
    dirty_label = "грязь" if st.stdout.strip() else "чисто"

    close_hint = None
    try:
        base = detect_base_branch(root)
        base_name = base["local_name"]
        head_sha = run_git(root, "rev-parse", "HEAD").stdout.strip()
        if branch == base_name:
            merged_part = f"на {base_name}"
        else:
            ancestry = run_git(root, "merge-base", "--is-ancestor", head_sha, base["local_sha"]) if head_sha else None
            if ancestry is not None and ancestry.returncode == 0:
                merged_part = f"влито в {base_name}"
            elif ancestry is not None and ancestry.returncode == 1:
                cnt = run_git(root, "rev-list", "--count", f"{base['local_sha']}..HEAD")
                ahead = cnt.stdout.strip() if cnt.returncode == 0 else "?"
                merged_part = f"не влито в {base_name} (ahead {ahead})"
                if is_managed_task_branch(branch):
                    close_hint = f"Для свежего чата: влей ветку `{branch}` в `{base_name}` и закрой её в репозитории `{root}`."
            else:
                merged_part = f"не удалось проверить вливание в {base_name}"

        if not base["has_remotes"]:
            remote_part = "нет remote"
        elif check_remote:
            up = run_git(root, "rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}")
            if up.returncode == 0 and up.stdout.strip():
                up_ref = up.stdout.strip()
                lr = run_git(root, "rev-list", "--left-right", "--count", f"{up_ref}...HEAD")
                if lr.returncode == 0 and len(lr.stdout.split()) == 2:
                    behind, ahead_r = lr.stdout.split()
                    if ahead_r == "0" and behind == "0":
                        remote_part = f"отправлено на {up_ref}"
                    else:
                        remote_part = f"{up_ref} (ahead {ahead_r}, behind {behind})"
                else:
                    remote_part = "не проверялось"
            else:
                remote_part = "не отправлено на remote"
        else:
            remote_part = "не проверялось"
    except RuntimeError:
        merged_part = "базовая ветка не определена"
        remote_part = "не проверялось"

    pr_part = "не проверялось"
    if check_prs:
        gh_bin = resolve_gh_binary()
        if not gh_bin:
            pr_part = "gh недоступен"
        else:
            try:
                pr_res = subprocess.run(
                    [gh_bin, "pr", "list", "--state", "open", "--json", "number,headRefName"],
                    cwd=str(root),
                    capture_output=True,
                    text=True,
                    timeout=10,
                    check=False,
                )
                if pr_res.returncode == 0:
                    prs = json.loads(pr_res.stdout or "[]")
                    if not prs:
                        pr_part = "нет открытых PR"
                    else:
                        pr_part = ", ".join(f"#{p['number']} ({p['headRefName']})" for p in prs)
                else:
                    err_low = (pr_res.stderr or "").lower()
                    if any(
                        tok in err_low
                        for tok in (
                            "error connecting",
                            "could not resolve",
                            "network",
                            "operation not permitted",
                            "connection refused",
                            "timed out",
                        )
                    ):
                        pr_part = "gh недоступен"
                    else:
                        pr_part = "ошибка проверки gh"
            except (OSError, subprocess.SubprocessError, json.JSONDecodeError):
                pr_part = "gh недоступен"

    line = f"`{branch}` ({dirty_label}) / {merged_part} / remote: {remote_part} / открытые PR: {pr_part}"
    return {
        "repo": str(root),
        "branch": branch,
        "dirty": dirty_label == "грязь",
        "merged_status": merged_part,
        "remote_status": remote_part,
        "pr_status": pr_part,
        "summary_line": line,
        "close_hint": close_hint,
    }


def verify_remote_base_and_ancestry(
    repo: str | Path,
    *,
    tip: str,
    base: dict[str, Any],
    accept_squash: bool = False,
) -> dict[str, Any]:
    """Verify live remote base SHA via `git ls-remote` and confirm `tip` is incorporated into it."""
    root = repo_toplevel(repo)
    up = run_git(
        root,
        "for-each-ref",
        "--format=%(upstream:remotename)%09%(upstream:remoteref)",
        "--",
        base["local_ref"],
    )
    fields = up.stdout.rstrip("\n").split("\t")
    if up.returncode != 0 or len(fields) != 2 or not fields[0] or not fields[1].startswith("refs/heads/"):
        return {"ok": False, "reason": "base_remote_identity_unavailable"}
    remote_name, remote_ref = fields
    ls = run_git(root, "ls-remote", "--exit-code", "--refs", "--", remote_name, remote_ref, timeout=20)
    if ls.returncode != 0:
        return {"ok": False, "reason": "live_server_base_unavailable"}
    lines = [ln for ln in ls.stdout.splitlines() if ln.strip()]
    if len(lines) != 1 or not lines[0].endswith(f"\t{remote_ref}"):
        return {"ok": False, "reason": "live_server_base_unavailable"}
    live_base_sha = lines[0].split("\t", 1)[0]
    if live_base_sha != base["local_sha"]:
        return {
            "ok": False,
            "reason": "live_server_base_changed",
            "live_base_sha": live_base_sha,
            "local_base_sha": base["local_sha"],
        }
    is_anc = run_git(root, "merge-base", "--is-ancestor", tip, live_base_sha).returncode == 0
    if not is_anc:
        if not accept_squash:
            return {"ok": False, "reason": "remote_base_ancestry_not_confirmed"}
        mt = check_in_memory_merge(root, live_base_sha, tip)
        peq = check_patch_equivalence(root, live_base_sha, tip)
        if not (mt.get("tree_equals_base") or peq):
            return {"ok": False, "reason": "remote_base_squash_equivalence_not_confirmed"}
    return {"ok": True, "remote": remote_name, "remote_ref": remote_ref, "live_base_sha": live_base_sha}


# Resolve the base interpreter before close can remove a worktree's virtualenv.
_DELETE_REF_PYTHON = os.path.realpath(getattr(sys, "_base_executable", None) or sys.executable)
_DELETE_REF_HOOK = """
import json
import os
import subprocess
import sys


def verify():
    expected = json.loads(os.environ["AGENT_GIT_TX_EXPECTATION"])
    ref = os.fsencode(expected["ref"])
    tip = expected["tip"].encode("ascii")
    zero = b"0" * len(tip)
    heads = []
    for line in sys.stdin.buffer.read().splitlines():
        if line:
            old, new, name = line.split(b" ", 2)
            if name.startswith(b"refs/heads/"):
                heads.append((old, new, name))
    if heads == [(tip, zero, ref)]:
        return True
    if heads != [(zero, zero, ref)]:
        return False

    # git branch -d can leave the old OID unspecified. In the prepared
    # phase the ref is locked, and its current value is still readable.
    actual = subprocess.run(
        ["git", "rev-parse", "--verify", "--end-of-options", expected["ref"]],
        capture_output=True,
        check=False,
    )
    return actual.returncode == 0 and actual.stdout.strip() == tip


if sys.argv[1] == "prepared":
    try:
        allowed = verify()
    except (KeyError, OSError, TypeError, ValueError):
        allowed = False
    if not allowed:
        print("agent-git tx veto: unexpected ref or tip changed under lock", file=sys.stderr)
        sys.exit(1)
"""


def delete_local_branch_guarded(
    repo: str | Path,
    *,
    branch: str,
    expected_tip: str,
    base_name: str,
    allow_local_only: bool = True,
    verify_remote: bool = False,
    accept_squash: bool = False,
    session_hash: str | None = None,
    force_lease: bool = False,
) -> dict[str, Any]:
    """Delete one verified local task branch under a command-scoped reference-transaction hook.

    Level 3 (local close, `verify_remote=False`): requires clean base worktree on `main`/`master`,
    no active peer WorktreeLease, branch not checked out in any worktree, local ancestry
    (`GIT_NO_REPLACE_OBJECTS=1 git merge-base --is-ancestor`), and command-scoped
    `reference-transaction` tip lock — without calling network `git ls-remote`.
    Level 1 (`verify_remote=True`, used with `--delete-remote`): additionally verifies live
    server base via `git ls-remote`.
    """
    root = repo_toplevel(repo)
    if not is_managed_task_branch(branch):
        return {"status": "deferred", "reason": "not_a_managed_task_branch"}
    if not OID_RE.fullmatch(expected_tip):
        return {"status": "deferred", "reason": "full_accepted_commit_required"}

    ref = f"refs/heads/{branch}"
    exists = run_git(root, "show-ref", "--exists", ref).returncode
    if exists == 2:
        return {"status": "already_absent", "branch": branch}
    if exists != 0:
        return {"status": "deferred", "reason": "local_ref_unreadable"}

    actual_tip = run_git(root, "rev-parse", "--verify", ref).stdout.strip()
    if actual_tip != expected_tip:
        return {"status": "deferred", "reason": "accepted_tip_changed", "actual_tip": actual_tip}

    base = detect_base_branch(root, explicit_base=base_name)
    head_ref = run_git(root, "symbolic-ref", "-q", "HEAD").stdout.strip()
    if head_ref != base["local_ref"]:
        return {
            "status": "deferred",
            "reason": "head_not_on_base_branch",
            "expected_head": base["local_ref"],
            "actual_head": head_ref or "detached",
        }

    if not is_worktree_clean(root):
        return {"status": "deferred", "reason": "worktree_dirty"}

    lease = read_lease(root)
    if lease and not force_lease:
        sess = session_hash or current_session_hash()
        if classify_lease(lease, session_hash=sess) == "active_peer":
            return {"status": "deferred", "reason": "active_peer_lease"}

    worktrees = parse_worktrees(root)
    if any(w.get("branch") == ref for w in worktrees):
        return {"status": "deferred", "reason": "used_by_worktree"}

    # Network `git ls-remote` is required ONLY when remote verification/deletion is requested
    if verify_remote:
        if not base["local_only"]:
            rv = verify_remote_base_and_ancestry(root, tip=expected_tip, base=base, accept_squash=accept_squash)
            if not rv["ok"]:
                return {"status": "deferred", "reason": rv["reason"]}
        elif not allow_local_only and base["has_remotes"]:
            return {"status": "deferred", "reason": "base_has_no_remote_upstream"}

    # Ancestry or verified squash-merge equivalence
    is_anc = run_git(root, "merge-base", "--is-ancestor", expected_tip, base["local_sha"]).returncode == 0
    delete_flag = "-d"
    if not is_anc:
        if not accept_squash:
            return {"status": "deferred", "reason": "ancestry_not_confirmed"}
        mt = check_in_memory_merge(root, base["local_sha"], expected_tip)
        peq = check_patch_equivalence(root, base["local_sha"], expected_tip)
        if not (mt.get("tree_equals_base") or peq):
            return {"status": "deferred", "reason": "squash_equivalence_not_confirmed"}
        delete_flag = "-D"

    # The CLI itself may have lived in the worktree that close just removed.
    hook_name = "agent-git-close-" + uuid4().hex[:12]
    hook_cmd = shlex.join([_DELETE_REF_PYTHON, "-I", "-B", "-c", _DELETE_REF_HOOK])
    hook_opts = [
        "-c", f"hook.{hook_name}.event=reference-transaction",
        "-c", f"hook.{hook_name}.command={hook_cmd}",
    ]
    listed = run_git(root, *hook_opts, "hook", "list", "reference-transaction")
    if listed.returncode != 0 or hook_name not in listed.stdout.splitlines():
        return {"status": "deferred", "reason": "git_cannot_guard_expected_tip"}

    tx_env = {
        "AGENT_GIT_TX_EXPECTATION": json.dumps({
            "ref": ref,
            "tip": expected_tip,
        })
    }
    del_res = run_git(root, *hook_opts, "branch", delete_flag, "--", branch, env=tx_env, timeout=30)
    post_exists = run_git(root, "show-ref", "--exists", ref).returncode
    if post_exists == 2:
        return {
            "status": "deleted" if del_res.returncode == 0 else "absent_after_warning",
            "branch": branch,
            "tip": expected_tip,
            "mode": "squash_verified" if delete_flag == "-D" else "ancestor",
        }
    return {
        "status": "deferred",
        "reason": "git_declined_branch_deletion",
        "stderr": del_res.stderr.strip(),
    }
