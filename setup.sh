#!/usr/bin/env bash
# SceneScope setup for Linux and macOS (Windows: setup.bat).
set -euo pipefail
cd "$(dirname "$0")"
PY=""
for c in python3.12 python3.11 python3.13 python3.10 python3; do
  if command -v "$c" >/dev/null 2>&1 && "$c" -c 'import sys; raise SystemExit(0 if (3,10) <= sys.version_info[:2] <= (3,13) else 1)'; then PY="$c"; break; fi
done
if [ -z "$PY" ]; then echo "PROBLEM: Python 3.10-3.13 is needed."; exit 1; fi
echo "Using $($PY --version)"
command -v ffmpeg >/dev/null 2>&1 || echo "PROBLEM: ffmpeg is missing: macOS 'brew install ffmpeg', Ubuntu 'sudo apt install ffmpeg'"
[ -x .venv/bin/python ] || "$PY" -m venv .venv
V=.venv/bin/python
"$V" -m pip install -q -U pip wheel setuptools
if [ "$(uname)" = "Darwin" ]; then
  "$V" -m pip install torch torchvision
  ORT="onnxruntime"
else
  DRV=$( (nvidia-smi --query-gpu=driver_version --format=csv,noheader 2>/dev/null || echo 0) | head -1 | cut -d. -f1)
  DRV=${DRV:-0}
  if [ "$DRV" -ge 580 ]; then TAG=cu130; ORT="onnxruntime-gpu>=1.27"
  elif [ "$DRV" -ge 525 ]; then TAG=cu126; ORT="onnxruntime-gpu==1.20.2"
  else TAG=cpu; ORT="onnxruntime"; fi
  echo "NVIDIA driver: $DRV -> PyTorch $TAG"
  "$V" -c "import sys, torch; sys.exit(0 if torch.__version__.endswith('+$TAG') else 1)" 2>/dev/null || {
    "$V" -m pip uninstall -y torch torchvision >/dev/null 2>&1 || true
    "$V" -m pip install torch torchvision --index-url "https://download.pytorch.org/whl/$TAG"
  }
fi
case "$ORT" in onnxruntime-gpu*) OTHER=onnxruntime ;; *) OTHER=onnxruntime-gpu ;; esac
if "$V" -m pip show "$OTHER" >/dev/null 2>&1; then "$V" -m pip uninstall -y onnxruntime onnxruntime-gpu >/dev/null 2>&1 || true; fi
"$V" -m pip install "$ORT"
"$V" -m pip install -r requirements.txt
PYTHONPATH="$PWD" "$V" -m scenescope prefetch || echo "PROBLEM: Model download did not finish; it will be retried on first use."
chmod +x start.sh scenescope.sh 2>/dev/null || true
PYTHONPATH="$PWD" "$V" -m scenescope doctor
echo
echo "Done. Start the app with ./start.sh   Agents run: $PWD/scenescope.sh"
echo "Tip: add  export SCENESCOPE_HOME=\"$PWD\"  to your shell profile so agents can find it."
