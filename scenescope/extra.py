"""Extra frames of one scene on request (for an agent that needs to look closer)."""
from __future__ import annotations

from pathlib import Path

from .util import probe, read_json, run, tool, clock, frames_expr


def extra_frames(folder: Path, scene_n: int, count: int = 6, size: int = 1024) -> dict:
    from PIL import Image, ImageDraw
    from .frames import _font, SHEET_MAX_PX
    data = read_json(folder / "scenes.json")
    sc = next((s for s in data["scenes"] if s["n"] == scene_n), None)
    if sc is None:
        raise SystemExit(f"No scene {scene_n} (there are {len(data['scenes'])}).")
    video = Path(data["source"]["path"])
    if not video.exists():
        raise SystemExit(f"The source video moved or was deleted: {video}")
    info = probe(video)
    info.frames = data["source"]["frames"]
    a, b = sc["start_frame"], sc["end_frame"] - 1
    if sc.get("span"):
        a = max(a, sc["span"][1] + 1)
    count = max(1, min(count, b - a + 1, 24))
    picks = sorted({int(round(a + (b - a) * (k + 0.5) / count)) for k in range(count)})
    long = min(size, max(info.width, info.height))
    w, h = (long, int(round(long * info.height / info.width))) if info.width >= info.height else \
        (int(round(long * info.width / info.height)), long)
    out = folder / "frames" / "extra"
    out.mkdir(parents=True, exist_ok=True)
    for old in out.glob(f"s{scene_n:03d}_x*.jpg"):
        old.unlink(missing_ok=True)
    expr = frames_expr(picks)
    run([tool("ffmpeg"), "-v", "error", "-y", "-i", str(video), "-an", "-sn", "-vf",
         f"fps={info.fps},select='{expr}',scale={w}:{h}:flags=lanczos", "-fps_mode", "passthrough", "-q:v", "2",
         str(out / f"s{scene_n:03d}_x%02d.jpg")])
    files = sorted(out.glob(f"s{scene_n:03d}_x*.jpg"))
    frames = [{"file": str(f.relative_to(folder)).replace("\\", "/"), "frame": p, "t": round(p / float(info.fps), 3)}
              for f, p in zip(files, picks)]
    # one strip image with every frame, labelled, under ~1.1 MP
    n = len(files)
    scale = (SHEET_MAX_PX / (n * w * (h + 26))) ** 0.5
    tw, th = max(60, int(w * min(1.0, scale))), max(60, int(h * min(1.0, scale)))
    strip = Image.new("RGB", (n * (tw + 3) + 3, th + 26 + 6), (18, 18, 20))
    d = ImageDraw.Draw(strip)
    font = _font(16)
    for k, (f, fr) in enumerate(zip(files, frames)):
        x = 3 + k * (tw + 3)
        with Image.open(f) as im:
            strip.paste(im.convert("RGB").resize((tw, th), Image.LANCZOS), (x, 29))
        d.text((x + 4, 6), f"#{scene_n}.{k + 1} {clock(fr['t'], 2)}", font=font, fill=(255, 255, 255))
    strip_name = out / f"s{scene_n:03d}_strip.jpg"
    strip.save(strip_name, quality=88)
    return {"scene": scene_n, "frames": frames, "strip": str(strip_name.relative_to(folder)).replace("\\", "/")}


def _scene_list(spec: str, n_max: int) -> list[int]:
    out: list[int] = []
    for part in spec.replace(" ", "").split(","):
        if not part:
            continue
        if "-" in part:
            a, b = (int(x) for x in part.split("-", 1))
            out += list(range(min(a, b), max(a, b) + 1))
        else:
            out.append(int(part))
    return sorted({n for n in out if 1 <= n <= n_max})


def zoom_sheet(folder: Path, spec: str, max_tiles: int = 24) -> dict:
    """One labelled sheet with the AI frames of a few scenes, tiles as large as ~1.1 MP allows."""
    import math
    from PIL import Image, ImageDraw
    from .frames import _font, SHEET_MAX_PX, TYPE_RGB
    data = read_json(folder / "scenes.json")
    wanted = _scene_list(spec, len(data["scenes"]))
    if not wanted:
        raise SystemExit(f"No valid scenes in '{spec}' (scenes are 1-{len(data['scenes'])}).")
    tiles = [(sc, fr) for sc in data["scenes"] if sc["n"] in wanted for fr in sc["frames"]]
    dropped = max(0, len(tiles) - max_tiles)
    tiles = tiles[:max_tiles]
    with Image.open(folder / tiles[0][1]["file"]) as im:
        fw, fh = im.size
    aspect, lh, pad, long_max = fh / fw, 30, 4, 1560        # Claude downsizes images over ~1.15 MP or 1568 px
    best = (0.0, 0.0, 1)
    for cols in range(1, len(tiles) + 1):
        rows = math.ceil(len(tiles) / cols)
        a, b = cols * rows * aspect, cols * rows * (lh + pad)
        tw = (-b + math.sqrt(b * b + 4 * a * SHEET_MAX_PX)) / (2 * a) - pad
        tw = min(tw, fw, (long_max - pad) / cols - pad, ((long_max - pad) / rows - lh - pad) / aspect)
        shape = abs(math.log((cols * (tw + pad)) / max(1.0, rows * (tw * aspect + lh + pad)) / 1.33))
        if tw > best[0] + 2 or (abs(tw - best[0]) <= 2 and shape < best[1]):
            best = (tw, shape, cols)
    tw, cols = int(best[0]), best[2]
    tw -= tw % 2
    th = int(round(tw * aspect))
    rows = math.ceil(len(tiles) / cols)
    sheet = Image.new("RGB", (cols * (tw + pad) + pad, rows * (th + lh + pad) + pad), (18, 18, 20))
    draw = ImageDraw.Draw(sheet)
    font, small = _font(19), _font(15)
    for k, (sc, fr) in enumerate(tiles):
        r, c = divmod(k, cols)
        x, y = pad + c * (tw + pad), pad + r * (th + lh + pad)
        with Image.open(folder / fr["file"]) as im:
            sheet.paste(im.convert("RGB").resize((tw, th), Image.LANCZOS), (x, y + lh))
        draw.rectangle([x, y, x + tw - 1, y + lh - 1], fill=(0, 0, 0))
        draw.rectangle([x, y, x + 6, y + lh - 1], fill=TYPE_RGB.get(sc["kind"], (200, 200, 200)))
        draw.text((x + 12, y + 5), f"#{fr['id']}", font=font, fill=(255, 255, 255))
        draw.text((x + tw - 8, y + 7), clock(fr["t"], 2), font=small, fill=(210, 210, 210), anchor="ra")
    out = folder / "sheets" / f"zoom_{wanted[0]:03d}-{wanted[-1]:03d}.jpg"
    out.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(out, quality=90, optimize=True)
    res = {"sheet": str(out.relative_to(folder)).replace("\\", "/"), "scenes": wanted, "tiles": [fr["id"] for _, fr in tiles],
           "tile_px": [tw, th]}
    if dropped:
        res["note"] = f"{dropped} more frames did not fit; ask for fewer scenes"
    return res
