"""Speech to text with NVIDIA Parakeet TDT 0.6B, then word timings tightened by forced alignment.

Why two steps (measured on 160 human-labelled TIMIT sentences, see README "Timing accuracy"):
  Parakeet alone places word boundaries on an 80 ms grid: mean error ~66 ms, 46% within 50 ms.
  Re-aligning Parakeet's words with a wav2vec2 forced aligner (20 ms grid, bias-corrected): mean error
  ~25 ms (MMS aligner, the default) or ~30 ms (wav2vec2, English only): about one video frame.

Parakeet runs through ONNX Runtime (the same NVIDIA model, exported to ONNX), because NVIDIA's NeMo
toolkit does not support Windows. On an NVIDIA GPU it uses CUDA; otherwise the CPU (int8).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

import numpy as np

from .util import Progress

SR = 16000
PARAKEET = {
    "en": ("nemo-parakeet-tdt-0.6b-v2", "Parakeet TDT 0.6B v2 (English)"),
    "multi": ("nemo-parakeet-tdt-0.6b-v3", "Parakeet TDT 0.6B v3 (25 European languages)"),
}
WIN_S, OVERLAP_S = 20.0, 3.0           # Parakeet ONNX works on windows of up to ~20-30 s


@dataclass
class Word:
    w: str
    start: float
    end: float
    src: str = "parakeet"               # "aligned" once forced alignment confirmed it
    tdt: float = 0.0                    # Parakeet's own start time, kept for reference

    def to_dict(self) -> dict:
        return {"w": self.w, "start": round(self.start, 3), "end": round(self.end, 3), "src": self.src}


@dataclass
class AsrEngine:
    model: object
    name: str
    label: str
    device: str
    quantization: str | None
    notes: list[str] = field(default_factory=list)


def onnx_device(want: str = "auto") -> tuple[list[str], str, list[str]]:
    import onnxruntime as ort
    notes = []
    avail = ort.get_available_providers()
    if want in ("auto", "cuda") and "CUDAExecutionProvider" in avail:
        try:
            import torch  # noqa: F401  (loads CUDA DLLs that onnxruntime can share)
        except Exception:
            pass
        if hasattr(ort, "preload_dlls"):                         # onnxruntime 1.21+; older builds use torch's DLLs
            try:
                ort.preload_dlls()
            except Exception:                                    # noqa: BLE001
                pass
        return ["CUDAExecutionProvider", "CPUExecutionProvider"], "cuda", notes
    if want in ("auto", "directml") and "DmlExecutionProvider" in avail:
        return ["DmlExecutionProvider", "CPUExecutionProvider"], "directml", notes
    if want in ("auto", "cuda") and "CUDAExecutionProvider" not in avail:
        notes.append("onnxruntime-gpu is not installed, so Parakeet runs on the CPU.")
    return ["CPUExecutionProvider"], "cpu", notes


def load_asr(language: str = "en", device: str = "auto") -> AsrEngine:
    import onnx_asr
    name, label = PARAKEET.get(language, PARAKEET["en"])
    providers, dev, notes = onnx_device(device)
    quant = "int8" if dev == "cpu" else None
    model = onnx_asr.load_model(name, quantization=quant, providers=providers)
    try:                                                         # what onnxruntime actually used
        used = model.asr._encoder.get_providers()[0]
        if dev != "cpu" and used == "CPUExecutionProvider":
            notes.append("onnxruntime could not use the GPU (usually an old NVIDIA driver: update it, then run "
                         "setup.bat again); Parakeet ran on the CPU instead.")
            dev = "cpu"
    except Exception:                                            # noqa: BLE001
        pass
    return AsrEngine(model=model.with_timestamps(), name=name, label=label, device=dev, quantization=quant, notes=notes)


def _windows(n_s: float) -> list[tuple[float, float]]:
    if n_s <= WIN_S:
        return [(0.0, n_s)]
    hop = WIN_S - OVERLAP_S
    out, ws = [], 0.0
    while ws + WIN_S < n_s:
        out.append((ws, ws + WIN_S))
        ws += hop
    out.append((max(0.0, n_s - WIN_S), n_s))
    return out


def _words_from(res, offset: float) -> list[Word]:
    words: list[Word] = []
    toks = res.tokens or []
    times = res.timestamps or []
    last_tok = {}
    for tok, t in zip(toks, times):
        if tok.startswith(" ") or not words:
            words.append(Word(w=tok.strip(), start=offset + t, end=offset + t))
        else:
            words[-1].w += tok
        last_tok[len(words) - 1] = offset + t
    out = []
    for i, w in enumerate(words):
        if not re.search(r"\w", w.w):
            if out:                                              # stray punctuation: glue to the previous word
                out[-1].w += w.w
            continue
        w.tdt = w.start
        w.end = last_tok[i] + 0.08
        out.append(w)
    return out


def transcribe(samples: np.ndarray, engine: AsrEngine, progress: Progress) -> list[Word]:
    """Words with Parakeet's timings. Long audio is cut into 20 s windows that overlap by 3 s; each word
    is taken from the window where it sits furthest from an edge, so nothing is cut in half."""
    n_s = len(samples) / SR
    if n_s < 0.3:
        return []
    wins = _windows(n_s)
    bounds = [(wins[i][1] + wins[i + 1][0]) / 2 for i in range(len(wins) - 1)]
    words: list[Word] = []
    batch = 4
    for b0 in range(0, len(wins), batch):
        group = wins[b0:b0 + batch]
        arrays = [samples[int(ws * SR):int(we * SR)].astype(np.float32) for ws, we in group]
        results = engine.model.recognize(arrays, sample_rate=SR)
        for k, (res, (ws, we)) in enumerate(zip(results, group)):
            i = b0 + k
            c0 = bounds[i - 1] if i > 0 else -1.0
            c1 = bounds[i] if i < len(bounds) else n_s + 1.0
            words += [w for w in _words_from(res, ws) if c0 <= w.start < c1]
        progress.update(min(1.0, (b0 + len(group)) / len(wins)), f"Parakeet {min(len(wins), b0 + len(group))}/{len(wins)} windows")
    words.sort(key=lambda w: w.start)
    for a, b in zip(words, words[1:]):                           # a word ends at the latest where the next starts
        a.end = max(a.start + 0.04, min(a.end + 0.16, b.start))
    if words:
        words[-1].end = min(n_s, words[-1].end + 0.16)
    return words
