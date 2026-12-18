"""Word timings for many short clips in one go: what FlowPilot uses to check every generated take.

The speech models load once for the whole batch. Parakeet transcribes every clip, then the forced aligner
tightens every clip's word times. These are the same two steps and the same models as a full analysis, without
cuts, frames or sheets, and nothing is written next to the clips.

    scenescope words take1.mp4 take2.mp4 ... --json words.json

-> {"model", "device", "aligner", "language", "notes", "seconds",
    "files": [{"video", "duration", "words": [{"w", "start", "end", "src"}], "error"}]}   (in the order given)
"""
from __future__ import annotations

import gc
import time
from pathlib import Path
from typing import Callable

from . import config
from .util import Progress, probe


def _free_gpu() -> None:
    gc.collect()
    try:
        import torch
        if torch.cuda.is_available():
            torch.cuda.empty_cache()
    except Exception:                                    # noqa: BLE001
        pass


def time_words(videos: list[str], language: str | None = None, device: str | None = None, precise: bool | None = None,
               log: Callable[[str], None] = lambda m: None) -> dict:
    from .audio import speech_audio
    s = config.load_settings()
    language = language or s.get("language", "en")
    device = device or s.get("device", "auto")
    precise = bool(s.get("precise_timing", True)) if precise is None else precise
    t0 = time.time()
    quiet = Progress(lambda ev: None)
    items: list[dict] = []
    for v in videos:
        rec: dict = {"video": str(v), "duration": None, "words": [], "error": None}
        try:
            info = probe(Path(str(v).strip().strip('"')).expanduser())
            rec["duration"] = round(info.seconds, 3)
            if info.has_audio:
                rec["_samples"] = speech_audio(info)
            else:
                rec["error"] = "no audio track"
        except Exception as e:                           # noqa: BLE001 - one unreadable file never stops the batch
            rec["error"] = f"cannot read the video: {e}"[:300]
        items.append(rec)

    from .transcribe import load_asr, transcribe
    engine = load_asr(language, device)
    out: dict = {"model": engine.label, "device": engine.device, "aligner": None, "language": language,
                 "notes": list(engine.notes)}
    todo = [r for r in items if r.get("_samples") is not None]
    for i, rec in enumerate(todo, 1):
        try:
            rec["_words"] = transcribe(rec["_samples"], engine, quiet)
        except Exception as e:                           # noqa: BLE001
            rec["error"] = f"transcription failed: {e}"[:300]
            rec["_words"] = []
        log(f"transcribed {i}/{len(todo)}")
    del engine
    _free_gpu()

    if precise and any(r.get("_words") for r in todo):
        from .align import Aligner, aligner_for, refine
        kind = aligner_for(s.get("aligner", "mms"), language)
        if kind is None:
            out["notes"].append("no aligner for this language: Parakeet's own word times were kept (~0.07 s)")
        else:
            aligner = Aligner(device, kind)
            out["aligner"] = aligner.label
            for i, rec in enumerate(todo, 1):
                if not rec.get("_words"):
                    continue
                try:
                    refine(rec["_words"], rec["_samples"], aligner, quiet, language)
                except Exception as e:                   # noqa: BLE001 - keep Parakeet's times for this clip
                    rec["error"] = f"alignment failed, Parakeet's times kept: {e}"[:300]
                log(f"aligned {i}/{len(todo)}")
            del aligner
            _free_gpu()

    for rec in items:
        words = rec.pop("_words", None) or []
        rec.pop("_samples", None)
        rec["words"] = [w.to_dict() for w in words]
    out["files"] = items
    out["seconds"] = round(time.time() - t0, 1)
    return out
