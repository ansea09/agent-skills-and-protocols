# Clean Worktree Guard Plugin

This plugin distributes the public `clean-worktree-guard` Codex skill as a source
artifact. It provides a pre-edit Git admission gate, a read-only scanner for
merged local branches and clean merged worktrees, and a guarded post-merge branch
finisher supporting single and batch deletion.

## What Is Included

- `skills/clean-worktree-guard/README.md`
- `skills/clean-worktree-guard/SKILL.md`
- `skills/clean-worktree-guard/agents/`
- `skills/clean-worktree-guard/scripts/start-work.sh`
- `skills/clean-worktree-guard/scripts/inspect-branches.py`
- `skills/clean-worktree-guard/scripts/finish-branch.py`
- `skills/clean-worktree-guard/tests/test_finish_branch.py`

## What Is Not Included

This plugin intentionally does not include host-specific settings or Git hooks:

- machine-specific absolute paths or personal shell wrappers;
- repository `.git/hooks/` installations or agent lifecycle hooks (`hooks.json`);
- automatic `git stash`, `git reset`, `git branch -D`, or automatic worktree
  removal.

## Runtime Contract

The bundled scripts require only POSIX `sh`, `git`, and Python 3 (standard
library only):

- Pre-edit admission gate: `scripts/start-work.sh --slug <task-slug> --scope <any|infra|skill:name>`
- Read-only branch and worktree inventory: `python3 -B scripts/inspect-branches.py --repo <repo>`
- Guarded post-merge branch closure: `python3 -B scripts/finish-branch.py --repo <repo> --branch <codex/...> --tip <sha> --base <local-base>` (or `--batch-json <path|->` for an explicitly approved list)

## Validation

From the repository root:

```bash
SKILLS_VALIDATE_ONLY=clean-worktree-guard scripts/validate-skills.sh
scripts/validate-plugins.sh
python3 -B skills/clean-worktree-guard/tests/test_finish_branch.py
```
