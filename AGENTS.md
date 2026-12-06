# Repository `codex-skills-and-protocols`: Portable Skills, Protocols & Governance (`X3`, `public-oss`)

Public open-source repository (`public-oss`) publishing portable agent skills (`skills/`), Codex marketplace plugins (`plugins/`), source-only profile adapters, FPF-backed response protocols (`protocols/`), and the three-axis governance package (`docs/`, `governance/`). Runtime global rules (`X2`) and FPF task admission (`T0–T3`) retain priority and are not duplicated here.

## Scope & Key Entry Points
- `skills/` & `plugins/` — portable skill packages (`fpf-work-guide`, `clean-worktree-guard`, `doc-to-md`, `speech-to-md`) and plugin manifests (`registry.yaml`, `skills-index.md`).
- `docs/` & `governance/` — canonical policies (`docs/policies/git-branch-and-worktree-policy.md`, `docs/agent-governance-information-architecture.md`), Layer 2 rule templates, and Layer 4 hooks (`governance/layer-4-hooks/portable_guard_common.py`, `git_worktree_guard.py`).
- `protocols/` & `scripts/` — FPF-backed classification/routing protocols and repository validation scripts (`agent-git`, `validate-*.py`, `validate-*.sh`).

## Repository Invariants & Validation (`python3 -B`)
1. Public-package hygiene (`check-staged` / `Y5`): never commit host-specific absolute paths, personal secrets, `.DS_Store`, `__pycache__`, or private workspace data.
2. Always pass `-B` (`PYTHONDONTWRITEBYTECODE=1`) to every Python invocation.
3. Run targeted non-socket checks from the repository root before committing:
   - `python3 -B -m unittest discover -s skills/clean-worktree-guard/tests -p "test_*.py"`
   - `python3 -B governance/layer-4-hooks/test_git_worktree_guard.py`
   - `python3 -B scripts/validate-protocols.py` and `python3 -B scripts/test-skill-validation.py`
4. Keep `portable_guard_common.py` synchronized with downstream consumers when modified; never push or open PRs without explicit owner authorization.
