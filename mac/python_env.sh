#!/bin/bash
# Shared, testable Python compatibility and virtual environment checks.
# Python 3.9 cannot evaluate the application's int | None annotations.
python_supported() {
  command -v "$1" >/dev/null 2>&1 &&
    "$1" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)' >/dev/null 2>&1
}

find_python() {
  local candidate
  for candidate in "$@"; do
    if python_supported "$candidate"; then
      printf '%s\n' "$candidate"
      return 0
    fi
  done
  return 1
}

prepare_venv() {
  local interpreter="$1" venv="$2" backup
  if python_supported "$venv/bin/python"; then
    return 0
  fi
  if [ -e "$venv" ] || [ -L "$venv" ]; then
    backup="$(mktemp -d "$venv-backup.XXXXXX")" || return 1
    mv "$venv" "$backup/venv" || return 1
    printf '   Saved old Python environment in %s\n' "$backup"
  fi
  # Create at its final path: Python venv scripts use absolute paths.
  "$interpreter" -m venv "$venv" || return 1
  python_supported "$venv/bin/python"
}
