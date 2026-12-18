#!/usr/bin/env bash
# SceneScope command line - what AI agents run (see README "For AI agents").
DIR="$(cd "$(dirname "$0")" && pwd)"
PYTHONPATH="$DIR" exec "$DIR/.venv/bin/python" -X utf8 -m scenescope "$@"
