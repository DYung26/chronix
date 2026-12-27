#!/usr/bin/env bash
set -euo pipefail
DRY_RUN=0
[[ "${1:-}" == "--dry-run" ]] && DRY_RUN=1
REPO_ROOT="$(cd -- "$(dirname -- "$0")/.." && pwd -P)"
run() { if [[ "$DRY_RUN" -eq 1 ]]; then printf "[dry-run] %s\n" "$*"; else "$@"; fi; }
run_in_dir() { local d="$1"; shift; if [[ "$DRY_RUN" -eq 1 ]]; then printf "[dry-run] (cd %q && %s)\n" "$d" "$*"; else (cd "$d" && "$@"); fi; }
run uv tool install --force -e "$REPO_ROOT"
if [[ -d "$REPO_ROOT/dotfiles" ]]; then
  command -v stow >/dev/null 2>&1 || { echo "Error: GNU Stow is required to deploy chronix dotfiles" >&2; exit 1; }
  run_in_dir "$REPO_ROOT" stow --restow --no-folding --target="$HOME" dotfiles
fi
if command -v systemctl >/dev/null 2>&1; then
  run systemctl --user daemon-reload || true
fi
echo "chronix bootstrap complete."
