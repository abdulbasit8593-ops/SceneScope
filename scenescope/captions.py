"""Caption files from word timings.

  <stem>_words.srt     one subtitle per word, each with its own start and end (word-level timing)
  <stem>_captions.srt  readable 2-4 word captions that follow the house caption rules
  <stem>_words.json    the same words for programs
  transcript.txt       '## start-end: sentence' lines, then 'start<TAB>end<TAB>word' (same layout as flow_analyze)
"""
from __future__ import annotations

import re
from pathlib import Path

from .util import srt_time, write_text, write_json
from .transcribe import Word

ABBREV = {"dr.", "mr.", "mrs.", "ms.", "st.", "vs.", "etc.", "e.g.", "i.e.", "jr.", "sr.", "prof.", "no.", "approx."}
FUNCTION_WORDS = set("""a an the my your his her its our their and or but nor so to of in on at for from by with as
that this these those is are was were be been am it i he she we they you me him them us if than then into onto
up down over about just very""".split())
COMPOUNDS = ["blood vessel", "nitric oxide", "beer belly", "belly fat", "every day", "money-back guarantee",
             "money back guarantee", "wake up", "back up", "sell out", "castor oil", "castor oil pack", "lymphatic drainage",
             "brain fog", "30 day", "30-day"]


def ends_sentence(token: str) -> bool:
    t = token.strip().rstrip("\"')]}”’")
    if not t:
        return False
    low = t.lower()
    if low in ABBREV or re.fullmatch(r"(?:[a-z]\.){2,}", low):
        return False
    return t.endswith((".", "!", "?", "…"))


def sentences(words: list[Word]) -> list[list[int]]:
    out, cur = [], []
    for i, w in enumerate(words):
        cur.append(i)
        nxt = words[i + 1] if i + 1 < len(words) else None
        if ends_sentence(w.w) or nxt is None or nxt.start - w.end > 1.2:
            out.append(cur)
            cur = []
    return out


def _clean(w: str) -> str:
    return re.sub(r"[^\w'-]", "", w.lower())


def _units(words: list[Word], idx: list[int], extra_terms: list[str]) -> list[list[int]]:
    """Group a sentence's words into units: compound terms and number+noun count as one word."""
    terms = sorted({t.lower() for t in COMPOUNDS + list(extra_terms or [])}, key=lambda t: -len(t.split()))
    toks = [_clean(words[i].w) for i in idx]
    units, k = [], 0
    while k < len(idx):
        hit = 0
        for t in terms:
            parts = t.split()
            if toks[k:k + len(parts)] == parts:
                hit = len(parts)
                break
        if not hit and re.fullmatch(r"\d[\d,.]*|one|two|three|four|five|six|seven|eight|nine|ten|twenty|thirty|hundred", toks[k] or "") \
                and k + 1 < len(idx) and toks[k + 1] not in FUNCTION_WORDS:
            hit = 2
        hit = max(1, hit)
        units.append(idx[k:k + hit])
        k += hit
    return units


def _split(units: list[list[int]], words: list[Word], max_units: int = 4) -> list[list[int]]:
    """Choose where to break a sentence: 3-4 units per caption preferred, 2 allowed, never ending a
    caption on a function word unless the sentence ends there (cheapest split by dynamic programming)."""
    n = len(units)
    size_cost = {1: 9.0, 2: 3.0, 3: 0.0, 4: 0.3}
    best = [0.0] + [float("inf")] * n
    back = [0] * (n + 1)
    for j in range(1, n + 1):
        for size in range(1, min(max_units, j) + 1):
            i = j - size
            c = best[i] + size_cost.get(size, 9.0)
            if size == 1 and n > 1:
                c += 4.0
            last_word = _clean(words[units[j - 1][-1]].w)
            if j < n and last_word in FUNCTION_WORDS:
                c += 6.0
            if c < best[j]:
                best[j], back[j] = c, i
    cuts, j = [], n
    while j > 0:
        cuts.append((back[j], j))
        j = back[j]
    return [[w for u in units[a:b] for w in u] for a, b in reversed(cuts)]


def phrase_captions(words: list[Word], extra_terms: list[str] | None = None, max_units: int = 4) -> list[dict]:
    caps = []
    for sent in sentences(words):
        for chunk in _split(_units(words, sent, extra_terms or []), words, max_units):
            caps.append({"start": words[chunk[0]].start, "last_end": words[chunk[-1]].end,
                         "text": " ".join(words[i].w for i in chunk), "words": chunk})
    for a, b in zip(caps, caps[1:]):                    # contiguous unless the pause is longer than 0.6 s
        a["end"] = b["start"] if b["start"] - a["last_end"] <= 0.6 else min(b["start"], a["last_end"] + 0.3)
    if caps:
        caps[-1]["end"] = caps[-1]["last_end"] + 0.3
    return caps


def srt(entries: list[tuple[float, float, str]]) -> str:
    blocks = [f"{i}\n{srt_time(a)} --> {srt_time(max(b, a + 0.001))}\n{t}\n" for i, (a, b, t) in enumerate(entries, 1)]
    return "\n".join(blocks)


def write_all(out_dir: Path, stem: str, words: list[Word], meta: dict, extra_terms: list[str] | None = None) -> dict:
    files = {}
    if not words:
        return files
    write_text(out_dir / f"{stem}_words.srt", srt([(w.start, w.end, w.w) for w in words]))
    files["words_srt"] = f"{stem}_words.srt"
    caps = phrase_captions(words, extra_terms)
    write_text(out_dir / f"{stem}_captions.srt", srt([(c["start"], c["end"], c["text"]) for c in caps]))
    files["captions_srt"] = f"{stem}_captions.srt"
    write_json(out_dir / f"{stem}_words.json", {**meta, "words": [w.to_dict() for w in words]}, indent=None)
    files["words_json"] = f"{stem}_words.json"
    lines = []
    for sent in sentences(words):
        a, b = words[sent[0]].start, words[sent[-1]].end
        lines.append(f"## {a:.2f}-{b:.2f}: " + " ".join(words[i].w for i in sent))
    lines.append("")
    lines += [f"{w.start:.3f}\t{w.end:.3f}\t{w.w}" for w in words]
    write_text(out_dir / "transcript.txt", "\n".join(lines) + "\n")
    files["transcript"] = "transcript.txt"
    return files
