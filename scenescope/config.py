"""Paths and user settings. Everything lives inside the app folder so it can be moved or deleted in one go."""
from __future__ import annotations

import json
import os
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = APP_ROOT / "data"
MODELS_DIR = APP_ROOT / "models"
LIBRARY_FILE = DATA_DIR / "library.json"
SETTINGS_FILE = DATA_DIR / "settings.json"
UPLOADS_DIR = DATA_DIR / "uploads"
LIBRARY_OUT_DIR = DATA_DIR / "projects"
STATIC_DIR = Path(__file__).resolve().parent / "static"

# Model downloads (Hugging Face, torch hub) go into the app folder unless the user already set a cache.
os.environ.setdefault("HF_HOME", str(MODELS_DIR / "huggingface"))
os.environ.setdefault("TORCH_HOME", str(MODELS_DIR / "torch"))
os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")
os.environ.setdefault("HF_HUB_DISABLE_PROGRESS_BARS", "1")
os.environ.setdefault("TRANSFORMERS_VERBOSITY", "error")
os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")

DEFAULT_SETTINGS = {
    "output": "next_to_video",      # "next_to_video" | "library"
    "transcribe": True,
    "language": "en",               # "en" -> Parakeet TDT 0.6B v2, "multi" -> v3 (25 European languages)
    "precise_timing": True,         # forced alignment pass on top of Parakeet
    "aligner": "mms",               # "mms": MMS forced aligner (most accurate, many languages); "w2v": wav2vec2-base-960h (English)
    "audio_formats": ["original", "wav"],
    "frames": True,
    "frame_size": 768,              # long side of AI frames, px
    "max_frames_per_scene": 4,
    "clips": True,
    "timeline": True,
    "jump_cuts": True,
    "hover_preview": True,
}


SETTINGS_VERSION = 2


def load_settings() -> dict:
    s = dict(DEFAULT_SETTINGS)
    try:
        stored = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        stored = {}
    # version 1 saved wav2vec2 as the word timing default only because of its licence; MMS is more accurate
    if stored.get("_v", 1) < 2 and stored.get("aligner") == "w2v":
        stored["aligner"] = "mms"
    s.update(stored)
    s["_v"] = SETTINGS_VERSION
    return s


def save_settings(values: dict) -> dict:
    s = load_settings()
    s.update({k: v for k, v in values.items() if k in DEFAULT_SETTINGS})
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    tmp = SETTINGS_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(s, indent=2), encoding="utf-8")
    os.replace(tmp, SETTINGS_FILE)
    return s
