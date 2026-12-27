#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")" && pwd)"
cd "$ROOT"

export MINDSPORTS_ROOT="$ROOT"
export PYTHONPATH="$ROOT/program${PYTHONPATH:+:$PYTHONPATH}"
PYTHON_BIN="${MINDSPORTS_PYTHON:-python3}"

# Packaged daemon executable (source distribution + binary daemon exception).
if [ -x "$ROOT/bin/MindSportsStudioDaemon" ]; then
  exec "$ROOT/bin/MindSportsStudioDaemon" "$@"
fi
if [ -x "$ROOT/bin/MindSportsStudioDaemon.exe" ]; then
  exec "$ROOT/bin/MindSportsStudioDaemon.exe" "$@"
fi

if [ ! -f resources/renderer/index.html ]; then
  if command -v npm >/dev/null 2>&1; then
    echo "Building renderer..."
    ./scripts/build_renderer.sh
  else
    echo "[ERROR] resources/renderer/index.html not found and npm is unavailable." >&2
    echo "Install Node.js/npm, then run: ./scripts/build_renderer.sh" >&2
    exit 1
  fi
fi

if [ -z "${MINDSPORTS_CHROMIUM:-}" ] && ! "$PYTHON_BIN" scripts/install_browser.py --check >/dev/null 2>&1; then
  echo "Installing bundled headless Chromium..."
  "$PYTHON_BIN" scripts/install_browser.py
fi

exec "$PYTHON_BIN" -m mindsports "$@"
