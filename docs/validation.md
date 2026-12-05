# Validation

Run this before installing or sharing staged skills or plugins from this repository.

## Protocol Revision 2.0

DPF discovery and optional Suite acquisition have separate acceptance checks;
see the [0.2.1 evidence and replay procedure](release-evidence/fpf-dpf-discovery-0.2.1.md).
A passing format check does not prove implicit selection, and selection does
not prove that the host authorized or completed a download.

For an FPF protocol/skill batch, also run:

```bash
python3 scripts/validate-protocols.py --self-test
FPF_VALIDATE_FORMAT=required FPF_VALIDATION_PYTHON="$VALIDATION_PYTHON" \
  SKILLS_VALIDATE_ONLY=fpf-work-guide scripts/validate-skills.sh
PLUGINS_VALIDATE_ONLY=fpf-work-guide scripts/validate-plugins.sh
```

Prepare `VALIDATION_PYTHON` first in an isolated development environment:

```bash
python3.11 -m venv /absolute/path/to/validation-venv
VALIDATION_PYTHON=/absolute/path/to/validation-venv/bin/python
"$VALIDATION_PYTHON" -m pip install -r scripts/requirements-skill-validation.txt
"$VALIDATION_PYTHON" scripts/validate-fpf-skill-format.py --self-test
```

Python 3.11 or newer is required only for this format-validation lane. The
skill does not install or invoke it during normal use. The helper verifies
the installed reference-validator commit and pinned dependency versions,
then checks canonical, plugin and Claude-template frontmatter. Missing tooling
fails explicitly; it is not silently installed or skipped in required mode.
Ordinary `validate-skills.sh` without `FPF_VALIDATE_FORMAT=required` is the
lighter structural check, not evidence that this release lane passed.

The [Agent Skills specification](https://agentskills.io/specification) defines
`compatibility` as an optional string, not an object. Keep detailed platform
requirements in the skill README. A bundled `quick_validate.py` that rejects
this optional field is not the authority for this repository's release format.
Do not patch bundled system tooling to accommodate our package.

The pinned [skills-ref reference library](https://github.com/agentskills/agentskills/tree/69ef37e9424c0a7ea9dd2293b559e43ec8176379/skills-ref)
describes itself as a demonstration library, not production tooling. Here it
is one bounded development check alongside repository-specific checks, not a
runtime dependency, exhaustive specification conformance proof, security audit
or semantic answer grader. Source and runtime dependencies are pinned; build
backend dependencies and platform artifacts are not fully locked, so this is
not a byte-reproducible build claim. Installation needs Git/network; validation
after installation is local.

### Validate one selected skill

Use an explicit profile when checking a single installed or staged skill.
`fpf` checks Agent Skills frontmatter with the pinned reference library and
retains the bundled validator's unfinished-authoring checks: a description
starting with `[TODO:` or a standalone TODO indented by up to three spaces
outside a fenced example fails. An absent `compatibility`
field is allowed; when present, it must be a string of 1–500 characters. The
adapter checks YAML scalar types because the reference parser alone treats
plain numbers as strings. `codex-quick` runs the unchanged bundled validator,
whose accepted fields remain narrower.

After the local command and its runtime have been installed separately:

```bash
codex-validate-skill --profile fpf --skill-dir "$HOME/.codex/skills/fpf-work-guide"
codex-validate-skill --profile codex-quick --skill-dir /absolute/path/to/ordinary-skill
```

Both arguments are required, and the skill directory must be absolute. The
command prints the selected profile and validator and reads the requested skill
without changing it. The FPF backend returns `0` for success, `1` for invalid
content, or `2` for an invocation or tooling error. The dispatcher also uses
`2` for its own argument and missing-tool checks; `codex-quick` otherwise
preserves the bundled validator's exit status. It never installs dependencies or
falls back to another profile. A valid format does not establish that the
host selects the skill or that its runtime behavior is correct.

The source entrypoint is `scripts/codex-validate-skill`. Its default FPF
interpreter is `$HOME/.local/share/codex-skill-validation/venv/bin/python`;
the backend `validate-fpf-skill-format.py` and
`requirements-skill-validation.txt` must be installed together in
`$HOME/.local/libexec/codex-skill-validation/scripts/`. This layout does not
depend on a development worktree. The quick profile uses
`/opt/anaconda3/bin/python` and
`$HOME/.codex/skills/.system/skill-creator/scripts/quick_validate.py`.
Deliberate test or deployment overrides are `CODEX_SKILL_VALIDATION_PYTHON`,
`CODEX_SKILL_VALIDATION_BACKEND_DIR`, `CODEX_QUICK_VALIDATION_PYTHON`, and
`CODEX_QUICK_VALIDATOR`; each supplied value must be absolute.

For a direct source check, pass the same exact directory to the backend:

```bash
"$VALIDATION_PYTHON" -B scripts/validate-fpf-skill-format.py --skill-dir /absolute/path/to/skill
"$VALIDATION_PYTHON" -B scripts/test-skill-validation.py --results /absolute/path/to/validation-results.json
```

Omitting `--skill-dir` from the backend preserves the three-copy release
check above. The regression runner uses temporary fixtures and the existing
interpreters; it checks format boundaries, TODO fence behavior, explicit
dispatch, missing or mismatched tooling, and unchanged inputs/system tooling.

The protocol artifact check uses Python 3.9+ standard library, already used by
repository validation, not a new skill runtime dependency. It checks required
files, the declared protocol revision, plain protocol path scalars in this
registry format and relative Markdown link targets. It is not a general YAML
validator, local-settings resolver, security proof or semantic answer grader.
Its self-test exercises valid content, missing entrypoint, broken link and
symlink escape. Existing refresh fixtures validate cache mechanics, not whether
the agent follows protocol revision 2.0.

Behavioral checks are separate: run the inputs in
[SC-01 regressions](../protocols/regressions/source-condition-attribution.md),
preserve raw answers/versions, and review each material condition against its
source, including reverse implication and positive entailment controls. An
instruction, checklist tick or passing structural check is not an observed
answer. Keep SC-01 open-monitoring after local passes unless the user accepts
a bounded closure rationale. Do not commit real conversation observations.

Before activating an updated installed skill, verify the selected protocol
source is revision 2.0. For pre-publication testing, use the authorized
[local settings](../skills/fpf-work-guide/references/local-settings.md), not a
development repository configured as a Git resettable cache. Validate the
installed copy against this task's staged source, not an unrelated worktree.

## Repository Lanes

```bash
scripts/validate-skills.sh
scripts/validate-plugins.sh
```

`scripts/validate-skills.sh` also validates the source-only Claude Code install
profiles under `claude-code/`. To run that lane directly:

```bash
scripts/validate-claude-code-profiles.sh
```

For a `doc-to-md` public source/plugin release, run the stricter source gate:

```bash
scripts/validate-doc-to-md-release.sh
```

The source gate uses staged requirements, staged wrappers, and either a
temporary runtime or a reusable `DOC_TO_MD_CI_RUNTIME` cache root. It does not
require the public skill to be installed under `${CODEX_HOME:-$HOME/.codex}`.
Before comparing staged/plugin copies, it removes generated Python cache files
such as `__pycache__` and `.pyc` so local test imports do not create false
source drift.
For public publication evidence, require online dependency SCA:

```bash
DOC_TO_MD_SCA_MODE=required scripts/validate-doc-to-md-release.sh
```

For a local promotion from an installed operational copy, run:

```bash
scripts/validate-doc-to-md-release.sh --promotion
```

The validation checks:

- every directory under `skills/` contains `SKILL.md`;
- each `SKILL.md` starts with YAML frontmatter;
- frontmatter contains `name` and `description`;
- the frontmatter `name` matches the skill directory name;
- no `.DS_Store`, `__pycache__`, or `.pyc` files are present;
- every staged skill is listed in `skills-index.md`;
- every skill listed in `skills/promote-manifest.yaml` exists under `skills/`;
- no high-risk private markers are present under `skills/`;
- no high-risk private markers are present under public documentation and
  metadata entrypoints: `docs/`, `claude-code/`, `protocols/`, `README.md`,
  `README.ru.md`, `skills-index.md`, `registry.yaml`, and
  `.agents/plugins/marketplace.json`;
- `doc-to-md` links its machine-readable summary through `metadata.compatibility`.
  The summary matches `skills/doc-to-md/references/support-matrix.md`.
- Hash profiles from the summary are documented in
  `skills/doc-to-md/references/python-profiles.md` and have matching
  `requirements-*.hashes.txt` files.

For `fpf-work-guide`, `scripts/validate-skills.sh` runs
`scripts/validate-fpf-work-guide-cross-platform.sh`. That gate always runs Bash
golden-output fixtures for chunk source commit behavior, protocol cache output,
context-gate lifecycle, doctor output, lock handling, unavailable state
directories, sandbox-network-disabled fallback, cache reset guards, cache marker
content validation, protocol provenance fields, and CMD wrapper delegation. If
`pwsh` is available, it also
runs the PowerShell spec updater, protocol updater, context gate, doctor, lock
behavior, state-dir-unavailable behavior, sandbox-network-disabled fallback, and
cache reset guard through
`pwsh -NoProfile -File ...` on the same fixture shape. These local tests prove
implementation parity for the exercised fixtures; native Windows release claims
still require a Windows or `pwsh` validation lane, and CMD release claims require
CMD smoke validation on a Windows host. Set `FPF_VALIDATE_POWERSHELL=required`
on a CI or maintainer machine where missing `pwsh` should fail validation. Set
`FPF_VALIDATE_CMD=required` on a Windows host where missing `cmd.exe` wrapper
smoke coverage should fail validation.

Plugin validation checks:

- every directory under `plugins/` contains `.codex-plugin/plugin.json`;
- each plugin manifest has `name`, `version`, `description`, `skills`, and `interface`;
- the manifest `name` matches the plugin directory name;
- optional `interface.defaultPrompt` is absent, null, or an array of at most
  three strings of at most 512 Unicode code points each; empty strings remain valid;
- bundled skills under `plugins/<name>/skills/` contain valid `SKILL.md` files;
- the repo-local marketplace `.agents/plugins/marketplace.json` lists the plugin;
- no high-risk private markers are present under `plugins/`;
- bundled plugin skills match their staged `skills/<name>/` source, excluding
  generated `__pycache__` directories and `*.pyc` bytecode from the comparison.

Run `python3 -B scripts/test-plugin-default-prompts.py` for isolated positive
and negative metadata fixtures against the actual validator. Use `--results`
with an explicit path to retain its JSON evidence. This does not exercise the
document converter or prove plugin activation in an existing app process.

### Standalone Tests & Synthetic Path Fixtures

- Run standalone `unittest` files directly with `-B` (`python3 -B path/to/test_*.py`) or via `python3 -B -m unittest discover -s <dir> -p 'test_*.py'`. Passing a path that contains dotted hidden directories (such as `.gemini` or `.codex`) to `python3 -m unittest <path>` fails with `ModuleNotFoundError` because `unittest` treats dots as package separators; running without `-B` also leaves `__pycache__` directories rejected by `scripts/validate-skills.sh`.
- In negative test fixtures that test local-path blocking, build synthetic home-directory paths dynamically (for example `"/" + "Users/" + "alice/..."`) instead of a literal path string so the test source itself does not trigger false positives from `scan_private_markers`.

Claude Code profile validation checks:

- each maintained profile contains its README, installer, slash-command
  templates, and subagent file;
- Bash installers parse and pass `--check` without writing to `~/.claude`;
- PowerShell installers pass `-Check` when `pwsh` is available;
- slash-command templates call the public `fpf-work-guide` refresh gate and
  doctor scripts;
- Claude Code profiles remain source-only adapter artifacts and do not bundle
  cache, state, private overlays, or generated outputs.

`doc-to-md` release validation additionally checks:

- staged `skills/doc-to-md` matches bundled
  `plugins/doc-to-md/skills/doc-to-md`;
- source mode does not require an installed operational copy;
- source mode builds or reuses repo-scoped CI runtimes from staged
  requirements and staged wrappers;
- promotion mode additionally checks that staged `skills/doc-to-md` matches the
  installed operational copy at `${CODEX_HOME:-$HOME/.codex}/skills/doc-to-md`,
  unless `DOC_TO_MD_INSTALLED_SKILL_DIR` points elsewhere;
- `mdown-doctor --json`, `mdown-epub --doctor --json`,
  `mdown-book --doctor --json`, and `mdown-ocrpdf --doctor --json` validate against
  `skills/doc-to-md/schemas/*.schema.json`;
- the dependency license/runtime audit runs for core, book, and OCR profiles;
- `DOC_TO_MD_SCA_MODE=required` additionally fails closed if online package
  vulnerability metadata cannot be checked;
- the dependency maintenance monitor has a fixture-backed smoke check for
  OCR/PDF drift signals;
- the synthetic regression corpus matches expected Markdown snapshots before a
  MarkItDown upgrade is published;
- the generated audit bundle regression verifies PDF page/image/link evidence;
- the release gate checks the compatibility metadata reader with both current and legacy packages;
- the book runtime checks source PDF geometry and image comparisons. When Pandoc is on `PATH`, the gate also checks rendered Markdown and the complete illustrated-book workflow. Without Pandoc it reports which checks were skipped. The [illustrated PDF profile](../skills/doc-to-md/references/illustrated-library-pdf.md) includes the standalone test command.
- the generated EPUB bundle regression verifies LLM entrypoints, chapter split,
  asset routing, links, footnotes, complex table audit, SVG, MathML, and nested
  asset paths;
- promotion mode additionally checks installed `mdown-epub --doctor --json`,
  `mdown-book --doctor --json`, and `mdown-ocrpdf --doctor --json` as
  releasable runtime evidence.

Manual review checklist:

- The staged copy is classified using [skill-artifact-model.md](skill-artifact-model.md) before review.
- The skill does not expose secrets, tokens, local private paths, or private data.
- Skill `README.md` files are optional user/maintainer documentation for published, operationally complex, or plugin-packaged skills; `SKILL.md` remains the executable routing contract.
- Do not require README files for every skill. Do not add one when it only duplicates `SKILL.md` or `references/`.
- Plugin-bundled skill copies include the same skill `README.md` as `skills/<name>/` when the staged skill has one.
- `fpf-work-guide` installation docs include the one-time portable doctor command.
- `fpf-work-guide` has a staged `README.md` covering install targets, portable invocation, Windows entrypoints, diagnostics, release notes, and publication boundaries.
- `fpf-work-guide` behavior docs define `substantive task`, non-substantive interactions, and the agent-side task-admission start event with examples.
- `doc-to-md` has a staged `README.md` covering install targets, workflow profiles, audit/OCR paths, diagnostics, release notes, and publication boundaries.
- `doc-to-md` documentation describes one public skill with reusable workflow profiles, not a required `doc-to-md-private` companion skill.
- `doc-to-md` frontmatter points to `references/compatibility.json` through `metadata.compatibility`. Its contents match `references/support-matrix.md`.
- `doc-to-md` Python minor-version claims are profile-specific and documented in `references/python-profiles.md`; unlisted Python minors stay candidate/unverified.
- `doc-to-md` keeps personal OCR language preferences and local defaults in private local policy files, outside staged skill and plugin artifacts.
- `doc-to-md` plugin copy is synchronized with `skills/doc-to-md/`, including reference files such as `workflow-profiles.md` and `local-policy-migration.md`.
- `doc-to-md` installed, staged, and plugin copies have no release drift.
- `doc-to-md` MarkItDown upgrades run `skills/doc-to-md/scripts/regression_corpus.py` and compare snapshot diffs before publishing.
- `speech-to-md` has a staged `README.md` covering command shim install, transcript import, local ASR boundary, and model/runtime separation.
- `speech-to-md` plugin copy is synchronized with `skills/speech-to-md/`.
- `speech-to-md` public artifacts do not include ASR model files, `whisper.cpp` binaries, cloud credentials, private recordings, generated transcript bundles, or personal defaults.
- `speech-to-md --doctor --json` runs from the staged script and reports missing local ASR dependencies as warnings when transcript import is still available.
- `speech-to-md` validates doctor, manifest, and segments JSON against
  `skills/speech-to-md/schemas/*.schema.json`.
- `speech-to-md` runs `skills/speech-to-md/scripts/regression_corpus.py` for
  transcript import and atomic `--force`; when local `whisper-cli`, model,
  `ffmpeg`, and the sample WAV are available, the same regression also covers
  WAV, MP3 direct input, and M4A normalization.
- `doc-to-md` MarkItDown upgrades follow `skills/doc-to-md/references/markitdown-upgrade.md`; `magika 1.x` is not promoted alone until upstream MarkItDown metadata allows it.
- `doc-to-md` public review includes `skills/doc-to-md/references/threat-model.md`; trusted-local guardrails are not represented as sandboxing.
- `doc-to-md` does not add a high-fidelity textbook parser to core; higher-quality textbook parsing stays in a separate experimental workflow until it has its own runtime, support matrix, and release gate.
- `doc-to-md` user-facing diagnostics are documented in `references/diagnostics.md` and cover runtime, doctor, guardrail, output quality, audit, OCR, write-safety, platform, and publication boundaries.
- `doc-to-md` docs state that `eng+rus` is an English/Russian OCR choice when the language packs are installed, not a universal default.
- Installation docs distinguish modern Codex skill discovery locations such as `.agents/skills` from local legacy/current compatibility paths such as `${CODEX_HOME:-$HOME/.codex}/skills`.
- Installation docs state that plugins are the distribution path for reusable skills shared beyond local authoring or a single repo-scoped workflow.
- `fpf-work-guide` states its compatibility contract: Codex/macOS-first, Git required for fresh refresh, Bash path supported on Unix-like shells, native Windows PowerShell implemented through `.ps1` scripts, CMD implemented through `.cmd` wrappers, cache fallback supported, WSL supported, Git Bash best effort, and Windows/CI claims marked release-verified only when the relevant validation lane has passed.
- `fpf-work-guide` does not require hard-coded `$HOME/.codex`, `$HOME/.agents`, or `$PWD/.fpf-update` invocation when installed for Claude Code or another non-Codex agent; the docs show `FPF_WORK_GUIDE_SKILL_DIR`, `FPF_CACHE_HOME`, and `FPF_UPDATE_STATE_DIR`.
- `fpf-work-guide` doctor output reports path modes for skill, cache, state, and overall path policy.
- `fpf-work-guide` has PowerShell equivalents for the refresh gate, spec updater, protocols updater, environment checker, and doctor.
- `fpf-work-guide` has CMD wrappers for the refresh gate and doctor, and those wrappers delegate to PowerShell rather than reimplementing refresh logic.
- `fpf-work-guide` emits `FPF_CHUNKS_SOURCE_COMMIT`; when it differs from `FPF_SPEC_COMMIT`, chunks are `stale` and full-spec-first behavior is used.
- `fpf-work-guide` documents protocol repository trust policy because the protocol repository is an instruction source, not only reference text.
- `fpf-work-guide` protects `git reset --hard` behind a valid cache marker with matching kind/repository/branch, matching remote verification, or explicit `FPF_ALLOW_NONSTANDARD_CACHE_RESET=1`.
- `fpf-work-guide` emits protocol provenance fields: `FPF_PROTOCOLS_REPO_URL`, `FPF_PROTOCOLS_BRANCH`, `FPF_PROTOCOLS_REMOTE_URL`, and `FPF_PROTOCOLS_CACHE_TRUST_STATUS`.
- `fpf-work-guide` keeps durable gate state (`latest.env`) separate from wrapper-captured gate output (`latest-output.env`).
- `fpf-work-guide` reports `FPF_REFRESH_REASON=sandbox-network-disabled` and uses cache-only validation when Codex disables sandbox networking.
- Repeated in-sandbox cache-only runs preserve `FPF_REFRESH_REASON=sandbox-network-disabled` instead of reporting a generic TTL skip.
- `fpf-work-guide` treats `FPF_REFRESH_AUTO_STATE_FILE` as explicit opt-in and emits `FPF_REFRESH_LAST_ATTEMPT_STATE_PATH`.
- Personal automation around `fpf-work-guide` is documented as local infrastructure, not as a public skill overlay or staged skill dependency.
- Symlinked workspaces use explicit `FPF_UPDATE_STATE_DIR` in launchers/hooks when stable human-facing diagnostics matter.
- `fpf-work-guide` documents that workspace state and launcher/global state can both exist; reviewers inspect `FPF_REFRESH_STATE_PATH` before interpreting refresh decisions.
- `fpf-work-guide` classifies an unavailable or unwritable state directory as `state-dir-unavailable`, not `active-refresh`.
- Public plugin artifacts do not include personal launchers, LaunchAgents, workspace jobs, `.fpf-update/`, cache, logs, or machine-local env files.
- Private overlays, runtime venvs, caches, local state files, logs, generated outputs, and upstream mirrors are not committed as staged skill content unless explicitly reviewed as public fixtures or examples.
- Public examples do not imply capabilities that are not included in the repository.
- Any optional runtime dependency is disclosed in `skills-index.md` and the skill's `SKILL.md`.
- Root README, `skills-index.md`, staged skill READMEs, plugin READMEs, install docs, validation docs, and registry anchors describe the same public skill inventory.
- `fpf-work-guide` and other FPF-backed skills disclose cached/fresh status rather than claiming "latest" when only cache is available.
- `fpf-work-guide` treats `fpf-chunks-layout.env` as a parsed key/value layout contract, never as sourced shell code.
- `fpf-work-guide` has been tested for at least: normal cache-only run, invalid state path fallback, staged/plugin/runtime copy sync, and plugin/skill structural validation.
- Personal runtime sync for `fpf-work-guide` runs `scripts/check-skills-drift.sh --installed-runtime --skill fpf-work-guide` after syncing the installed skill from staged source.
- The repository README, `skills-index.md`, install instructions, and collaboration scenario still describe the same staged scope.
- Auto-promotable skills are safe to regenerate from local copies; curated skills keep their public-safe edits.
