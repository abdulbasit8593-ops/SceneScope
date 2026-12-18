"""SceneScope: turn a video into an AI-ready package (scenes, frames, word-timed captions, audio, Resolve timeline)."""
import sys as _sys
from pathlib import Path as _Path

__version__ = "1.0.0"

# Bundled third-party code (vendor/omnishotcut, MIT) comes first, so the tested version is always the one used.
_VENDOR = _Path(__file__).resolve().parent.parent / "vendor"
if _VENDOR.is_dir() and str(_VENDOR) not in _sys.path:
    _sys.path.insert(0, str(_VENDOR))
