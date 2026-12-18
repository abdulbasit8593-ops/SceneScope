"""Environment check shown in the app's System panel and by `scenescope doctor`."""
from __future__ import annotations

import os
import platform
import shutil
import sys
from pathlib import Path

from .config import MODELS_DIR, APP_ROOT
from .util import run, tool


def _ver(cmd: str) -> str | None:
    try:
        path = tool(cmd)
    except Exception:                                   # noqa: BLE001
        return None
    try:
        return run([path, "-version"], check=False).decode("utf-8", "replace").splitlines()[0]
    except Exception:                                   # noqa: BLE001
        return path


def report(full: bool = False) -> dict:
    r: dict = {"python": sys.version.split()[0], "platform": f"{platform.system()} {platform.release()}",
               "app_folder": str(APP_ROOT), "ffmpeg": _ver("ffmpeg"), "ffprobe": bool(_ver("ffprobe"))}
    try:
        r["disk_free_gb"] = round(shutil.disk_usage(APP_ROOT).free / 1e9, 1)
    except OSError:
        pass
    if not full:
        return r
    try:
        import torch
        r["torch"] = torch.__version__
        r["cuda"] = torch.cuda.is_available()
        if r["cuda"]:
            p = torch.cuda.get_device_properties(0)
            r["gpu"] = p.name
            r["vram_gb"] = round(p.total_memory / 1e9, 1)
    except Exception as e:                              # noqa: BLE001
        r["torch_error"] = str(e)
    try:
        import onnxruntime as ort
        r["onnxruntime"] = ort.__version__
        r["onnx_providers"] = ort.get_available_providers()
    except Exception as e:                              # noqa: BLE001
        r["onnxruntime_error"] = str(e)
    try:
        from .clips import pick_encoder
        r["video_encoder"] = pick_encoder()
    except Exception:                                   # noqa: BLE001
        pass
    hub = Path(os.environ.get("HF_HOME", MODELS_DIR / "huggingface")) / "hub"
    r["models_downloaded"] = sorted(p.name.replace("models--", "").replace("--", "/") for p in hub.glob("models--*")) if hub.exists() else []
    return r
