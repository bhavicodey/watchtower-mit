#!/usr/bin/env sh
# Start Watchtower on macOS / Linux.  Usage: ./start.sh
cd "$(dirname "$0")" || exit 1
PY=python3
command -v $PY >/dev/null 2>&1 || PY=python
if ! command -v $PY >/dev/null 2>&1; then
  echo "Python 3.9+ is required. Install it from https://www.python.org/downloads/"
  exit 1
fi
if [ ! -f .env ]; then
  cp .env.example .env
  echo "Created .env from .env.example. Add your keys there (Demo mode works without them)."
fi
# Optional: install the Claude SDK. Watchtower still runs if this fails.
$PY -c "import anthropic" 2>/dev/null || $PY -m pip install --quiet -r requirements.txt 2>/dev/null || \
  echo "(Could not install the anthropic SDK; using the built-in HTTPS fallback.)"
exec $PY server.py "$@"
