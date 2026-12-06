---
trigger: always_on
---

# Управление ветками и worktree Git

Каноническая политика (Слой 1): `<PATH_TO_POLICY>` (`docs/policies/git-branch-and-worktree-policy.md`). Читай её полностью при ревизии веток, конфликтах, делегировании суб-агентам/рою и работе с удалёнными ветками.

- **Единый вход (`agent-git`):** в каждом Git-репозитории единственная база (`main`/`master`); в папках библиотек и архивов не выполняй `git init` без поручения. До первой правки запускай `agent-git start --slug <slug>` (`<PATH_TO_CLEAN_WORKTREE_GUARD>`: создаёт фасетную ветку `agent/antigravity/<slug>`, совместимую со старыми `codex/<slug>`, ставит `WorktreeLease` и проверяет `WIP ≤ 3`, возраст `≤ 24 ч` и конфликты с базой). Вне правок основной worktree стоит на `main`/`master` (**запрещён `detached HEAD`**). Запрещено направлять постоянные симлинки во временные linked worktree и устанавливать навыки из грязного дерева до коммита.
- **Коммиты и Слой 4А/4Б:** коммить через `agent-git commit -m "..."` (сам ставит `Co-Authored-By: Antigravity <noreply@google.com>` или `--author-agent` при докоммите чужой работы и прогоняет `check-staged`) либо `git commit --trailer ...`. В `hooks.json` (Слой 4А) действуют блокировки первой правки в грязном дереве / на защищённой или не-задачной ветке (`[allow-main-edit]` / `[allow-dirty]`), коммита без трейлера (`[no-trailer]`), прямого `git branch -d/-D` для задачных веток (`[allow-branch-delete]`) и `git worktree prune` в песочнице (`[allow-prune]` / `--dry-run`).
- **Штатное закрытие и делегирование:** после слияния своей задачи закрывай её командой `agent-git close` (проверяет входящие симлинки, удаляет чистый linked worktree без `--force`, удаляет локальную ветку под `reference-transaction` для репо с `remote` и локальных без `remote`, и при `--delete-remote` удаляет `origin/*` по SHA). Перед `kill` дочернего суб-агента/воркера в `share`/`branch` интегрируй его коммиты. Чужие активные worktree неприкосновенны; ревизию остальных веток проводи по 6 шагам Политики и удаляй только по подтверждённому списку.
- **Выходная Git-сводка:** после любой задачи с ветками, коммитами, слияниями, `push` или PR выведи итог `agent-git summary` (`ветка (чисто/грязь) / влито ли в main / remote / открытые PR`). Локальный коммит не является публикацией (`Generated ≠ Verified ≠ Merged ≠ Pushed ≠ Released`).
