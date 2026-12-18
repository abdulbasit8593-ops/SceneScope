"""Scene-change detection: three detectors vote, the merge decides (same logic as the verified scene_cuts.py).

  1. TransNetV2 scores every frame (tiny 48x27 copy): "is this the first frame of a new shot?".
     Reliable for cuts, dissolves and fades; ignores flashes, fast pans and caption changes.
  2. OmniShotCut (2026) finds fancy transitions (slide, wipe, push) and names them. Only its
     transitions are trusted; its other changes are candidates, because it also reacts to captions.
  3. PySceneDetect (classic colour comparison) proposes jump cuts the networks miss. Every extra
     candidate must pass a "does the change stick, and does it cover most of the frame?" test.
Each boundary is then labelled by what it looks like: same scene on both sides = jump cut.
"""
from __future__ import annotations

import contextlib
from dataclasses import dataclass, field, asdict
from pathlib import Path

import numpy as np

from .util import VideoInfo, Progress, decode, read_json, write_json

TRANSNET_THRESHOLD = 0.5
MERGE_FRAMES = 3
GRADUAL_MIN_FRAMES = 3
JUMP_MIN_SCORE = 5.0
JUMP_MIN_RATIO = 2.8
SAME_SCENE_COLOURS = 0.92
SAME_SCENE_LAYOUT = 0.60
MIN_SCENE_FRAMES = 4


@dataclass
class Boundary:
    frame: int                                   # first frame of the new scene
    kind: str                                    # "Cut" | "Transition" | "Jump cut"
    detail: str = ""                             # transition type, e.g. "Dissolve"
    span: tuple[int, int] | None = None          # transition frames (first, last)
    confidence: float = 0.0
    sources: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        d = asdict(self)
        d["span"] = list(self.span) if self.span else None
        return d

    @staticmethod
    def from_dict(d: dict) -> "Boundary":
        return Boundary(frame=int(d["frame"]), kind=d["kind"], detail=d.get("detail", ""),
                        span=tuple(d["span"]) if d.get("span") else None, confidence=float(d.get("confidence", 0)),
                        sources=list(d.get("sources", [])))


def pick_device(want: str = "auto") -> str:
    import torch
    if want != "auto":
        return want
    return "cuda" if torch.cuda.is_available() else "cpu"


@contextlib.contextmanager
def cuda_calls_go_to(device: str):
    """OmniShotCut calls .to("cuda") directly; without an NVIDIA GPU we redirect those calls."""
    import torch
    if device == "cuda":
        yield
        return
    orig_m, orig_t = torch.nn.Module.to, torch.Tensor.to

    def fix(args, kwargs):
        args = tuple(device if isinstance(a, str) and a.startswith("cuda") else a for a in args)
        if isinstance(kwargs.get("device"), str) and kwargs["device"].startswith("cuda"):
            kwargs["device"] = device
        return args, kwargs

    def m_to(self, *a, **k):
        a, k = fix(a, k)
        return orig_m(self, *a, **k)

    def t_to(self, *a, **k):
        a, k = fix(a, k)
        return orig_t(self, *a, **k)

    torch.nn.Module.to, torch.Tensor.to = m_to, t_to
    try:
        yield
    finally:
        torch.nn.Module.to, torch.Tensor.to = orig_m, orig_t


# ----------------------------------------------------------------------------- detector 1: TransNetV2
def transnet_scores(info: VideoInfo, device: str, progress: Progress) -> np.ndarray:
    """Same windowing as TransNetV2.predict_frames (100-frame windows, step 50, keep the middle 50),
    done here so we can report progress."""
    import torch
    from transnetv2_pytorch import TransNetV2
    model = TransNetV2(device=device)
    frames = torch.from_numpy(decode(info.path, 48, 27, info.fps).copy()).to(model.device)
    n = len(frames)
    pad_end = 25 + 50 - (n % 50 if n % 50 != 0 else 50)
    padded = torch.cat([frames[:1]] * 25 + [frames] + [frames[-1:]] * pad_end, 0)
    out, ptr, total = [], 0, max(1, (len(padded) - 100) // 50 + 1)
    with torch.no_grad():
        while ptr + 100 <= len(padded):
            single, _ = model.predict_raw(padded[ptr:ptr + 100][None])
            out.append(single[0, 25:75, 0].float().cpu())
            ptr += 50
            progress.update(len(out) / total, f"TransNetV2 {min(n, len(out) * 50)}/{n} frames")
    del model
    return torch.cat(out, 0)[:n].numpy().astype(np.float32)


def transnet_boundaries(scores: np.ndarray, threshold: float = TRANSNET_THRESHOLD) -> list[Boundary]:
    from transnetv2_pytorch import TransNetV2
    scenes = TransNetV2.predictions_to_scenes(scores, threshold=threshold)
    out = []
    for prev, nxt in zip(scenes[:-1], scenes[1:]):
        # prev[1]..nxt[0]-1 scored above the threshold. For a cut that is only the last frame of the old
        # shot, so nxt[0] is exactly the first frame of the new one (frame-exact on 48/48 test cuts).
        r0, r1 = int(prev[1]), int(nxt[0]) - 1
        conf = float(scores[r0:r1 + 2].max())
        if r1 - r0 + 1 >= GRADUAL_MIN_FRAMES + 1:
            out.append(Boundary(frame=(r0 + r1 + 1) // 2, kind="Transition", detail="Gradual",
                                span=(r0, r1), confidence=conf, sources=["TransNetV2"]))
        else:
            out.append(Boundary(frame=int(nxt[0]), kind="Cut", confidence=conf, sources=["TransNetV2"]))
    return out


# ----------------------------------------------------------------------------- detector 2: OmniShotCut
def omnishotcut_segments(info: VideoInfo, device: str, progress: Progress) -> list[dict]:
    import omnishotcut
    import omnishotcut.engine as eng
    orig_split = eng.split_videos

    def split_with_progress(*a, **k):
        items = list(orig_split(*a, **k))
        for i, it in enumerate(items):
            progress.update(i / max(1, len(items)), f"OmniShotCut window {i + 1}/{len(items)}")
            yield it

    eng.split_videos = split_with_progress
    try:
        with cuda_calls_go_to(device):
            model = omnishotcut.load("uva-cv-lab/OmniShotCut_v1.5", filename="OmniShotCut_ckpt.pth")
            a = model._model_args
            frames = decode(info.path, a.process_width, a.process_height, info.fps)
            ranges, intra, inter = model.inference(frames, mode="default")
    finally:
        eng.split_videos = orig_split
    return [dict(start=int(r[0]), end=int(r[1]), intra=i, inter=j) for r, i, j in zip(ranges, intra, inter)]


def omnishotcut_boundaries(segs: list[dict]):
    transitions, jumps = [], []
    for s in segs[1:]:
        if s["intra"] != "General":
            transitions.append(Boundary(frame=(s["start"] + s["end"]) // 2, kind="Transition", detail=s["intra"],
                                        span=(s["start"], max(s["end"] - 1, s["start"])), confidence=0.9,
                                        sources=["OmniShotCut"]))
        elif s["inter"] in ("Sudden_Jump", "Hard_Cut"):
            jumps.append(s["start"])
    return transitions, jumps


# ----------------------------------------------------------------------------- detector 3: PySceneDetect
def pyscenedetect_cuts(info: VideoInfo, progress: Progress) -> list[int]:
    from scenedetect import open_video, SceneManager, AdaptiveDetector
    video = open_video(str(info.path))
    sm = SceneManager()
    sm.add_detector(AdaptiveDetector())
    total = max(1, info.frames)
    step = max(300, total // 20)
    end = 0
    while end < total:
        end = min(total, end + step)
        sm.detect_scenes(video, end_time=end)
        progress.update(end / total, f"PySceneDetect {end}/{total} frames")
        if video.position.frame_num < end - 1:          # reached the real end of the file
            break
    return [int(s[0].frame_num) for s in sm.get_scene_list()[1:]]


# ----------------------------------------------------------------------------- jump test + labels
def _blocks(img: np.ndarray, grid=(16, 9)) -> np.ndarray:
    h, w = img.shape[:2]
    gh, gw = grid
    return img[: h - h % gh, : w - w % gw].reshape(gh, h // gh, gw, w // gw).mean(axis=(1, 3))


def jump_score(gray: np.ndarray, t: int, k: int = 3) -> tuple[float, float]:
    """Change between the k frames before t and the k frames from t on (75th-percentile block change,
    so a caption strip alone cannot win), and that change divided by the normal frame-to-frame motion
    around it (so camera moves don't count and flashes, which don't stick, fail)."""
    T = len(gray)
    if t - 2 * k < 0 or t + 2 * k > T:
        return 0.0, 0.0
    pre, post = gray[t - k:t].mean(0), gray[t:t + k].mean(0)
    pre2, post2 = gray[t - 2 * k:t - k].mean(0), gray[t + k:t + 2 * k].mean(0)
    change = np.percentile(np.abs(_blocks(post) - _blocks(pre)), 75)
    base = max(np.percentile(np.abs(_blocks(pre) - _blocks(pre2)), 75),
               np.percentile(np.abs(_blocks(post2) - _blocks(post)), 75), 1.0)
    return float(change), float(change / base)


def same_scene(rgb: np.ndarray, t: int) -> bool:
    """Same colours (hue/saturation histogram) and same rough layout (9x16 grey miniature) on both
    sides of the boundary = the scene continues, so it is a jump cut."""
    import cv2
    a = np.ascontiguousarray(rgb[max(t - 2, 0)])
    b = np.ascontiguousarray(rgb[min(t + 1, len(rgb) - 1)])

    def hist(img):
        h = cv2.calcHist([cv2.cvtColor(img, cv2.COLOR_RGB2HSV)], [0, 1], None, [24, 16], [0, 180, 0, 256])
        return cv2.normalize(h, None).flatten()

    colours = cv2.compareHist(hist(a), hist(b), cv2.HISTCMP_CORREL)
    size = (9, 16) if a.shape[0] >= a.shape[1] else (16, 9)
    ga = cv2.resize(cv2.cvtColor(a, cv2.COLOR_RGB2GRAY), size, interpolation=cv2.INTER_AREA).astype(np.float32).ravel()
    gb = cv2.resize(cv2.cvtColor(b, cv2.COLOR_RGB2GRAY), size, interpolation=cv2.INTER_AREA).astype(np.float32).ravel()
    layout = float(np.corrcoef(ga, gb)[0, 1]) if ga.std() > 0 and gb.std() > 0 else 0.0
    return colours >= SAME_SCENE_COLOURS and layout >= SAME_SCENE_LAYOUT


def merge(n_frames: int, tn: list[Boundary], osc_trans: list[Boundary], candidates: list[int],
          rgb: np.ndarray | None) -> list[Boundary]:
    gray = rgb.astype(np.float32).mean(axis=3) if rgb is not None else None
    events: list[Boundary] = [Boundary.from_dict(b.to_dict()) for b in tn]
    for b in osc_trans:
        lo, hi = b.span[0] - MERGE_FRAMES, b.span[1] + MERGE_FRAMES
        hit = [e for e in events if lo <= e.frame <= hi]
        if hit:
            e = max(hit, key=lambda x: x.confidence)
            e.kind, e.detail, e.span = "Transition", b.detail, b.span
            e.frame = (b.span[0] + b.span[1] + 1) // 2
            e.sources.append("OmniShotCut")
        else:
            events.append(Boundary.from_dict(b.to_dict()))
    if gray is not None:
        for c in sorted(set(candidates)):
            if any(abs(c - e.frame) <= MERGE_FRAMES or (e.span and e.span[0] - MERGE_FRAMES <= c <= e.span[1] + MERGE_FRAMES)
                   for e in events):
                continue
            score, ratio = jump_score(gray, c)
            if score >= JUMP_MIN_SCORE and ratio >= JUMP_MIN_RATIO:
                events.append(Boundary(frame=c, kind="Jump cut", confidence=round(min(score / 20, 1.0), 2),
                                       sources=["PySceneDetect/OmniShotCut"]))
    events.sort(key=lambda e: e.frame)
    tidy: list[Boundary] = []
    for e in events:
        if e.frame < MIN_SCENE_FRAMES or e.frame > n_frames - MIN_SCENE_FRAMES:
            continue
        if tidy and e.frame - tidy[-1].frame < MIN_SCENE_FRAMES:
            tidy[-1] = max(tidy[-1], e, key=lambda x: (x.kind != "Jump cut", x.confidence))
            continue
        tidy.append(e)
    if rgb is not None:
        for e in tidy:
            if e.kind in ("Cut", "Jump cut"):
                e.kind = "Jump cut" if same_scene(rgb, e.frame) else "Cut"
    return tidy


def small_frames(info: VideoInfo) -> np.ndarray:
    return decode(info.path, 90, 160, info.fps) if info.height >= info.width else decode(info.path, 160, 90, info.fps)


# ----------------------------------------------------------------------------- entry point
def detect(info: VideoInfo, cache: Path, progress: Progress, device: str = "auto", jump_cuts: bool = True):
    """Returns (boundaries, small RGB frames). Detector outputs are cached in `cache` so re-runs are instant."""
    device = pick_device(device)
    cache.mkdir(parents=True, exist_ok=True)
    stamp = {"size": info.path.stat().st_size, "mtime": int(info.path.stat().st_mtime), "frames": info.frames}
    valid = read_json(cache / "cuts_meta.json") == stamp

    progress.stage("decode", "Reading frames")
    small = small_frames(info)
    if abs(len(small) - info.frames) > 0:
        info.frames = len(small)                     # trust the decoder's constant-fps frame count
        stamp["frames"] = info.frames
    progress.done(f"{info.frames} frames")

    progress.stage("transnet", "Finding cuts (TransNetV2)")
    f = cache / "transnet_scores.npy"
    if valid and f.exists():
        scores = np.load(f)
    else:
        scores = transnet_scores(info, device, progress)
        np.save(f, scores)
    scores = scores[: info.frames]
    tn = transnet_boundaries(scores)
    progress.done(f"{len(tn)} boundaries")

    progress.stage("omnishotcut", "Finding transitions (OmniShotCut)")
    f = cache / "omnishotcut.json"
    segs = read_json(f) if valid else None
    if segs is None:
        segs = omnishotcut_segments(info, device, progress)
        write_json(f, segs, indent=None)
    osc_trans, osc_jumps = omnishotcut_boundaries(segs)
    progress.done(f"{len(osc_trans)} transitions")

    psd: list[int] = []
    if jump_cuts:
        progress.stage("pyscenedetect", "Checking for jump cuts (PySceneDetect)")
        f = cache / "pyscenedetect.json"
        psd = read_json(f) if valid else None
        if psd is None:
            psd = pyscenedetect_cuts(info, progress)
            write_json(f, psd, indent=None)
        progress.done(f"{len(psd)} candidates")
    write_json(cache / "cuts_meta.json", stamp)

    progress.stage("merge", "Merging the votes")
    bounds = merge(info.frames, tn, osc_trans, (osc_jumps + psd) if jump_cuts else [], small)
    try:
        import torch
        if torch.cuda.is_available():
            torch.cuda.empty_cache()
    except Exception:
        pass
    progress.done(f"{len(bounds) + 1} scenes")
    return bounds, small, scores
