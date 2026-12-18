#!/usr/bin/env bash
# Opens SceneScope in its own browser window (keep this terminal open; Ctrl+C quits).
DIR="$(cd "$(dirname "$0")" && pwd)"
[ -x "$DIR/.venv/bin/python" ] || "$DIR/setup.sh"
PYTHONPATH="$DIR" exec "$DIR/.venv/bin/python" -m scenescope serve "$@"
