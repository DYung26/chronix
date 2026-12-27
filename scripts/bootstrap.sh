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
if [[ -d "$REPO_ROOT/systemd/user" ]]; then
  run mkdir -p "$HOME/.config/systemd/user"
  for f in "$REPO_ROOT/systemd/user/"*.service "$REPO_ROOT/systemd/user/"*.timer; do
    [[ -f "$f" ]] || continue
    dest="$HOME/.config/systemd/user/$(basename "$f")"
    if [[ -L "$dest" && "$(readlink -f "$dest")" == "$(readlink -f "$f")" ]]; then
      continue
    elif [[ -e "$dest" || -L "$dest" ]]; then
      run mv "$dest" "${dest}.bak.$(date -u +%Y%m%dT%H%M%SZ)"
    fi
    run ln -s "$f" "$dest"
  done
fi
if command -v systemctl >/dev/null 2>&1; then
  run systemctl --user daemon-reload || true
fi
echo "chronix bootstrap complete."
