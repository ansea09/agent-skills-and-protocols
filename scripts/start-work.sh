#!/usr/bin/env sh
set -eu
repo_root=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
exec "$repo_root/skills/clean-worktree-guard/scripts/start-work.sh" "$@"
