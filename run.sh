#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")" && pwd)"
cd "$ROOT"

export MINDSPORTS_ROOT="$ROOT"
export PYTHONPATH="$ROOT/firmware/code${PYTHONPATH:+:$PYTHONPATH}"
export PYTHONDONTWRITEBYTECODE=1
PYTHON_BIN="${MINDSPORTS_PYTHON:-python3}"

# Packaged daemon executable (entry binary in bin/).
if [ -x "$ROOT/bin/MindSportsStudioDaemon" ]; then
  exec "$ROOT/bin/MindSportsStudioDaemon" "$@"
fi
if [ -x "$ROOT/bin/MindSportsStudioDaemon.exe" ]; then
  exec "$ROOT/bin/MindSportsStudioDaemon.exe" "$@"
fi

if [ ! -f firmware/resources/renderer/index.html ]; then
  if command -v npm >/dev/null 2>&1; then
    echo "Building renderer..."
    ./scripts/build_renderer.sh
  else
    echo "[ERROR] firmware/resources/renderer/index.html not found and npm is unavailable." >&2
    echo "Install Node.js/npm, then run: ./scripts/build_renderer.sh" >&2
    exit 1
  fi
fi

exec "$PYTHON_BIN" -m mindsports "$@"
