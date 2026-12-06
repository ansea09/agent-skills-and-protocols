# Agent Skills and Protocols

Russian version: [`README.ru.md`](README.ru.md)

This repository publishes reusable Codex skills, Codex plugin packages, Claude Code install profiles, and FPF-backed protocol documentation.

Use it when you want to:

- install a public skill for Codex;
- install a Codex plugin that bundles a public skill;
- install a Claude Code profile for a supported public skill;
- inspect how skills, plugins, runtime files, and local state are separated;
- contribute fixes without publishing private local configuration.

## Choose What To Install

Pick a skill by the task you want to solve (all four are available both as staged skills under `skills/` and as Codex plugins under `plugins/`):

| You want to | Skill / Plugin | Start here |
| --- | --- | --- |
| Make an agent verify current FPF context and apply FPF-backed protocols before substantive work | [`fpf-work-guide`](skills/fpf-work-guide/) | [`skills/fpf-work-guide/README.md`](skills/fpf-work-guide/README.md) |
| Convert trusted local documents (PDF, DOCX, XLSX, EPUB, etc.) to Markdown | [`doc-to-md`](skills/doc-to-md/) | [`skills/doc-to-md/README.md`](skills/doc-to-md/README.md) |
| Transcribe trusted local speech audio or package transcripts into Markdown bundles | [`speech-to-md`](skills/speech-to-md/) | [`skills/speech-to-md/README.md`](skills/speech-to-md/README.md) |
| Enforce clean Git worktree admission, inspect merged branches/worktrees, and safely close merged `codex/*` branches | [`clean-worktree-guard`](skills/clean-worktree-guard/) | [`skills/clean-worktree-guard/README.md`](skills/clean-worktree-guard/README.md) |

Full inventory: [`skills-index.md`](skills-index.md).

**Choose your installation path:**
- **Codex plugin marketplace (recommended):** [`plugins/`](plugins/) and `.agents/plugins/marketplace.json` — or use the prompt-first guide for non-technical users: [`docs/install-plugins-for-nontechnical-users.md`](docs/install-plugins-for-nontechnical-users.md) (RU).
- **Manual skill copy:** copy from [`skills/`](skills/) (see below and [`docs/install.md`](docs/install.md)).
- **Claude Code:** use source-only install profiles under [`claude-code/`](claude-code/).

## Policies And Agent Governance

Cross-agent operational policies and the public **three-axis governance package (`X × Y × Z`)** ([`governance/`](governance/README.md)):

- **`X1` (Canonical Policies):** [Git Branch and Worktree Policy v2.3](docs/policies/git-branch-and-worktree-policy.md) (RU) and [Three-Axis Agent Governance Information Architecture v2.0 (`X × Y × Z`)](docs/agent-governance-information-architecture.md) (RU).
- **`X2` (Always-On Rule Templates):** portable templates in [`governance/layer-2-rules/`](governance/layer-2-rules/) (`AGENTS.git.md` for Codex, `antigravity-rules-git.md` for Antigravity).
- **`X4` / `Y4` (On-Demand Skills & CLI):** [`skills/clean-worktree-guard/`](skills/clean-worktree-guard/) and [`plugins/clean-worktree-guard/`](plugins/clean-worktree-guard/) (including `agent-git`).
- **`Y2–Y3` / `Y5` (Deterministic Hooks):** portable parser kernel, `PreToolUse` / `PostToolUse` guard, and fail-closed Git hooks in [`governance/layer-4-hooks/`](governance/layer-4-hooks/) (`portable_guard_common.py`, `git_worktree_guard.py`, `test_git_worktree_guard.py`, `pre-commit.sample`, `pre-push.sample`).
- [FPF-Backed Response Protocols](protocols/README.md) — protocol definitions, classification, routing rules, checklists, and SOPs.
- [Skill Artifact Model](docs/skill-artifact-model.md) — separation of staged source, plugins, runtimes, caches, and private local state.

## Quick Start

For most Codex users, start with `fpf-work-guide` (and add `clean-worktree-guard` if agents work across Git branches or worktrees).

If your Codex setup supports repo-local plugin marketplace discovery, use the plugin package:

```text
.agents/plugins/marketplace.json
```

Available plugin packages:

- [`plugins/fpf-work-guide`](plugins/fpf-work-guide/)
- [`plugins/doc-to-md`](plugins/doc-to-md/)
- [`plugins/speech-to-md`](plugins/speech-to-md/)
- [`plugins/clean-worktree-guard`](plugins/clean-worktree-guard/)

If plugin marketplace discovery is not available, install the skill manually.

## Install Manually For Codex

Manual installation copies public skill source into the skill directory used by your local agent runtime.

Recommended user-scoped target:

```bash
export CODEX_SKILLS_TARGET="${CODEX_SKILLS_TARGET:-$HOME/.agents/skills}"
mkdir -p "$CODEX_SKILLS_TARGET"
```

Install `fpf-work-guide`:

```bash
cp -R skills/fpf-work-guide "$CODEX_SKILLS_TARGET/"
bash "$CODEX_SKILLS_TARGET/fpf-work-guide/scripts/fpf-work-guide-doctor" --write-state
```

Install `doc-to-md` and build its core runtime:

```bash
cp -R skills/doc-to-md "$CODEX_SKILLS_TARGET/"
bash "$CODEX_SKILLS_TARGET/doc-to-md/scripts/install.sh"
```

Install `speech-to-md` and its command shim:

```bash
cp -R skills/speech-to-md "$CODEX_SKILLS_TARGET/"
bash "$CODEX_SKILLS_TARGET/speech-to-md/scripts/install.sh"
speech-to-md --doctor
```

Local ASR needs user-installed `whisper-cli` and a model. MP3/M4A and other
container normalization paths also need local `ffmpeg`; the public skill does
not bundle those runtime binaries or models.

Install `clean-worktree-guard` (uses POSIX `sh`, `git`, and Python 3 standard library):

```bash
cp -R skills/clean-worktree-guard "$CODEX_SKILLS_TARGET/"
python3 -B "$CODEX_SKILLS_TARGET/clean-worktree-guard/tests/test_finish_branch.py"
```

For legacy Codex setups that still load skills from `${CODEX_HOME:-$HOME/.codex}/skills`, or for WSL and non-default paths, read [`docs/install.md`](docs/install.md).

## Install In Claude Code

Claude Code does not use Codex plugins. Use source-only install profiles under [`claude-code/`](claude-code/).

Current profile:

- [`claude-code/fpf-work-guide`](claude-code/fpf-work-guide/) installs Claude Code slash commands and a subagent that invoke the public `fpf-work-guide` skill.

## What Gets Installed Locally

This repository separates source, packaging, runtime dependencies, and generated files.

| Layer | Examples | Published here? |
| --- | --- | --- |
| Public skill source | `skills/fpf-work-guide`, `skills/doc-to-md`, `skills/speech-to-md`, `skills/clean-worktree-guard` | Yes |
| Codex plugin package | `plugins/fpf-work-guide`, `plugins/doc-to-md`, `plugins/speech-to-md`, `plugins/clean-worktree-guard` | Yes |
| Claude Code profile | `claude-code/fpf-work-guide` | Yes |
| Runtime dependencies | Python virtual environments, installed command shims, OCR tools, ASR models, external ASR binaries | No |
| Local state and cache | `.fpf-update`, FPF caches, logs | No |
| Generated outputs | Markdown files, OCR PDFs, audit bundles | No |
| Private local policy | Personal defaults, private overlays, local launchers | No |

Detailed model: [`docs/skill-artifact-model.md`](docs/skill-artifact-model.md).

## If Something Fails

Open an issue or PR for:

- installation failures;
- unclear diagnostics;
- portability problems on another OS, shell, or agent runtime;
- documentation errors;
- changes needed for a real workflow without publishing private local state.

Include:

- skill or plugin name;
- OS and runtime;
- installation path;
- command you ran;
- diagnostic output or warning.

For `fpf-work-guide`, include whether the run used fresh data or the current cached copy when that status is shown.

## Maintainer Docs

Use these before publishing or reviewing changes:

- [`docs/install.md`](docs/install.md)
- [`docs/validation.md`](docs/validation.md)
- [`docs/skill-artifact-model.md`](docs/skill-artifact-model.md)
- [`docs/workflows/promote-local-skills.md`](docs/workflows/promote-local-skills.md)

Run structural checks before sharing changes:

```bash
scripts/validate-skills.sh
scripts/validate-plugins.sh
```

For `doc-to-md` source or plugin release checks, also run the release gate described in [`docs/validation.md`](docs/validation.md).

## Repository Map

| Path | What it is |
| --- | --- |
| [`.agents/`](.agents/) | Repo-local Codex plugin marketplace metadata. |
| [`claude-code/`](claude-code/) | Source-only Claude Code install profiles. |
| [`docs/`](docs/README.md) | Documentation index: installation, policies, validation, artifact model, ADRs, process models, and workflows. |
| [`governance/`](governance/README.md) | Public three-axis (`X × Y × Z`) governance package: `X2` always-on rule templates and `Y2–Y5` portable deterministic Git hooks + tests. |
| [`plugins/`](plugins/) | Codex plugin packages that bundle public skill source. |
| [`protocols/`](protocols/README.md) | FPF-backed protocol definitions, routing rules, checklists, SOPs, and templates. |
| [`scripts/`](scripts/) | Validation, promotion, drift-check, and release-gate scripts. |
| [`skills/`](skills/) | Public staged skill source. |
| [`CHANGELOG.md`](CHANGELOG.md) | Release and repository change history. |
| [`registry.yaml`](registry.yaml) | Canonical registry and protocol routing anchors. |
| [`skills-index.md`](skills-index.md) | Human-readable inventory of public staged skills. |

## License

This repository is licensed under the [MIT License](LICENSE), unless otherwise noted.

Third-party tools and dependencies keep their own licenses. Review skill-specific third-party notices before redistributing optional runtimes or dependency bundles.
