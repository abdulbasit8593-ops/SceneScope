"""AI frames: the few stills per scene an AI agent needs, plus contact sheets that pack them tightly.

Why: Claude Code and similar agents cannot watch video; they read images, and every image costs tokens
and a tool call. So the PC decides which frames matter:
  - one frame for a short or static scene, up to `max_per_scene` when the picture really changes
    (a camera move, an action, a transformation), spread across the scene;
  - never a frame from inside a transition or the first frames after a cut;
  - the sharpest candidate near the typical look of each part of the scene.
Contact sheets then put ~18 labelled frames in one image of about 1.15 megapixels, which is the most
Claude reads at full detail, so the agent reads a whole video in a dozen images.
"""
from __future__ import annotations

import math
import os
import tempfile
from pathlib import Path

import numpy as np

from .util import VideoInfo, Progress, run, tool, clock, frames_expr

TYPE_RGB = {"Cut": (66, 133, 244), "Jump cut": (251, 188, 4), "Transition": (52, 168, 83), "Start": (232, 234, 237)}
SHEET_MAX_PX = 1_100_000          # Claude reads up to ~1.15 MP at full detail; padding uses the rest


def _feat(small: np.ndarray) -> np.ndarray:
    g = small.astype(np.float32).mean(axis=3)
    return g[:, ::4, ::4].reshape(len(g), -1)                      # ~40x22 grey thumbnails


def _sharp(small: np.ndarray) -> np.ndarray:
    g = small.astype(np.float32).mean(axis=3)
    lap = g[:, 1:-1, 1:-1] * 4 - g[:, :-2, 1:-1] - g[:, 2:, 1:-1] - g[:, 1:-1, :-2] - g[:, 1:-1, 2:]
    return lap.reshape(len(g), -1).var(axis=1)


def plan(scenes: list[dict], small: np.ndarray, fps: float, max_per_scene: int = 4) -> None:
    """Adds 'pick' (frame numbers for the AI) and 'rep' (the one representative frame) to every scene."""
    feats = _feat(small)
    sharp = _sharp(small)
    n_total = len(small)
    for k, sc in enumerate(scenes):
        a, b = sc["start_frame"], min(sc["end_frame"], n_total)
        lo, hi = a, b - 1
        if sc.get("span"):                                           # skip the incoming transition
            lo = max(lo, sc["span"][1] + 1)
        nxt = scenes[k + 1] if k + 1 < len(scenes) else None
        if nxt and nxt.get("span"):                                  # and the outgoing one
            hi = min(hi, nxt["span"][0] - 1)
        if hi < lo:
            lo, hi = a, b - 1
        if hi - lo >= 6:                                             # avoid the first/last frame of a cut
            lo, hi = lo + 1, hi - 1
        idx = np.arange(lo, hi + 1)
        f = feats[idx]
        drift = float(np.abs(f - f[0]).mean(axis=1).max()) if len(idx) > 1 else 0.0
        dur = len(idx) / fps
        n = 1
        if dur >= 1.5 and drift > 9:
            n = 2
        if dur >= 3.0 and drift > 15:
            n = 3
        if dur >= 5.0 and drift > 22:
            n = 4
        if dur >= 6:
            n = max(n, 2)
        if dur >= 12:
            n = max(n, 3)
        n = max(1, min(n, max_per_scene, len(idx)))
        picks = []
        for part in np.array_split(idx, n):
            pf = feats[part]
            d = np.abs(pf - pf.mean(axis=0)).mean(axis=1)
            s = sharp[part]
            score = d / (d.max() + 1e-6) - 0.35 * (s - s.min()) / (np.ptp(s) + 1e-6)
            picks.append(int(part[int(np.argmin(score))]))
        if n == 1:
            rep = picks[0]
        else:
            d = np.abs(f - f.mean(axis=0)).mean(axis=1)
            rep = int(idx[int(np.argmin(d))])
            rep = min(picks, key=lambda p: abs(p - rep))             # the representative is one of the picks
        sc["pick"], sc["rep"], sc["motion"] = picks, rep, round(drift, 1)


def _size(info: VideoInfo, long_side: int) -> tuple[int, int]:
    if info.width >= info.height:
        return long_side, max(2, int(round(long_side * info.height / info.width)))
    return max(2, int(round(long_side * info.width / info.height))), long_side


def extract(info: VideoInfo, scenes: list[dict], out_dir: Path, long_side: int, progress: Progress) -> None:
    """One decoding pass writes every picked frame; names are s012a.jpg (scene 12, first pick)."""
    from PIL import Image
    frames_dir, thumbs_dir = out_dir / "frames", out_dir / "thumbs"
    frames_dir.mkdir(parents=True, exist_ok=True)
    thumbs_dir.mkdir(parents=True, exist_ok=True)
    wanted = sorted({p for sc in scenes for p in sc["pick"]})
    w, h = _size(info, long_side)
    tmp = Path(tempfile.mkdtemp(prefix="scenescope_", dir=out_dir))
    try:
        # split into passes so the select expression never gets too long for the command line
        chunk = 400
        written: list[Path] = []
        for c0 in range(0, len(wanted), chunk):
            part = wanted[c0:c0 + chunk]
            expr = frames_expr(part)
            pattern = tmp / f"c{c0 // chunk:03d}_%05d.jpg"
            run([tool("ffmpeg"), "-v", "error", "-y", "-i", str(info.path), "-an", "-sn",
                 "-vf", f"fps={info.fps},select='{expr}',scale={w}:{h}:flags=lanczos", "-fps_mode", "passthrough",
                 "-q:v", "3", str(pattern)])
            got = sorted(tmp.glob(f"c{c0 // chunk:03d}_*.jpg"))
            if len(got) != len(part):
                raise RuntimeError(f"frame extraction returned {len(got)} of {len(part)} frames")
            written += got
            progress.update(min(1.0, (c0 + len(part)) / len(wanted)) * 0.8, f"Frames {c0 + len(part)}/{len(wanted)}")
        by_frame = dict(zip(wanted, written))
        # only now replace the previous frames, so a cancelled re-run never leaves a half-empty folder
        for old in list(frames_dir.glob("s*.jpg")) + list(thumbs_dir.glob("s*.jpg")):
            old.unlink(missing_ok=True)
        th_w, th_h = _size(info, 320)
        for sc in scenes:
            sc["frames"] = []
            for j, p in enumerate(sc["pick"]):
                fid = f"{sc['n']}{chr(97 + j) if len(sc['pick']) > 1 else ''}"
                name = f"s{sc['n']:03d}{chr(97 + j)}.jpg"
                dst = frames_dir / name
                os.replace(by_frame[p], dst)
                with Image.open(dst) as im:
                    im.convert("RGB").resize((th_w, th_h), Image.LANCZOS).save(thumbs_dir / name, quality=82, optimize=True)
                sc["frames"].append({"id": fid, "frame": p, "t": round(p / float(info.fps), 3),
                                     "file": f"frames/{name}", "thumb": f"thumbs/{name}"})
            rep_j = sc["pick"].index(sc["rep"])
            sc["poster"] = sc["frames"][rep_j]["file"]
            sc["poster_thumb"] = sc["frames"][rep_j]["thumb"]
        progress.update(1.0, f"{len(wanted)} frames")
    finally:
        for f in tmp.glob("*"):
            f.unlink(missing_ok=True)
        tmp.rmdir()


# ----------------------------------------------------------------------------- contact sheets
def _font(size: int):
    from PIL import ImageFont
    for name in ("arialbd.ttf", "segoeuib.ttf", "DejaVuSans-Bold.ttf", "LiberationSans-Bold.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


def sheet_grid(info: VideoInfo) -> tuple[int, int, int, int, int]:
    """(cols, rows, tile_w, tile_h, label_h) so a full sheet stays under ~1.15 MP."""
    label_h = 26
    aspect = info.height / info.width
    cols, rows = (6, 3) if aspect > 1.2 else (4, 4) if aspect < 0.85 else (5, 3)
    tw = int((math.sqrt((label_h * rows * cols) ** 2 + 4 * aspect * rows * cols * SHEET_MAX_PX) - label_h * rows * cols)
             / (2 * aspect * rows * cols))
    tw -= tw % 2
    return cols, rows, tw, int(round(tw * aspect)), label_h


def build_sheets(info: VideoInfo, scenes: list[dict], out_dir: Path, progress: Progress) -> list[dict]:
    """Every AI frame, in order, on labelled sheets. A scene's frames stay on one sheet."""
    from PIL import Image, ImageDraw
    sheets_dir = out_dir / "sheets"
    sheets_dir.mkdir(parents=True, exist_ok=True)
    for old in sheets_dir.glob("sheet_*.jpg"):
        old.unlink(missing_ok=True)
    cols, rows, tw, th, lh = sheet_grid(info)
    per = cols * rows
    groups, cur = [], []
    for sc in scenes:
        if len(cur) + len(sc["frames"]) > per and cur:
            groups.append(cur)
            cur = []
        cur += [(sc, fr) for fr in sc["frames"]]
    if cur:
        groups.append(cur)
    font = _font(17)
    small_font = _font(13)
    pad = 3
    out = []
    for gi, tiles in enumerate(groups):
        sheet = Image.new("RGB", (cols * (tw + pad) + pad, rows * (th + lh + pad) + pad), (18, 18, 20))
        draw = ImageDraw.Draw(sheet)
        for k, (sc, fr) in enumerate(tiles):
            r, c = divmod(k, cols)
            x, y = pad + c * (tw + pad), pad + r * (th + lh + pad)
            with Image.open(out_dir / fr["file"]) as im:
                sheet.paste(im.convert("RGB").resize((tw, th), Image.LANCZOS), (x, y + lh))
            col = TYPE_RGB.get(sc["kind"], (200, 200, 200))
            draw.rectangle([x, y, x + tw - 1, y + lh - 1], fill=(0, 0, 0))
            draw.rectangle([x, y, x + 5, y + lh - 1], fill=col)
            draw.text((x + 10, y + 4), f"#{fr['id']}", font=font, fill=(255, 255, 255))
            draw.text((x + tw - 6, y + 6), clock(fr["t"], 1), font=small_font, fill=(210, 210, 210), anchor="ra")
        name = f"sheet_{gi + 1:02d}.jpg"
        sheet.save(sheets_dir / name, quality=88, optimize=True)
        first, last = tiles[0][0]["n"], tiles[-1][0]["n"]
        out.append({"file": f"sheets/{name}", "scenes": [first, last], "frames": len(tiles)})
        for sc, fr in tiles:
            fr["sheet"] = gi + 1
        progress.update((gi + 1) / len(groups), f"Sheet {gi + 1}/{len(groups)}")
    return out


def build_overview(info: VideoInfo, scenes: list[dict], out_dir: Path) -> str:
    """A human overview: one small tile per scene, ten per row, border coloured by how the scene starts."""
    from PIL import Image, ImageDraw
    tw = 150
    th = int(round(tw * info.height / info.width))
    lh, b, cols = 36, 4, 10
    rows = math.ceil(len(scenes) / cols)
    img = Image.new("RGB", (cols * (tw + 2 * b), rows * (th + 2 * b + lh)), (20, 20, 22))
    d = ImageDraw.Draw(img)
    f1, f2 = _font(14), _font(12)
    for k, sc in enumerate(scenes):
        r, c = divmod(k, cols)
        x, y = c * (tw + 2 * b), r * (th + 2 * b + lh)
        col = TYPE_RGB.get(sc["kind"], (200, 200, 200))
        d.text((x + 4, y + 3), f"{sc['n']}  {clock(sc['start'])}", font=f1, fill=(255, 255, 255))
        d.text((x + 4, y + 20), sc["label"][:22], font=f2, fill=col)
        d.rectangle([x, y + lh, x + tw + 2 * b - 1, y + lh + th + 2 * b - 1], fill=col)
        with Image.open(out_dir / sc["poster_thumb"]) as im:
            img.paste(im.convert("RGB").resize((tw, th), Image.LANCZOS), (x + b, y + lh + b))
    img.save(out_dir / "overview.jpg", quality=85, optimize=True)
    return "overview.jpg"
