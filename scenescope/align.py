"""Forced alignment: given the words Parakeet heard, find exactly where each one starts and ends.

How it works: a second acoustic model (wav2vec2) looks at the audio every 20 ms and says how likely each letter is.
Since we already know the words, we only need the best path through those letters in order (the Viterbi algorithm).
The first and last letter of a word give its start and end. Each model recognises letters slightly after a word
starts and slightly before it ends; those measured offsets are corrected.

Two aligners (measured on 160 human-labelled TIMIT sentences, 1,362 words, 2026-10-18):
  "mms"  MMS-300m forced aligner (Meta MMS), many languages: mean error 25 ms, 89% of word boundaries within
         50 ms, 99% within 100 ms. The default.
  "w2v"  facebook/wav2vec2-base-960h, English only: mean error 30 ms, 84% within 50 ms, 98% within 100 ms.
  Parakeet's own times, for comparison: mean error ~66 ms, 46% within 50 ms.
"""
from __future__ import annotations

import json
import os
import re
import unicodedata

import numpy as np

from .util import Progress
from .transcribe import Word, SR

ALIGNERS = {
    #        repo                                           start bias, end bias (s), languages, label
    "w2v": ("facebook/wav2vec2-base-960h", 0.052, 0.033, {"en"}, "wav2vec2-base-960h aligner"),
    "mms": ("MahmoudAshraf/mms-300m-1130-forced-aligner", 0.033, 0.0295, None, "MMS-300m forced aligner"),
}
ALIGNER_REPO = ALIGNERS["mms"][0]
FRAME_S = 0.02
MAX_SHIFT_S = 0.35            # disagreeing with Parakeet by more than this = alignment went wrong: keep Parakeet's
BLOCK_S = 16.0
NEG = -1e30


def aligner_for(kind: str, language: str) -> str | None:
    """Which aligner to use, or None when the chosen one does not cover the language (Parakeet's times are kept)."""
    kind = kind if kind in ALIGNERS else "mms"
    langs = ALIGNERS[kind][3]
    return kind if langs is None or language in langs else None


class Aligner:
    def __init__(self, device: str = "auto", kind: str = "mms"):
        import torch
        from huggingface_hub import snapshot_download
        from transformers import Wav2Vec2ForCTC
        self.kind = kind if kind in ALIGNERS else "mms"
        repo, self.start_bias, self.end_bias, _, self.label = ALIGNERS[self.kind]
        path = snapshot_download(repo, allow_patterns=["*.json", "*.txt", "model.safetensors"])
        self.device = "cuda" if device in ("auto", "cuda") and torch.cuda.is_available() else "cpu"
        self.dtype = torch.float16 if self.device == "cuda" else torch.float32
        self.model = Wav2Vec2ForCTC.from_pretrained(path).to(self.device, self.dtype).eval()
        self.vocab = json.load(open(os.path.join(path, "vocab.json"), encoding="utf-8"))
        self.blank = self.vocab.get("<blank>", self.vocab.get("<pad>", 0))
        self.lower = any(len(c) == 1 and c.islower() for c in self.vocab)
        self.sep = self.vocab.get("|")             # word separator in the English model's alphabet
        pre = json.load(open(os.path.join(path, "preprocessor_config.json"), encoding="utf-8"))
        self.normalize = pre.get("do_normalize", True)

    def emissions(self, x: np.ndarray) -> np.ndarray:
        import torch
        if self.normalize:
            x = (x - x.mean()) / (x.std() + 1e-7)
        with torch.inference_mode():
            t = torch.from_numpy(x.astype(np.float32))[None].to(self.device, self.dtype)
            logits = self.model(t).logits[0].float()
        return torch.log_softmax(logits, -1).cpu().numpy()

    def tokens(self, word: str, lang: str) -> list[int]:
        s = spoken_form(word, lang).replace("’", "'")
        s = "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c))
        s = s.lower() if self.lower else s.upper()
        skip = ("<blank>", "<pad>", "</s>", "<s>", "<unk>", "|")
        return [self.vocab[c] for c in s if c in self.vocab and c not in skip]


def spoken_form(word: str, lang: str = "en") -> str:
    """'30' -> 'thirty', '3:00AM' -> 'three am', '&' -> 'and': letters an acoustic model can find."""
    w = word.replace("&", " and ").replace("%", " percent ").replace("+", " plus ").replace("@", " at ")
    w = re.sub(r"(\d+):(\d\d)", lambda m: f"{m.group(1)} {'' if m.group(2) == '00' else m.group(2)}", w)

    def num(m):
        s = m.group(0).replace(",", "")
        try:
            from num2words import num2words
            lg = lang if lang not in ("multi", "auto") else "en"
            if re.fullmatch(r"\d+(st|nd|rd|th)", s, re.I):
                return " " + num2words(int(re.sub(r"\D", "", s)), to="ordinal", lang=lg) + " "
            if "." in s:
                return " " + num2words(float(s), lang=lg) + " "
            return " " + num2words(int(s), lang=lg) + " "
        except Exception:                                        # noqa: BLE001
            return " "
    w = re.sub(r"\d+(?:[.,]\d+)*(?:st|nd|rd|th)?", num, w, flags=re.I)
    return w.replace("-", " ")


def ctc_viterbi(logp: np.ndarray, tokens: list[int], blank: int):
    """Best CTC path for `tokens` through log-probs (T, V): per-token (first_frame, last_frame), or None."""
    T, L = logp.shape[0], len(tokens)
    if L == 0:
        return []
    need = L + sum(1 for a, b in zip(tokens, tokens[1:]) if a == b)
    if T < need:
        return None
    S = 2 * L + 1
    ext = np.full(S, blank, dtype=np.int64)
    ext[1::2] = tokens
    skip_ok = np.zeros(S, bool)
    skip_ok[2:] = (ext[2:] != blank) & (ext[2:] != ext[:-2])
    em = logp[:, ext]
    dp = np.full(S, NEG)
    dp[0], dp[1] = em[0, 0], em[0, 1]
    bp = np.zeros((T, S), np.int8)
    n1, n2 = np.array([NEG]), np.array([NEG, NEG])
    for t in range(1, T):
        p1 = np.concatenate((n1, dp[:-1]))
        p2 = np.where(skip_ok, np.concatenate((n2, dp[:-2])), NEG)
        best = np.maximum(dp, np.maximum(p1, p2))
        bp[t] = np.where(best == dp, 0, np.where(best == p1, 1, 2))
        dp = best + em[t]
    s = S - 1 if dp[S - 1] >= dp[S - 2] else S - 2
    path = np.empty(T, np.int64)
    for t in range(T - 1, -1, -1):
        path[t] = s
        s -= int(bp[t, s])
    spans = []
    for k in range(L):
        idx = np.nonzero(path == 2 * k + 1)[0]
        spans.append((int(idx[0]), int(idx[-1])) if len(idx) else None)
    return spans


def _blocks(words: list[Word]) -> list[list[int]]:
    """Group consecutive words into stretches of at most BLOCK_S seconds, preferring to split at pauses."""
    out, cur = [], []
    for i, w in enumerate(words):
        if cur and (w.end - words[cur[0]].start > BLOCK_S or w.start - words[cur[-1]].end > 1.5):
            out.append(cur)
            cur = []
        cur.append(i)
    if cur:
        out.append(cur)
    return out


def refine(words: list[Word], samples: np.ndarray, aligner: Aligner, progress: Progress, lang: str = "en") -> dict:
    n_s = len(samples) / SR
    blocks = _blocks(words)
    stats = {"words_aligned": 0, "words_kept": 0}
    for bi, idx in enumerate(blocks):
        first, last = words[idx[0]], words[idx[-1]]
        w0 = max(0.0, first.start - 0.6)
        w1 = min(n_s, last.end + 0.6)
        logp = aligner.emissions(samples[int(w0 * SR):int(w1 * SR)])
        toks, owner = [], []
        for i in idx:
            wt = aligner.tokens(words[i].w, lang)
            if aligner.sep is not None and toks and wt:
                toks.append(aligner.sep)            # the word boundary the model was trained with
                owner.append(-1)
            for t in wt:
                toks.append(t)
                owner.append(i)
        spans = ctc_viterbi(logp, toks, aligner.blank) if toks else None
        found: dict[int, list[int]] = {}
        if spans:
            for k, sp in enumerate(spans):
                if sp is None or owner[k] < 0:
                    continue
                o = found.setdefault(owner[k], [sp[0], sp[1]])
                o[1] = sp[1]
        for i in idx:
            w = words[i]
            if i in found:
                s = w0 + found[i][0] * FRAME_S - aligner.start_bias
                e = w0 + (found[i][1] + 1) * FRAME_S + aligner.end_bias
                if abs(s - w.tdt) <= MAX_SHIFT_S and e > s:
                    w.start, w.end, w.src = s, e, "aligned"
                    stats["words_aligned"] += 1
                    continue
            stats["words_kept"] += 1
        progress.update((bi + 1) / len(blocks), f"Aligning words {bi + 1}/{len(blocks)}")
    # tidy: in order, no overlaps (touching words meet in the middle), at least 20 ms long
    for a, b in zip(words, words[1:]):
        if a.end > b.start:
            mid = (a.end + b.start) / 2
            a.end = b.start = max(a.start + 0.02, mid)
        if b.start < a.start + 0.02:
            b.start = a.start + 0.02
    for w in words:
        w.start = max(0.0, w.start)
        w.end = min(n_s, max(w.end, w.start + 0.02))
    return stats
