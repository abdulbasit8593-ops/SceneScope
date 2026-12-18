"""Cut a character (or any object) out of a video frame: a transparent PNG with clean, soft edges.

Two questions, two kinds of model:
  * WHICH pixels. "Main subject": BiRefNet keeps what stands out in the frame. A click or a box goes to SAM 2.1, which
    outlines exactly that object. Words ("the girl in red") go to Grounding DINO, which finds the box, then SAM
    outlines what is in it. Grounding DINO also finds every character in the frame up front, so one click on a
    character selects all of them, not just the shirt under the cursor.
  * The EDGE. A matting model works out how see-through every edge pixel is (hair, fur, motion blur): BiRefNet's
    dynamic-resolution matting model for real footage, ToonOut (BiRefNet retrained on anime) for cartoons.
Last, the colour of each see-through edge pixel is cleaned of the old background, so there is no halo on a new one.

Models download on first use into models/huggingface (setup fetches them ahead of time):
  ZhengPeng7/BiRefNet_dynamic-matting  MIT         0.45 GB   edges, real footage
  joelseytre/toonout                   MIT         0.89 GB   edges, cartoons and anime
  facebook/sam2.1-hiera-large          Apache-2.0  0.90 GB   outline of the clicked object
  IDEA-Research/grounding-dino-base    Apache-2.0  0.93 GB   words -> boxes
"""
from __future__ import annotations

import collections
import gc
import io
import math
import threading
import time
import uuid
from dataclasses import dataclass, field
from fractions import Fraction
from pathlib import Path

import numpy as np

from . import config  # noqa: F401  (model cache location)
from .util import read_json, run, tool

REPOS = {   # (repo, pinned commit): the BiRefNet models run code from their repo, so it is pinned
    "matte": ("ZhengPeng7/BiRefNet_dynamic-matting", "074df545be87034e74a96bf71566ecbbc4c15f0a", "model.safetensors"),
    "toon_code": ("ZhengPeng7/BiRefNet", "e2bf8e4460fc8fa32bba5ea4d94b3233d367b0e4", "birefnet.py"),
    "toon": ("joelseytre/toonout", "cbf720eca394edcde66b861a8a8c20fbabe9c748", "birefnet_finetuned_toonout.pth"),
    "sam": ("facebook/sam2.1-hiera-large", "665f8e2ad61cf5f53d65644ff27c8ee525124610", "model.safetensors"),
    "dino": ("IDEA-Research/grounding-dino-base", "12bdfa3120f3e7ec7b434d90674b3396eccf88eb", "model.safetensors"),
}
LABELS = {"matte": "BiRefNet matting", "toon": "ToonOut", "sam": "SAM 2.1", "dino": "Grounding DINO"}
SIZES_GB = {"matte": 0.45, "toon": 0.89, "sam": 0.9, "dino": 0.93}
PEOPLE_PROMPT = "person. animal."
IDLE_UNLOAD_S = 8 * 60
MEAN = np.array([0.485, 0.456, 0.406], np.float32)
STD = np.array([0.229, 0.224, 0.225], np.float32)
BACKGROUNDS = {"white": (255, 255, 255), "black": (0, 0, 0), "grey": (128, 128, 128), "green": (0, 255, 0)}


class CutError(RuntimeError):
    """A problem the user can act on (nothing found, models not downloadable)."""


STATUS = {"msg": "", "since": 0.0}          # what the cut-out is doing right now (the app shows it while it waits)


def _status(msg: str) -> None:
    STATUS.update(msg=msg, since=time.time())


# ----------------------------------------------------------------------------- models
def downloaded(name: str) -> bool:
    from huggingface_hub import try_to_load_from_cache
    repo, rev, f = REPOS[name]
    try:
        return isinstance(try_to_load_from_cache(repo, f, revision=rev), str)
    except Exception:                                            # noqa: BLE001
        return False


def models_state() -> dict:
    return {k: downloaded(k) for k in ("matte", "toon", "sam", "dino")}


def _no_gpu_wanted() -> bool:
    """Set by the app: True while an analysis runs, so cuts leave the GPU memory to it (a cut then takes longer)."""
    return False


GPU_IN_USE = _no_gpu_wanted


class _Models:
    """Loads each model the first time it is needed and keeps it while the cut-out is in use. After a few idle
    minutes, or when an analysis starts, everything is released so the GPU memory is free again."""

    def __init__(self):
        self.lock = threading.RLock()
        self.loaded: dict[str, object] = {}
        self.device = ""
        self.cpu_until = 0.0                 # after the GPU ran out of memory: use the CPU for a while
        self.last_used = 0.0
        self._watch: threading.Thread | None = None

    def want_device(self) -> str:
        import torch
        if time.time() < self.cpu_until or GPU_IN_USE():
            return "cpu"
        return "cuda" if torch.cuda.is_available() else "cpu"

    def get(self, name: str):
        with self.lock:
            dev = self.want_device()
            if self.loaded and dev != self.device:
                self.unload()
            self.device = dev
            if name not in self.loaded:
                if name in ("matte", "toon"):        # one matting model at a time: they are the big ones
                    self.loaded.pop("toon" if name == "matte" else "matte", None)
                    _free()
                need = [n for n in ((name, "toon_code") if name == "toon" else (name,)) if not downloaded(n)]
                gb = sum(SIZES_GB.get(n, 0) for n in need)
                _status(f"Downloading {LABELS[name]} ({gb:.1f} GB, first time only)" if need else f"Loading {LABELS[name]}")
                try:
                    self.loaded[name] = _LOADERS[name](dev)
                except ImportError as e:
                    raise CutError(f"The cut-out needs Python packages that setup installs ({e}). Run setup.bat again; "
                                   "it keeps everything else.") from e
                except OSError as e:
                    raise CutError(f"Could not load {LABELS[name]}: {e}. Connect to the internet once so it can download, "
                                   "or run setup again.") from e
            self.last_used = time.time()
            if not self._watch:
                self._watch = threading.Thread(target=self._idle_loop, daemon=True)
                self._watch.start()
            return self.loaded[name]

    def unload(self) -> None:
        with self.lock:
            self.loaded.clear()
            for f in _FRAMES.values():
                f.emb = None
            _free()

    def _idle_loop(self):
        while True:
            time.sleep(30)
            if self.loaded and time.time() - self.last_used > IDLE_UNLOAD_S and self.lock.acquire(blocking=False):
                try:
                    self.unload()
                finally:
                    self.lock.release()


MODELS = _Models()


def _free():
    gc.collect()
    try:
        import torch
        if torch.cuda.is_available():
            torch.cuda.empty_cache()
    except Exception:                                            # noqa: BLE001
        pass


def release_gpu() -> None:
    """An analysis is starting: give it the GPU memory (waits for a cut in progress to finish)."""
    if MODELS.loaded and MODELS.device == "cuda":
        MODELS.unload()


def _place(m, dev: str):
    m.eval()
    return (m.half() if dev == "cuda" else m.float()).to(dev)


def _load_matte(dev: str):
    from transformers import AutoModelForImageSegmentation
    repo, rev, _ = REPOS["matte"]
    return _place(AutoModelForImageSegmentation.from_pretrained(repo, revision=rev, trust_remote_code=True), dev)


def _load_toon(dev: str):
    """ToonOut ships only weights: build the BiRefNet network from its (pinned) code, then load them."""
    import torch
    from huggingface_hub import hf_hub_download, snapshot_download
    from transformers import AutoConfig, AutoModelForImageSegmentation
    code_repo, code_rev, _ = REPOS["toon_code"]
    code = snapshot_download(code_repo, revision=code_rev, allow_patterns=["*.py", "config.json"])
    cfg = AutoConfig.from_pretrained(code, trust_remote_code=True)
    m = AutoModelForImageSegmentation.from_config(cfg, trust_remote_code=True)
    repo, rev, f = REPOS["toon"]
    sd = torch.load(hf_hub_download(repo, f, revision=rev), map_location="cpu", weights_only=True)
    sd = {k.removeprefix("module.").removeprefix("_orig_mod."): v for k, v in sd.items()}
    m.load_state_dict(sd)
    return _place(m, dev)


def _load_sam(dev: str):
    from transformers import Sam2Model, Sam2Processor
    repo, rev, _ = REPOS["sam"]
    return Sam2Model.from_pretrained(repo, revision=rev).eval().to(dev), Sam2Processor.from_pretrained(repo, revision=rev)


def _load_dino(dev: str):
    from transformers import AutoModelForZeroShotObjectDetection, AutoProcessor
    repo, rev, _ = REPOS["dino"]
    return (AutoModelForZeroShotObjectDetection.from_pretrained(repo, revision=rev).eval().to(dev),
            AutoProcessor.from_pretrained(repo, revision=rev))


_LOADERS = {"matte": _load_matte, "toon": _load_toon, "sam": _load_sam, "dino": _load_dino}


def prefetch(toon: bool = True, log=print) -> None:
    """Download every cut-out model now (setup runs this)."""
    from huggingface_hub import hf_hub_download, snapshot_download
    for name in ("matte", "sam", "dino") + (("toon",) if toon else ()):
        repo, rev, f = REPOS[name]
        log(f"- {LABELS[name]} ({SIZES_GB[name]:.2f} GB)")
        if name == "toon":
            c_repo, c_rev, _ = REPOS["toon_code"]
            snapshot_download(c_repo, revision=c_rev, allow_patterns=["*.py", "config.json"])
            hf_hub_download(repo, f, revision=rev)
        elif name == "matte":
            snapshot_download(repo, revision=rev, allow_patterns=["*.py", "*.json", "model.safetensors"])
        else:
            snapshot_download(repo, revision=rev, allow_patterns=["*.json", "*.txt", "model.safetensors"])


# ----------------------------------------------------------------------------- frames
@dataclass
class Frame:
    key: str
    frame_id: str                    # "23a"
    stem: str                        # "s023a": base of the saved file names
    rgb: np.ndarray                  # H x W x 3 uint8, full resolution when the video is there
    source: str                      # "video" or "frame" (the 768 px AI frame, when the video moved)
    emb: object = None               # SAM's view of the image, computed once per frame
    people: list | None = None
    mattes: dict = field(default_factory=dict)
    looks: str = ""                  # "toon" or "real", guessed once (for the Auto edge setting)


_FRAMES: collections.OrderedDict[str, Frame] = collections.OrderedDict()
_RESULTS: collections.OrderedDict[str, dict] = collections.OrderedDict()


def find_frame(data: dict, frame: str = "", scene: int | None = None, time_s: float | None = None) -> dict:
    """A frame of the package: by id ("23a" or "s023a"), by scene (its first AI frame, or scene + letter), or by time."""
    fps = Fraction(data["source"].get("fps_fraction") or str(data["source"]["fps"]))
    if time_s is not None:
        n = int(round(time_s * fps))
        sc = next((s for s in data["scenes"] if s["start_frame"] <= n < s["end_frame"]), data["scenes"][-1])
        first = (sc.get("frames") or [{}])[0]
        return {"id": f"{sc['n']}@{n}", "frame": n, "t": round(n / float(fps), 3), "stem": f"s{sc['n']:03d}_f{n}",
                "file": first.get("file")}
    fid = (frame or "").strip().lower()
    fid = fid[1:] if fid.startswith("s") else fid
    fid = fid.lstrip("0") or ("0" if fid else "")
    if scene is not None and fid.isalpha():                       # --scene 23 --frame b
        fid, scene = f"{scene}{fid}", None
    if fid.isdigit() and scene is None:                           # "23": the first frame of scene 23
        scene, fid = int(fid), ""
    for sc in data["scenes"]:
        if scene is not None and sc["n"] != scene:
            continue
        frames = sc.get("frames") or []
        for f in frames:
            if not fid or f["id"].lower() == fid or (len(frames) == 1 and fid == f"{sc['n']}a"):
                return {**f, "stem": Path(f["file"]).stem}
    what = f"frame {frame}" if frame else f"scene {scene}"
    raise CutError(f"There is no {what} in this video.")


def load_frame(folder: Path, frame: str = "", scene: int | None = None, time_s: float | None = None) -> Frame:
    from PIL import Image
    data = read_json(folder / "scenes.json")
    if not data:
        raise CutError(f"No scenes.json in {folder}.")
    fr = find_frame(data, frame, scene, time_s)
    key = f"{folder}|{fr['frame']}"
    if key in _FRAMES:
        _FRAMES.move_to_end(key)
        return _FRAMES[key]
    src = Path(data["source"]["path"])
    fps = Fraction(data["source"].get("fps_fraction") or str(data["source"]["fps"]))
    if src.exists():
        _status("Reading the frame from the video")
        t = max(0.0, (fr["frame"] - 0.4) / float(fps))          # the first frame at or after t is exactly this one
        png = run([tool("ffmpeg"), "-v", "error", "-ss", f"{t:.4f}", "-i", str(src), "-frames:v", "1", "-an", "-sn",
                   "-f", "image2pipe", "-c:v", "png", "-"])
        rgb = np.array(Image.open(io.BytesIO(png)).convert("RGB"))
        source = "video"
    elif fr.get("file") and (folder / fr["file"]).exists():
        rgb = np.array(Image.open(folder / fr["file"]).convert("RGB"))
        source = "frame"
    else:
        raise CutError("The source video was moved or deleted, and this frame has no image.")
    f = Frame(key=key, frame_id=fr["id"], stem=fr["stem"], rgb=rgb, source=source)
    _FRAMES[key] = f
    while len(_FRAMES) > 3:
        _FRAMES.popitem(last=False)
    return f


def load_image(path: Path) -> Frame:
    """Any picture on disk (command line: cut from a still)."""
    from PIL import Image
    rgb = np.array(Image.open(path).convert("RGB"))
    return Frame(key=f"img|{path}", frame_id=path.stem, stem=path.stem, rgb=rgb, source="image")


# ----------------------------------------------------------------------------- the steps
def _torch_dev():
    """Call after MODELS.get(): the device the models just loaded on."""
    import torch
    return torch, MODELS.device


def _matte(style: str, rgb: np.ndarray) -> np.ndarray:
    """Soft alpha (0..1) for the subject of this picture."""
    import cv2
    model = MODELS.get("toon" if style == "toon" else "matte")
    torch, dev = _torch_dev()
    h, w = rgb.shape[:2]
    if style == "toon":
        tw = th = 1024                                    # ToonOut was trained on 1024 x 1024
    else:                                                 # the dynamic model takes any shape: keep the aspect
        budget = 1_050_000 if dev == "cuda" else 800_000
        s = min(3.0, math.sqrt(budget / (w * h)))
        tw, th = (max(256, int(round(v * s / 32)) * 32) for v in (w, h))
    x = cv2.resize(rgb, (tw, th), interpolation=cv2.INTER_AREA if tw * th < w * h else cv2.INTER_CUBIC)
    x = (x.astype(np.float32) / 255.0 - MEAN) / STD
    t = torch.from_numpy(x.transpose(2, 0, 1).copy())[None].to(dev, torch.float16 if dev == "cuda" else torch.float32)
    with torch.inference_mode():
        pred = model(t)[-1].sigmoid()[0, 0].float().cpu().numpy()
    return np.clip(cv2.resize(pred, (w, h), interpolation=cv2.INTER_LINEAR), 0.0, 1.0)


def guess_style(frame: Frame) -> str:
    """Drawn animation or real footage? Drawings are mostly perfectly flat colour, and where they are not, the change
    is a crisp line; footage (and 3D renders) has fine texture everywhere. Measured on the ToonOut anime test images
    (also after H.264 compression) against frames of AI-generated live-action ads: the rule below told every one of
    them apart. Used only for the Auto edge setting; the user can always pick."""
    import cv2
    if not frame.looks:
        h, w = frame.rgb.shape[:2]
        s = 512 / max(h, w)
        small = cv2.resize(frame.rgb, (max(1, int(w * s)), max(1, int(h * s))), interpolation=cv2.INTER_AREA)
        g = cv2.cvtColor(small, cv2.COLOR_RGB2GRAY).astype(np.float32)
        mu = cv2.blur(g, (3, 3))
        sd = np.sqrt(np.maximum(cv2.blur(g * g, (3, 3)) - mu * mu, 0))
        flat = float((sd < 1.0).mean())
        texture = float(np.median(sd[sd >= 1.0])) if (sd >= 1.0).any() else 0.0
        frame.looks = "toon" if flat > 0.35 and texture > 7 else "real"
    return frame.looks


def _detect(frame: Frame, text: str, box_threshold: float = 0.3, text_threshold: float = 0.25) -> list[dict]:
    """Boxes for the words, as fractions of the frame, best first."""
    from PIL import Image
    model, proc = MODELS.get("dino")
    torch, dev = _torch_dev()
    h, w = frame.rgb.shape[:2]
    text = text.strip().lower()
    if not text.endswith("."):
        text += "."
    inputs = proc(images=Image.fromarray(frame.rgb), text=text, return_tensors="pt").to(dev)
    with torch.inference_mode():
        out = model(**inputs)
    res = proc.post_process_grounded_object_detection(out, inputs["input_ids"], threshold=box_threshold,
                                                      text_threshold=text_threshold, target_sizes=[(h, w)])[0]
    labels = res.get("text_labels", res.get("labels"))
    found = []
    for b, s, lab in zip(res["boxes"].tolist(), res["scores"].tolist(), labels):
        x0, y0, x1, y1 = max(0, b[0]) / w, max(0, b[1]) / h, min(w, b[2]) / w, min(h, b[3]) / h
        if (x1 - x0) * (y1 - y0) < 0.0004:
            continue
        found.append({"box": [round(x0, 4), round(y0, 4), round(x1, 4), round(y1, 4)], "score": round(float(s), 3),
                      "label": str(lab).strip() or "object"})
    found.sort(key=lambda d: -d["score"])
    keep: list[dict] = []                                 # one box per thing: drop near-duplicates
    for d in found:
        if all(_iou_box(d["box"], k["box"]) < 0.7 for k in keep):
            keep.append(d)
    return keep[:12]


def _iou_box(a, b) -> float:
    ix = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    inter = ix * iy
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / union if union > 0 else 0.0


def people(frame: Frame) -> list[dict]:
    """The characters in the frame, numbered left to right. Left out: tiny figures (photos on a wall, posters) and
    boxes around a whole group (they would select one person of the group at random)."""
    if frame.people is None:
        _status("Finding the characters")
        found = [d for d in _detect(frame, PEOPLE_PROMPT) if _area(d["box"]) >= 0.015]

        def inside(a, b):                       # share of box a that lies inside box b
            ix = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
            iy = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
            return ix * iy / max(1e-9, _area(a))
        groups = [d for d in found if any(o is not d and inside(o["box"], d["box"]) > 0.75 and
                                          _area(o["box"]) > 0.25 * _area(d["box"]) for o in found)]
        frame.people = sorted((d for d in found if d not in groups), key=lambda d: d["box"][0])
        for i, d in enumerate(frame.people, 1):
            d["n"] = i
    return frame.people


def _area(b) -> float:
    return max(0.0, b[2] - b[0]) * max(0.0, b[3] - b[1])


def _sam(frame: Frame, points: list, box: list | None, multimask: bool) -> tuple[np.ndarray, np.ndarray]:
    """SAM 2.1 outlines: masks (k, H, W) bool and their quality scores."""
    from PIL import Image
    model, proc = MODELS.get("sam")
    torch, dev = _torch_dev()
    h, w = frame.rgb.shape[:2]
    img = Image.fromarray(frame.rgb)
    if frame.emb is None:
        _status("Looking at the frame (SAM 2.1)")
        px = proc(images=img, return_tensors="pt")["pixel_values"].to(dev)
        with torch.inference_mode():
            frame.emb = model.get_image_embeddings(px)
    kw = {}
    if points:
        kw["input_points"] = [[[[p[0] * w, p[1] * h] for p in points]]]
        kw["input_labels"] = [[[int(p[2]) for p in points]]]
    if box:
        kw["input_boxes"] = [[[box[0] * w, box[1] * h, box[2] * w, box[3] * h]]]
    inputs = proc(images=img, return_tensors="pt", **kw)
    args = {k: inputs[k].to(dev) for k in ("input_points", "input_labels", "input_boxes") if k in inputs}
    with torch.inference_mode():
        out = model(image_embeddings=frame.emb, multimask_output=multimask, **args)
    masks = proc.post_process_masks(out.pred_masks.cpu(), inputs["original_sizes"])[0][0].numpy().astype(bool)
    scores = out.iou_scores[0, 0].float().cpu().numpy()
    return masks, scores


def _pick_level(masks: np.ndarray, scores: np.ndarray, level: str) -> int:
    """SAM gives three readings of one click (a detail, a part, the whole thing): pick by size."""
    areas = masks.reshape(len(masks), -1).sum(1)
    if level in ("small", "medium"):              # the user asked for a part: offer every reading, smallest first
        ok = [i for i in np.argsort(areas) if areas[i] > 0]
    else:                                          # the whole thing: the biggest reading SAM is confident about
        ok = [i for i in np.argsort(areas) if scores[i] >= 0.6 * scores.max() and areas[i] > 0]
    if not ok:
        return int(np.argmax(scores))
    return int({"small": ok[0], "medium": ok[(len(ok) - 1) // 2]}.get(level, ok[-1]))


def _clean(mask: np.ndarray) -> np.ndarray:
    """Drop specks far smaller than the main shape."""
    import cv2
    n, lab, stats, _ = cv2.connectedComponentsWithStats(mask.astype(np.uint8), connectivity=8)
    if n <= 2:
        return mask
    areas = stats[1:, cv2.CC_STAT_AREA]
    keep = np.zeros(n, bool)
    keep[1:] = areas >= max(0.02 * areas.max(), 0.0002 * mask.size)
    return keep[lab]


def _drop_specks(alpha: np.ndarray) -> np.ndarray:
    """Remove small separate blobs (with their soft rims) that are not part of the subject."""
    import cv2
    solid = alpha > 0.5
    kept = _clean(solid)
    gone = solid & ~kept
    if not gone.any():
        return alpha.copy()
    gone = cv2.dilate(gone.astype(np.uint8), np.ones((9, 9), np.uint8)) > 0
    out = alpha.copy()
    out[gone & ~(cv2.dilate(kept.astype(np.uint8), np.ones((5, 5), np.uint8)) > 0)] = 0
    return out


def _others(frame: Frame, mask: np.ndarray, ppl, used_box, removes, a: np.ndarray, crop: tuple, r: int):
    """Things next to the selection that must stay out. The edge model sees every subject in the area, so without
    this a neighbour touching the selected character would bleed in along the edge. Asked of SAM: the other
    characters found in the frame, whatever the user right-clicked, and any solid shape the edge model kept that
    lies beyond the selection's edge (unless SAM says it belongs to the selection, like a long ponytail)."""
    import cv2
    H, W = mask.shape
    cx0, cy0, cx1, cy1 = crop
    area = (cx0 / W, cy0 / H, cx1 / W, cy1 / H)
    asks = [("box", p["box"]) for p in ppl if not (used_box and _iou_box(p["box"], used_box) > 0.8)
            and _iou_box(p["box"], area) > 0]
    asks += [("point", q) for q in removes]
    m = mask[cy0:cy1, cx0:cx1].astype(np.uint8)
    beyond = (a > 0.5) & (cv2.dilate(m, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (4 * r + 1, 4 * r + 1))) == 0)
    n, lab, stats, _ = cv2.connectedComponentsWithStats(beyond.astype(np.uint8), connectivity=8)
    for i in sorted(range(1, n), key=lambda i: -stats[i, cv2.CC_STAT_AREA])[:3]:
        if stats[i, cv2.CC_STAT_AREA] < 0.005 * max(1, m.sum()):
            break
        dist = cv2.distanceTransform((lab == i).astype(np.uint8), cv2.DIST_L2, 5)
        yy, xx = np.unravel_index(int(np.argmax(dist)), dist.shape)
        asks.append(("auto", [(cx0 + xx + 0.5) / W, (cy0 + yy + 0.5) / H]))
    out = np.zeros_like(mask)
    sel = max(1, int(mask.sum()))
    for kind, v in asks[:8]:
        if kind == "box":
            ms, sc = _sam(frame, [], v, False)
            o = ms[int(np.argmax(sc))]
        else:
            ms, sc = _sam(frame, [[v[0], v[1], 1]], None, True)
            o = ms[_pick_level(ms, sc, "auto")]
        inter = int((o & mask).sum())
        if kind == "auto" and inter > 0.3 * sel:            # part of the selection after all (hair, a held prop)
            continue
        if inter > 0.5 * max(1, int(o.sum())):              # mostly the selected character itself
            continue
        out |= o
    out &= ~mask
    return out if out.any() else None


def _outline(mask: np.ndarray) -> np.ndarray:
    """SAM's own edge, softened by a pixel (for parts of a character, where the edge runs through the character)."""
    import cv2
    return np.clip(cv2.GaussianBlur(mask.astype(np.float32), (0, 0), 1.0), 0, 1)


def _refine(frame: Frame, mask: np.ndarray, style: str, ppl=(), used_box=None, removes=()) -> tuple[np.ndarray, str]:
    """SAM's outline decides WHAT; the matting model draws the EDGE (hair, fur, blur) along that outline."""
    import cv2
    H, W = mask.shape
    ys, xs = np.nonzero(mask)
    x0, x1, y0, y1 = xs.min(), xs.max() + 1, ys.min(), ys.max() + 1
    pad = int(max(16, 0.12 * max(x1 - x0, y1 - y0)))
    cx0, cy0, cx1, cy1 = max(0, x0 - pad), max(0, y0 - pad), min(W, x1 + pad), min(H, y1 + pad)
    m = mask[cy0:cy1, cx0:cx1].astype(np.uint8)
    _status("Drawing the edges")
    a = _matte(style, frame.rgb[cy0:cy1, cx0:cx1])
    recall = np.logical_and(a > 0.5, m > 0).sum() / max(1, m.sum())     # how much of the selection the edge model keeps
    r = max(3, int(round(0.02 * math.hypot(x1 - x0, y1 - y0))))
    k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * r + 1, 2 * r + 1))
    note = ""
    if recall < 0.6:         # the edge model does not see this as a subject: keep SAM's outline, lightly softened
        out = cv2.GaussianBlur(m.astype(np.float32), (0, 0), 1.0)
        note = "Edges follow the outline only: the edge model did not see this as a subject."
    else:
        gate = cv2.GaussianBlur(cv2.dilate(m, k).astype(np.float32), (0, 0), r / 2)
        keep = a * gate
        _status("Keeping the neighbours out")
        others = _others(frame, mask, ppl, used_box, removes, a, (cx0, cy0, cx1, cy1), r)
        if others is not None:
            o = others[cy0:cy1, cx0:cx1].astype(np.uint8)
            keep *= 1.0 - cv2.GaussianBlur(cv2.dilate(o, np.ones((3, 3), np.uint8)).astype(np.float32), (0, 0), 1.5)
        out = np.maximum(keep, cv2.erode(m, k).astype(np.float32))
    alpha = np.zeros((H, W), np.float32)
    alpha[cy0:cy1, cx0:cx1] = np.clip(out, 0, 1)
    return alpha, note


def _point_mask(frame: Frame, p) -> np.ndarray:
    """The whole thing under one click (SAM's biggest confident reading)."""
    ms, sc = _sam(frame, [[p[0], p[1], 1]], None, True)
    return _clean(ms[_pick_level(ms, sc, "auto")])


def _foreground(rgb: np.ndarray, alpha: np.ndarray) -> np.ndarray:
    """Clean the colour of see-through edge pixels (blur-fusion foreground estimation, Forte & Pitie 2021): hair
    edges keep the hair colour instead of the old background's."""
    import cv2
    img = rgb.astype(np.float32) / 255.0
    a = alpha[:, :, None]

    def est(F, B, r):
        ba = cv2.blur(alpha, (r, r))[:, :, None]
        bF = cv2.blur(F * a, (r, r)) / (ba + 1e-5)
        bB = cv2.blur(B * (1 - a), (r, r)) / ((1 - ba) + 1e-5)
        return np.clip(bF + a * (img - a * bF - (1 - a) * bB), 0, 1), bB

    F, bB = est(img, img, 90)
    F, _ = est(F, bB, 6)
    return (F * 255 + 0.5).astype(np.uint8)


# ----------------------------------------------------------------------------- one cut
@dataclass
class Prompt:
    points: list = field(default_factory=list)       # [[x, y, 1 keep / 0 remove]], fractions of the frame
    box: list | None = None                          # [x0, y0, x1, y1], fractions
    text: str = ""
    pick: int | None = None                          # number of a found character (1-based)
    level: str = "auto"                              # one click: "auto" (whole character), "medium", "small"
    base: str = ""                                   # "subject": clicks add to / take from the main subject

    @staticmethod
    def from_dict(d: dict) -> "Prompt":
        pts = [[float(p[0]), float(p[1]), int(p[2]) if len(p) > 2 else 1] for p in d.get("points") or []][:12]
        box = [float(v) for v in d["box"]] if d.get("box") else None
        pick = d.get("pick")
        return Prompt(points=pts, box=box, text=str(d.get("text") or "")[:200], pick=int(pick) if pick else None,
                      level=str(d.get("level") or "auto"), base=str(d.get("base") or ""))


def cut(frame: Frame, prompt: Prompt, style: str = "auto", find_people: bool = True) -> dict:
    """Run one cut. Returns what the app shows; the picture itself stays in memory under the returned token."""
    import torch
    with MODELS.lock:
        t0 = time.time()
        try:
            res = _cut(frame, prompt, style, find_people)
        except (torch.cuda.OutOfMemoryError, RuntimeError) as e:
            if MODELS.device != "cuda" or "out of memory" not in str(e).lower():
                raise
            # an analysis (or another app) holds the GPU memory: finish this cut on the CPU, and stay there a while
            MODELS.unload()
            MODELS.cpu_until = time.time() + 180
            res = _cut(frame, prompt, style, find_people)
            res["note"] = (res.get("note") + " " if res.get("note") else "") + \
                "The GPU memory was full (is an analysis running?), so this cut ran on the CPU."
        finally:
            _status("")
            _free()
        res["secs"] = round(time.time() - t0, 2)
        res["device"] = MODELS.device
        if MODELS.device == "cpu" and GPU_IN_USE() and not res.get("note"):
            import torch
            if torch.cuda.is_available():
                res["note"] = "An analysis is using the GPU, so this cut ran on the CPU (slower) to leave it the memory."
        return res


def _cut(frame: Frame, prompt: Prompt, style: str, find_people: bool) -> dict:
    auto = style not in ("toon", "real")
    style = guess_style(frame) if auto else style
    found: list[dict] = []
    ppl = people(frame) if find_people or prompt.pick else (frame.people or [])
    box = prompt.box
    if prompt.pick:
        hit = next((p for p in ppl if p["n"] == prompt.pick), None)
        if not hit:
            raise CutError(f"There is no character {prompt.pick} in this frame (found {len(ppl)}).")
        box = hit["box"]
    if prompt.text.strip():
        _status(f'Looking for "{prompt.text.strip()}"')
        found = _detect(frame, prompt.text)
        if not found:
            raise CutError(f'Nothing that looks like "{prompt.text.strip()}" was found in this frame.')
        box = found[0]["box"]
    keep = [p for p in prompt.points if p[2]]
    drop = [p for p in prompt.points if not p[2]]
    note, mode = "", "subject"
    if prompt.base == "subject" or (not box and not keep):
        import cv2
        if style not in frame.mattes:
            _status("Finding the main subject")
            frame.mattes[style] = _matte(style, frame.rgb)
        alpha = _drop_specks(frame.mattes[style])
        for p in keep[:6]:                              # Shift+click: add something the main subject left out
            mk = _point_mask(frame, p)
            if mk.sum() >= 25:
                alpha = np.maximum(alpha, _refine(frame, mk, style)[0])
        if drop:                                        # right-click: take something out
            rm = np.zeros(alpha.shape, np.uint8)
            for p in drop[:6]:
                rm |= _point_mask(frame, p).astype(np.uint8)
            alpha *= 1.0 - cv2.GaussianBlur(cv2.dilate(rm, np.ones((5, 5), np.uint8)).astype(np.float32), (0, 0), 1.5)
    else:
        mode = "select"
        pts = prompt.points
        if not box and len(pts) == 1 and keep and prompt.level == "auto":
            # one click on a character: use the character's box too, so the whole character is selected
            inside = [p for p in ppl if p["box"][0] <= keep[0][0] <= p["box"][2] and p["box"][1] <= keep[0][1] <= p["box"][3]]
            if inside:
                box = min(inside, key=lambda p: _area(p["box"]))["box"]
        multimask = box is None and len(pts) == 1
        masks, scores = _sam(frame, pts, box, multimask)
        i = _pick_level(masks, scores, prompt.level) if multimask else int(np.argmax(scores))
        mask = _clean(masks[i])
        if mask.sum() < 25:
            raise CutError("Nothing could be outlined there. Click on the character itself, or draw a box around it.")
        if keep and not box and not mask[min(mask.shape[0] - 1, int(keep[0][1] * mask.shape[0])),
                                         min(mask.shape[1] - 1, int(keep[0][0] * mask.shape[1]))]:
            note = "The outline does not cover the spot you clicked; try clicking nearer the middle of the character."
        if multimask and prompt.level in ("medium", "small"):
            alpha = _outline(mask)          # a part: its edge runs through the character, where matting cannot help
        else:
            alpha, n2 = _refine(frame, mask, style, ppl, box, drop)
            note = note or n2
    if (alpha > 0.03).sum() < 25:
        raise CutError("No subject was found in this frame. Click on the character instead.")
    _status("Cleaning the edge colours")
    rgba = np.dstack([_foreground(frame.rgb, alpha), (alpha * 255 + 0.5).astype(np.uint8)])
    ys, xs = np.nonzero(alpha > 0.03)
    H, W = alpha.shape
    pad = int(0.02 * max(H, W))
    bbox = [max(0, xs.min() - pad), max(0, ys.min() - pad), min(W, xs.max() + 1 + pad), min(H, ys.max() + 1 + pad)]
    token = uuid.uuid4().hex[:12]
    _RESULTS[token] = {"rgba": rgba, "bbox": bbox, "stem": frame.stem, "style": style, "mode": mode}
    while len(_RESULTS) > 8:
        _RESULTS.popitem(last=False)
    return {"token": token, "mode": mode, "style": style, "auto_style": auto, "size": [W, H], "source": frame.source,
            "bbox": [round(bbox[0] / W, 4), round(bbox[1] / H, 4), round(bbox[2] / W, 4), round(bbox[3] / H, 4)],
            "box": box, "people": ppl, "found": found, "note": note, "frame": frame.frame_id}


# ----------------------------------------------------------------------------- pictures out
def result(token: str) -> dict:
    r = _RESULTS.get(token)
    if not r:
        raise CutError("That cut-out has expired; make it again.")
    return r


def render(token: str, bg: str = "transparent", canvas: str = "crop", max_side: int = 0, fast: bool = False):
    """The cut-out as a PIL image: cropped to the character (or the whole frame), on transparency or a colour."""
    from PIL import Image
    r = result(token)
    rgba = r["rgba"]
    if canvas == "crop":
        x0, y0, x1, y1 = r["bbox"]
        rgba = rgba[y0:y1, x0:x1]
    im = Image.fromarray(rgba, "RGBA")
    if max_side and max(im.size) > max_side:
        s = max_side / max(im.size)
        im = im.resize((max(1, int(im.width * s)), max(1, int(im.height * s))),
                       Image.BILINEAR if fast else Image.LANCZOS)
    if bg in BACKGROUNDS:
        base = Image.new("RGB", im.size, BACKGROUNDS[bg])
        base.paste(im, mask=im.getchannel("A"))
        im = base
    return im


def png_bytes(token: str, bg: str = "transparent", canvas: str = "crop", max_side: int = 0, fast: bool = False) -> bytes:
    buf = io.BytesIO()
    render(token, bg, canvas, max_side, fast).save(buf, "PNG", compress_level=1 if fast else 6)
    return buf.getvalue()


def save(folder: Path, token: str, bg: str = "transparent", canvas: str = "crop") -> Path:
    """Write the cut-out into the package's cutouts folder: s023a_cut1.png, s023a_cut2_white.png ..."""
    r = result(token)
    out = folder / "cutouts"
    out.mkdir(parents=True, exist_ok=True)
    stem = r["stem"]
    if "n" not in r:                     # one number per cut: its white or green versions share it
        r["n"] = 1 + max([int(p.stem.split("_cut", 1)[1].split("_")[0]) for p in out.glob(f"{stem}_cut*.png")
                          if p.stem.split("_cut", 1)[1].split("_")[0].isdigit()] or [0])
    n = r["n"]
    suffix = "" if bg == "transparent" else f"_{bg}"
    suffix += "_frame" if canvas == "frame" else ""
    path = out / f"{stem}_cut{n}{suffix}.png"
    render(token, bg, canvas).save(path, "PNG", compress_level=6)
    return path


def people_sheet(frame: Frame, path: Path) -> Path:
    """The frame with every found character boxed and numbered (for agents choosing --pick N)."""
    from PIL import Image, ImageDraw
    from .frames import _font
    im = Image.fromarray(frame.rgb)
    s = min(1.0, 1280 / max(im.size))
    im = im.resize((int(im.width * s), int(im.height * s)), Image.LANCZOS)
    d = ImageDraw.Draw(im)
    font = _font(max(18, im.width // 30))
    for p in people(frame):
        x0, y0, x1, y1 = (v * (im.width if i % 2 == 0 else im.height) for i, v in enumerate(p["box"]))
        d.rectangle([x0, y0, x1, y1], outline=(255, 214, 0), width=max(3, im.width // 300))
        d.rectangle([x0, y0, x0 + font.size * 1.6, y0 + font.size * 1.3], fill=(255, 214, 0))
        d.text((x0 + 5, y0 + 2), str(p["n"]), fill=(0, 0, 0), font=font)
    path.parent.mkdir(parents=True, exist_ok=True)
    im.save(path, quality=88)
    return path
