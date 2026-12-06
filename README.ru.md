# Agent Skills and Protocols

English version: [`README.md`](README.md)

Этот репозиторий публикует reusable skills для Codex, plugin packages для Codex, install profiles для Claude Code и документацию по FPF-backed protocols.

Используйте его, если хотите:

- установить публичный skill для Codex;
- установить Codex plugin, который включает публичный skill;
- установить Claude Code profile для поддерживаемого публичного skill;
- понять, чем отличаются skill source, plugin package, runtime и локальное состояние;
- предложить правку без публикации приватных локальных настроек.

## Что установить

Выберите навык под свою задачу (все четыре доступны и как staged skills в `skills/`, и как Codex-плагины в `plugins/`):

| Задача | Skill / Plugin | С чего начать |
| --- | --- | --- |
| Проверять актуальный FPF-контекст и применять FPF-протоколы перед содержательной работой | [`fpf-work-guide`](skills/fpf-work-guide/) | [`skills/fpf-work-guide/README.md`](skills/fpf-work-guide/README.md) |
| Конвертировать локальные документы (PDF, DOCX, XLSX, EPUB и др.) в Markdown | [`doc-to-md`](skills/doc-to-md/) | [`skills/doc-to-md/README.md`](skills/doc-to-md/README.md) |
| Транскрибировать локальные аудиозаписи речи или упаковывать транскрипты в Markdown-бандлы | [`speech-to-md`](skills/speech-to-md/) | [`skills/speech-to-md/README.md`](skills/speech-to-md/README.md) |
| Контролировать чистый вход в Git-репозиторий, инспектировать слитые ветки/worktree и безопасно закрывать ветки `codex/*` | [`clean-worktree-guard`](skills/clean-worktree-guard/) | [`skills/clean-worktree-guard/README.md`](skills/clean-worktree-guard/README.md) |

Полный список: [`skills-index.md`](skills-index.md).

**Как установить:**
- **Через Codex plugin marketplace (рекомендуется):** [`plugins/`](plugins/) и `.agents/plugins/marketplace.json`, либо готовый промпт для нетехнических пользователей — [`docs/install-plugins-for-nontechnical-users.md`](docs/install-plugins-for-nontechnical-users.md).
- **Вручную из исходников:** скопировать нужный каталог из [`skills/`](skills/) (см. ниже и [`docs/install.md`](docs/install.md)).
- **В Claude Code:** использовать source-only профили из [`claude-code/`](claude-code/).

## Политики и архитектура управления агентами

Сквозные нормы и **публичный пакет трёхосевой архитектуры управления (`X × Y × Z`)** ([`governance/`](governance/README.md)) для работы нескольких агентских сред (Codex, Antigravity, Claude Code):

- **`X1` (Канонические политики):** [Политика управления Git-ветками и worktree (v2.3)](docs/policies/git-branch-and-worktree-policy.md) и [Трёхосевая информационная архитектура управления агентами v2.0 (`X × Y × Z`)](docs/agent-governance-information-architecture.md).
- **`X2` (Шаблоны всегда включённых правил):** переносимые шаблоны в [`governance/layer-2-rules/`](governance/layer-2-rules/) (`AGENTS.git.md` для Codex, `antigravity-rules-git.md` для Antigravity).
- **`X4` / `Y4` (Исполняемые навыки и CLI):** [`skills/clean-worktree-guard/`](skills/clean-worktree-guard/) и [`plugins/clean-worktree-guard/`](plugins/clean-worktree-guard/) (включая `agent-git`).
- **`Y2–Y3` / `Y5` (Детерминированные хуки):** переносимое ядро парсеров, `PreToolUse`-хук и fail-closed шаблоны Git-хуков в [`governance/layer-4-hooks/`](governance/layer-4-hooks/) (`portable_guard_common.py`, `git_worktree_guard.py`, `test_git_worktree_guard.py`, `pre-commit.sample`, `pre-push.sample`).
- [FPF-протоколы ответа](protocols/README.md) — определения, классификация, маршрутизация, чек-листы и SOP.
- [Модель слоёв артефактов навыков](docs/skill-artifact-model.md) — разделение исходников, плагинов, рантаймов, кешей и приватных настроек.

## Самый простой путь

Большинству пользователей Codex стоит начать с `fpf-work-guide` (и добавить `clean-worktree-guard`, если агенты работают с Git-ветками и `worktree`).

Если ваш Codex поддерживает repo-local plugin marketplace discovery, используйте plugin package:

```text
.agents/plugins/marketplace.json
```

Доступные plugin packages:

- [`plugins/fpf-work-guide`](plugins/fpf-work-guide/)
- [`plugins/doc-to-md`](plugins/doc-to-md/)
- [`plugins/speech-to-md`](plugins/speech-to-md/)
- [`plugins/clean-worktree-guard`](plugins/clean-worktree-guard/)

Если plugin marketplace discovery недоступен, установите skill вручную.

Для нетехнической установки через готовый prompt используйте:

[`docs/install-plugins-for-nontechnical-users.md`](docs/install-plugins-for-nontechnical-users.md)

## Ручная установка для Codex

Ручная установка копирует public skill source в директорию, из которой ваш local agent runtime читает skills.

Рекомендуемая user-scoped директория:

```bash
export CODEX_SKILLS_TARGET="${CODEX_SKILLS_TARGET:-$HOME/.agents/skills}"
mkdir -p "$CODEX_SKILLS_TARGET"
```

Установить `fpf-work-guide`:

```bash
cp -R skills/fpf-work-guide "$CODEX_SKILLS_TARGET/"
bash "$CODEX_SKILLS_TARGET/fpf-work-guide/scripts/fpf-work-guide-doctor" --write-state
```

Установить `doc-to-md` и собрать core runtime:

```bash
cp -R skills/doc-to-md "$CODEX_SKILLS_TARGET/"
bash "$CODEX_SKILLS_TARGET/doc-to-md/scripts/install.sh"
```

Установить `speech-to-md` и command shim:

```bash
cp -R skills/speech-to-md "$CODEX_SKILLS_TARGET/"
bash "$CODEX_SKILLS_TARGET/speech-to-md/scripts/install.sh"
speech-to-md --doctor
```

Для локального ASR нужны установленные пользователем `whisper-cli` и model.
Для MP3/M4A и нормализации audio containers также нужен локальный `ffmpeg`;
public skill не включает эти runtime binaries и модели.

Установить `clean-worktree-guard` (требует только POSIX `sh`, `git` и стандартную библиотеку Python 3):

```bash
cp -R skills/clean-worktree-guard "$CODEX_SKILLS_TARGET/"
python3 -B "$CODEX_SKILLS_TARGET/clean-worktree-guard/tests/test_finish_branch.py"
```

Для legacy Codex setups, которые всё ещё читают skills из `${CODEX_HOME:-$HOME/.codex}/skills`, а также для WSL и нестандартных путей используйте [`docs/install.md`](docs/install.md).

## Установка в Claude Code

Claude Code не использует Codex plugins. Для Claude Code используйте source-only install profiles из [`claude-code/`](claude-code/).

Текущий профиль:

- [`claude-code/fpf-work-guide`](claude-code/fpf-work-guide/) устанавливает Claude Code slash commands и subagent, которые вызывают публичный `fpf-work-guide` skill.

## Что устанавливается локально

В этом репозитории разделены source, packaging, runtime dependencies и generated files.

| Слой | Примеры | Публикуется здесь? |
| --- | --- | --- |
| Public skill source | `skills/fpf-work-guide`, `skills/doc-to-md`, `skills/speech-to-md`, `skills/clean-worktree-guard` | Да |
| Codex plugin package | `plugins/fpf-work-guide`, `plugins/doc-to-md`, `plugins/speech-to-md`, `plugins/clean-worktree-guard` | Да |
| Claude Code profile | `claude-code/fpf-work-guide` | Да |
| Runtime dependencies | Python virtual environments, installed command shims, OCR tools, ASR models, external ASR binaries | Нет |
| Local state and cache | `.fpf-update`, FPF caches, logs | Нет |
| Generated outputs | Markdown files, OCR PDFs, audit bundles | Нет |
| Private local policy | Personal defaults, private overlays, local launchers | Нет |

Подробная модель: [`docs/skill-artifact-model.md`](docs/skill-artifact-model.md).

## Если что-то не работает

Откройте issue или PR, если столкнулись с:

- ошибкой установки;
- непонятной диагностикой;
- portability-проблемой на другой ОС, shell или agent runtime;
- ошибкой в документации;
- необходимой адаптацией под реальный workflow без публикации private local state.

Укажите:

- имя skill или plugin;
- ОС и runtime;
- путь установки;
- команду, которую запускали;
- diagnostic output или warning.

Для `fpf-work-guide` также укажите, использовались fresh data или current cached copy, если это было показано в диагностике.

## Документация для maintainers

Перед публикацией или review изменений используйте:

- [`docs/install.md`](docs/install.md)
- [`docs/validation.md`](docs/validation.md)
- [`docs/skill-artifact-model.md`](docs/skill-artifact-model.md)
- [`docs/workflows/promote-local-skills.md`](docs/workflows/promote-local-skills.md)

Перед передачей изменений запустите structural checks:

```bash
scripts/validate-skills.sh
scripts/validate-plugins.sh
```

Для source/plugin release `doc-to-md` также используйте release gate, описанный в [`docs/validation.md`](docs/validation.md).

## Карта репозитория

| Path | Что это |
| --- | --- |
| [`.agents/`](.agents/) | Repo-local metadata для Codex plugin marketplace. |
| [`claude-code/`](claude-code/) | Source-only install profiles для Claude Code. |
| [`docs/`](docs/README.md) | Индекс документации: установка, политики, валидация, artifact model, ADR, process models и workflows. |
| [`governance/`](governance/README.md) | Публичный пакет трёхосевой архитектуры (`X × Y × Z`): шаблоны правил `X2` и переносимые детерминированные Git-хуки `Y2–Y5` с тестами. |
| [`plugins/`](plugins/) | Codex plugin packages, которые включают public skill source. |
| [`protocols/`](protocols/README.md) | FPF-backed protocol definitions, routing rules, checklists, SOPs и templates. |
| [`scripts/`](scripts/) | Validation, promotion, drift-check и release-gate scripts. |
| [`skills/`](skills/) | Public staged skill source. |
| [`CHANGELOG.md`](CHANGELOG.md) | История изменений репозитория. |
| [`registry.yaml`](registry.yaml) | Canonical registry и protocol routing anchors. |
| [`skills-index.md`](skills-index.md) | Human-readable inventory публичных staged skills. |

## License

Репозиторий распространяется под [MIT License](LICENSE), если явно не указано другое.

Third-party tools и dependencies сохраняют свои собственные licenses. Перед redistribution optional runtimes или dependency bundles проверяйте skill-specific third-party notices.
