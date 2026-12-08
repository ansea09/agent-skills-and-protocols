#!/usr/bin/env python3
"""Portable pure parsing helpers for cross-agent Git and FPF guard hooks.

Provides zero-dependency (Python 3.9+ standard library only) pure parsers for:
- shell tokenization and top-level segment splitting (`shlex`);
- quote/code-span stripping and explicit FPF waiver detection;
- Git global flags, `-C` directories, subcommand extraction, and read-only checks;
- `agent-git` / `inspect-branches.py` read-only invocation checks;
- managed task branch (`agent/*`, `codex/*`) deletion detection;
- `Co-Authored-By` agent trailer verification.

No external dependencies, no state/network I/O, and no machine- or domain-specific rules.
"""

from __future__ import annotations

import os
from pathlib import Path
import re
import shlex
from typing import Optional


ANTIGRAVITY_TRAILER = "Co-Authored-By: Antigravity <noreply@google.com>"
CODEX_TRAILER = "Co-Authored-By: Codex <noreply@openai.com>"
DEEPSEEK_TRAILER = "Co-Authored-By: DeepSeek <noreply@deepseek.com>"
CLAUDE_TRAILER = "Co-Authored-By: Claude <noreply@anthropic.com>"
ACTIVE_AGENT_TRAILERS: tuple[str, ...] = (ANTIGRAVITY_TRAILER, CODEX_TRAILER, DEEPSEEK_TRAILER)
LEGACY_COMPAT_TRAILERS: tuple[str, ...] = (CLAUDE_TRAILER,)
KNOWN_AGENT_TRAILERS: tuple[str, ...] = ACTIVE_AGENT_TRAILERS + LEGACY_COMPAT_TRAILERS

_TRAILER_BODY_PATTERN = (
    r"co-authored-by:\s*"
    r"(?:antigravity\s*<noreply@google\.com>|codex\s*<noreply@openai\.com>|"
    r"deepseek\s*<noreply@deepseek\.com>|claude\s*<noreply@anthropic\.com>)"
)
AGENT_TRAILER_LINE_RE = re.compile(
    r"(?im)^\s*" + _TRAILER_BODY_PATTERN + r"\s*$"
)
AGENT_TRAILER_INLINE_RE = re.compile(_TRAILER_BODY_PATTERN, re.IGNORECASE)

GIT_GLOBAL_OPTS_WITH_ARG = frozenset({
    "-C",
    "-c",
    "--git-dir",
    "--work-tree",
    "--namespace",
    "--config-env",
    "--super-prefix",
    "--exec-path",
})

READONLY_GIT_GLOBAL_FLAGS = frozenset({
    "--no-pager",
    "--no-optional-locks",
})

READONLY_GIT_SUBCOMMANDS = frozenset({
    "status",
    "diff",
    "log",
    "show",
    "rev-parse",
    "describe",
    "shortlog",
})

_READONLY_BRANCH_FLAGS = frozenset({
    "--show-current",
    "--list",
    "-l",
    "-a",
    "--all",
    "-r",
    "--remotes",
    "-v",
    "-vv",
    "--verbose",
    "--merged",
    "--no-merged",
    "--contains",
    "--no-contains",
    "--points-at",
    "--color",
    "--no-color",
    "--abbrev",
    "--no-abbrev",
    "--column",
    "--no-column",
    "-i",
    "--ignore-case",
})

_READONLY_BRANCH_VALUE_FLAGS = frozenset({
    "--contains",
    "--no-contains",
    "--points-at",
    "--merged",
    "--no-merged",
    "--format",
    "--sort",
    "--color",
    "--abbrev",
    "--list",
    "-l",
})

_MUTATING_BRANCH_FLAGS = frozenset({
    "-d",
    "-D",
    "-m",
    "-M",
    "-c",
    "-C",
    "-f",
    "-u",
    "--delete",
    "--move",
    "--copy",
    "--force",
    "--set-upstream-to",
    "--unset-upstream",
    "--edit-description",
    "--track",
    "--no-track",
    "--create-reflog",
})

MANAGED_TASK_BRANCH_RE = re.compile(r"^(?:agent/[a-z0-9][a-z0-9._-]*/.+|codex/.+)$")

READONLY_AGENT_GIT_SUBCOMMANDS = frozenset({
    "status",
    "summary",
    "doctor",
    "-h",
    "--help",
})

_AGENT_GIT_VALUE_FLAGS = frozenset({
    "--repo",
    "--base",
    "--cleanup-base",
    "--prefix",
    "--runtime",
    "--format",
})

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

_INSPECT_BRANCHES_BOOL_FLAGS: frozenset[str] = frozenset({
    "-h",
    "--help",
    "--guard-output",
    "--local-only",
})

_INSPECT_BRANCHES_VALUE_FLAGS: frozenset[str] = frozenset({
    "--repo",
    "--task-prefix",
    "--requested",
    "--base",
    "--only-branch",
})

_BRANCH_DELETE_VALUE_FLAGS = frozenset({
    "--format",
    "--sort",
    "--color",
    "--abbrev",
    "--contains",
    "--no-contains",
    "--merged",
    "--no-merged",
    "--points-at",
})

# Waiver detection patterns (shared across runtimes).
_FENCED_CODE_RE = re.compile(r"(?ms)^[ \t]*(?:```|~~~).*?^[ \t]*(?:```|~~~)[ \t]*$")
_INLINE_CODE_RE = re.compile(r"`[^`\n]+`")
_BLOCKQUOTE_LINE_RE = re.compile(r"(?m)^[ \t]*>.*$")
_DOUBLE_QUOTED_RE = re.compile(r'"[^"\n]{1,300}"')
_GUILLEMET_QUOTED_RE = re.compile(r"«[^»\n]{1,300}»")
_CURLY_QUOTED_RE = re.compile(r"“[^”\n]{1,300}”")
_SINGLE_QUOTED_RE = re.compile(r"(?<!\w)'[^'\n]{1,300}'(?!\w)")

_EXAMPLE_HEADER_RE = re.compile(
    r"^\s*(?:пример|example|образец|цитата|sample)\s*:\s*$",
    re.IGNORECASE,
)

_EXPLICIT_BAN_RE = re.compile(
    r"(?:"
    # Russian explicit prohibition tied directly to FPF / fpf-work-guide
    r"(?<![\w/])не\s+(?:применяй(?:те)?|используй(?:те)?|запускай(?:те)?|читай(?:те)?|включай(?:те)?|вызывай(?:те)?)"
    r"(?:\s+(?:сейчас|тут|здесь|пожалуйста|"
    r"(?:в|на|для)\s+(?:этой|этом|этого|данной|данном|текущей|текущем)\s+\S+)){0,3}"
    r"\s+(?:(?:навык\w*|скилл\w*|протокол\w*|допуск\w*|режим\w*|правил\w*)\s+){0,2}"
    r"(?:(?:/|\$)?fpf-work-guide\b|fpf\b)"
    r"|"
    # English explicit prohibition tied directly to FPF / fpf-work-guide
    r"(?<![\w/])(?:do\s+not|don't|dont)\s+(?:use|apply|run|invoke|load|read)"
    r"(?:\s+(?:the\s+)?(?:skill\s+|protocol\s+)?)?"
    r"(?:(?:/|\$)?fpf-work-guide\b|fpf\b)"
    r")",
    re.IGNORECASE,
)

_WAIVER_MARKER_RE = re.compile(
    r"(?:\[\s*no[-_\s]?fpf\s*\]|(?<![\w/])(?:без\s+fpf|(?:no|skip|without)\s+fpf)(?!\w))",
    re.IGNORECASE,
)

_POST_MARKER_BLOCK_RE = re.compile(
    r"^\s*(?:нельзя|не\b|запрещено|означает|значит|это\b|работает|должн\w*|"
    r"нужно|необходимо|is\b|means\b|cannot\b|must\b|should\b)",
    re.IGNORECASE,
)

_PRE_MARKER_META_RE = re.compile(
    r"(?:обработк\w*|поддержк\w*|пропуск\w*|маркер\w*|тег\w*|фраз\w*|строк\w*|"
    r"слов\w*|пример\w*|паттерн\w*|триггер\w*|отмен\w*|значит|означает|"
    r"работает|срабатыва\w*|handle|handling|parse|parsing|marker|tag|phrase|"
    r"example|means)\s*$",
    re.IGNORECASE,
)

_PRE_MARKER_NEGATION_RE = re.compile(
    r"(?:^|[\s,(;])(?:не|нельзя|никогда|запрещено|don't|do\s+not|never)"
    r"\s+(?:[^\s,.;:!?()\[\]]+\s+){0,2}$",
    re.IGNORECASE,
)


def has_valid_agent_trailer(text: str, *, line_anchored: bool = True) -> bool:
    """Return True if text contains a valid agent Co-Authored-By trailer."""
    if not text:
        return False
    pattern = AGENT_TRAILER_LINE_RE if line_anchored else AGENT_TRAILER_INLINE_RE
    return bool(pattern.search(text))


def _strip_quoted_and_code_spans(text: str) -> str:
    cleaned = _FENCED_CODE_RE.sub(" ", text)
    cleaned = _BLOCKQUOTE_LINE_RE.sub("", cleaned)
    cleaned = _INLINE_CODE_RE.sub(" ", cleaned)
    cleaned = _DOUBLE_QUOTED_RE.sub(" ", cleaned)
    cleaned = _GUILLEMET_QUOTED_RE.sub(" ", cleaned)
    cleaned = _CURLY_QUOTED_RE.sub(" ", cleaned)
    cleaned = _SINGLE_QUOTED_RE.sub(" ", cleaned)
    return cleaned


def has_fpf_waiver(text: str) -> bool:
    """Detect an explicit user FPF waiver while ignoring quotes, code, examples, and meta-mentions."""
    if not isinstance(text, str) or not text.strip():
        return False

    cleaned = _strip_quoted_and_code_spans(text)
    lines = cleaned.splitlines()
    active_lines: list[str] = []
    skip_next = False
    for line in lines:
        if skip_next:
            skip_next = False
            continue
        if _EXAMPLE_HEADER_RE.match(line):
            skip_next = True
            continue
        active_lines.append(line)

    for line in active_lines:
        if _EXPLICIT_BAN_RE.search(line):
            return True
        for match in _WAIVER_MARKER_RE.finditer(line):
            before = line[: match.start()]
            after = line[match.end() :]
            if _POST_MARKER_BLOCK_RE.match(after):
                continue
            if _PRE_MARKER_META_RE.search(before):
                continue
            matched_low = match.group(0).strip().lower()
            if not matched_low.startswith("[") and _PRE_MARKER_NEGATION_RE.search(before):
                continue
            return True
    return False


def lex_shell_tokens(cmd: str, *, punctuation_chars: str) -> Optional[list[str]]:
    """Tokenize a shell command with shlex, returning None on syntax/ValueError."""
    try:
        lexer = shlex.shlex(cmd, posix=True, punctuation_chars=punctuation_chars)
        lexer.whitespace = " \t\r"
        lexer.whitespace_split = True
        return list(lexer)
    except ValueError:
        return None


def split_shell_segments(cmd: str) -> Optional[list[list[str]]]:
    """Split a shell command into top-level command segments, or None on shlex ValueError."""
    raw_tokens = lex_shell_tokens(cmd, punctuation_chars=";&|\n")
    if raw_tokens is None:
        return None

    segments: list[list[str]] = []
    current: list[str] = []
    for tok in raw_tokens:
        if tok in (";", "&", "&&", "|", "||") or (tok and set(tok) <= {";", "&", "|", "\n"}):
            if current:
                segments.append(current)
                current = []
        else:
            current.append(tok)
    if current:
        segments.append(current)
    return segments


def extract_git_c_dirs(tokens: list[str]) -> list[str]:
    """Extract all `-C <dir>` / `-C<dir>` directories preceding the git subcommand."""
    dirs: list[str] = []
    idx = 0
    while idx < len(tokens) and re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", tokens[idx]):
        idx += 1
    if idx >= len(tokens) or os.path.basename(tokens[idx]) != "git":
        return dirs
    idx += 1
    while idx < len(tokens):
        tok = tokens[idx]
        if tok == "--":
            break
        if tok == "-C" and idx + 1 < len(tokens):
            dirs.append(tokens[idx + 1])
            idx += 2
            continue
        if tok.startswith("-C") and len(tok) > 2:
            dirs.append(tok[2:])
            idx += 1
            continue
        if tok in GIT_GLOBAL_OPTS_WITH_ARG:
            idx += 2
            continue
        if any(tok.startswith(opt + "=") for opt in GIT_GLOBAL_OPTS_WITH_ARG):
            idx += 1
            continue
        if tok.startswith("-"):
            idx += 1
            continue
        break
    return dirs


def extract_git_subcommand(tokens: list[str]) -> Optional[tuple[str, list[str]]]:
    """Return `(subcommand, sub_args)` for a git invocation, or None."""
    idx = 0
    while idx < len(tokens) and re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", tokens[idx]):
        idx += 1
    if idx >= len(tokens) or os.path.basename(tokens[idx]) != "git":
        return None
    idx += 1
    while idx < len(tokens):
        tok = tokens[idx]
        if tok == "--":
            idx += 1
            break
        if tok in GIT_GLOBAL_OPTS_WITH_ARG:
            idx += 2
            continue
        if tok.startswith("-C") and len(tok) > 2:
            idx += 1
            continue
        if any(tok.startswith(opt + "=") for opt in GIT_GLOBAL_OPTS_WITH_ARG):
            idx += 1
            continue
        if tok.startswith("-"):
            idx += 1
            continue
        return tok, tokens[idx + 1 :]
    return None


def is_readonly_git_tokens(tokens: list[str]) -> bool:
    """Return True only for safe read-only git commands (allowing -C, --no-pager, --no-optional-locks)."""
    if not tokens or Path(tokens[0]).name != "git":
        return False

    idx = 1
    while idx < len(tokens):
        tok = tokens[idx]
        if tok == "-C":
            if idx + 1 >= len(tokens):
                return False
            idx += 2
            continue
        if tok.startswith("-C") and len(tok) > 2:
            idx += 1
            continue
        if tok in READONLY_GIT_GLOBAL_FLAGS:
            idx += 1
            continue
        if tok.startswith("-"):
            # Reject arbitrary global flags such as -c, --config-env, --exec-path, etc.
            return False
        break

    if idx >= len(tokens):
        return False
    sub = tokens[idx]
    sub_args = tokens[idx + 1 :]

    if sub in READONLY_GIT_SUBCOMMANDS:
        if sub == "diff":
            for arg in sub_args:
                if arg == "--output" or arg.startswith("--output="):
                    return False
        return True

    if sub == "branch":
        return _is_readonly_git_branch_args(sub_args)

    return False


def _is_readonly_git_branch_args(sub_args: list[str]) -> bool:
    """Allow only listing/inspection git branch invocations; reject branch creation or mutation."""
    i = 0
    saw_list_flag = False
    while i < len(sub_args):
        arg = sub_args[i]
        if arg in _MUTATING_BRANCH_FLAGS or any(
            arg.startswith(flag + "=") for flag in ("--set-upstream-to", "--track")
        ):
            return False
        if arg in ("--list", "-l"):
            saw_list_flag = True
            i += 1
            continue
        if arg in _READONLY_BRANCH_VALUE_FLAGS:
            # Consume optional/required value argument when present and not another flag.
            if i + 1 < len(sub_args) and not sub_args[i + 1].startswith("-"):
                i += 2
            else:
                i += 1
            continue
        if any(arg.startswith(flag + "=") for flag in _READONLY_BRANCH_VALUE_FLAGS):
            i += 1
            continue
        if arg in _READONLY_BRANCH_FLAGS:
            i += 1
            continue
        if arg.startswith("-"):
            return False
        # Positional argument is only read-only as a pattern for --list / -l.
        if saw_list_flag:
            i += 1
            continue
        return False
    return True


def lift_above_dot_git(path: Path) -> Path:
    """If path is or lies inside a `.git` segment, return its parent above `.git`."""
    parts = path.parts
    for idx, part in enumerate(parts):
        if part == ".git":
            if idx == 0:
                return Path("/")
            return Path(*parts[:idx])
    return path


def is_readonly_agent_git_tokens(tokens: list[str]) -> bool:
    """Return True for read-only `agent-git` subcommands (`status`, `summary`, `doctor`) or `inspect-branches.py`."""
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
        t_idx = 0
        while t_idx < len(rest):
            arg = rest[t_idx]
            if arg in _INSPECT_BRANCHES_BOOL_FLAGS:
                t_idx += 1
                continue
            if arg in _INSPECT_BRANCHES_VALUE_FLAGS:
                if t_idx + 1 >= len(rest):
                    return False
                t_idx += 2
                continue
            if any(arg.startswith(flag + "=") for flag in _INSPECT_BRANCHES_VALUE_FLAGS):
                t_idx += 1
                continue
            return False
        return True

    if head != "agent-git":
        return False

    # Parse optional global flags before subcommand (e.g. --repo <dir>)
    pos = 0
    while pos < len(rest):
        tok = rest[pos]
        if tok in ("-h", "--help"):
            return True
        if tok in ("status", "summary", "doctor"):
            tail = rest[pos + 1 :]
            bool_flags = _AGENT_GIT_SUBCOMMAND_BOOL_FLAGS[tok]
            val_flags = _AGENT_GIT_SUBCOMMAND_VALUE_FLAGS[tok]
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
                if any(arg.startswith(flag + "=") for flag in val_flags):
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
    extracted = extract_git_subcommand(tokens)
    if extracted is None or extracted[0] != "branch":
        return []
    sub_args = extracted[1]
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
    return [b for b in positionals if MANAGED_TASK_BRANCH_RE.match(b)]
