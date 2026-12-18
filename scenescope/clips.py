"""Small preview clips, one per scene, for the scene cards (and for agents that accept video, like Gemini).

One encoding pass for the whole video: keyframes are forced exactly on the first frame of every scene
and the segment muxer splits there, so every clip starts and ends on the scene's exact frames.
Uses the NVIDIA hardware encoder (NVENC) when it works, otherwise x264.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path

from .util import VideoInfo, Progress, run, tool, NO_WINDOW, frames_expr

_ENCODER: str | None = None


def pick_encoder() -> str:
    global _ENCODER
    if _ENCODER is None:
        _ENCODER = "libx264"
        try:
            out = run([tool("ffmpeg"), "-hide_banner", "-encoders"], check=False).decode("utf-8", "replace")
            if "h264_nvenc" in out:
                p = subprocess.run([tool("ffmpeg"), "-nostdin", "-v", "error", "-f", "lavfi", "-i", "color=c=black:s=256x256:d=0.2",
                                    "-c:v", "h264_nvenc", "-f", "null", "-"], capture_output=True, stdin=subprocess.DEVNULL,
                                   creationflags=NO_WINDOW, timeout=60)
                if p.returncode == 0:
                    _ENCODER = "h264_nvenc"
        except Exception:                                            # noqa: BLE001
            pass
    return _ENCODER


def _clip_size(info: VideoInfo, short_side: int = 540) -> tuple[int, int]:
    if info.width >= info.height:
        h = min(short_side, info.height)
        w = int(round(h * info.width / info.height))
    else:
        w = min(short_side, info.width)
        h = int(round(w * info.height / info.width))
    return w - w % 2, h - h % 2


def make_clips(info: VideoInfo, scenes: list[dict], out_dir: Path, progress: Progress) -> dict:
    clips_dir = out_dir / "clips"
    clips_dir.mkdir(parents=True, exist_ok=True)
    work = out_dir / ".clips_new"                    # encode beside the old clips; swap only when finished
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)
    cuts = [sc["start_frame"] for sc in scenes[1:]]
    w, h = _clip_size(info)
    enc = pick_encoder()
    venc = (["-c:v", "h264_nvenc", "-preset", "p4", "-rc", "vbr", "-cq", "28", "-b:v", "0", "-forced-idr", "1"]
            if enc == "h264_nvenc" else ["-c:v", "libx264", "-preset", "veryfast", "-crf", "27"])
    cmd = [tool("ffmpeg"), "-nostdin", "-v", "error", "-y", "-i", str(info.path), "-map", "0:v:0", "-map", "0:a:0?", "-sn", "-dn",
           "-vf", f"fps={info.fps},scale={w}:{h}", *venc, "-pix_fmt", "yuv420p", "-g", "60",
           "-c:a", "aac", "-b:a", "128k", "-ac", "2"]
    if cuts:
        cmd += ["-force_key_frames", "expr:" + frames_expr(cuts, escape=False),
                "-f", "segment", "-segment_frames", ",".join(str(c) for c in cuts), "-reset_timestamps", "1",
                "-segment_start_number", "1", "-segment_format", "mp4",
                "-segment_format_options", "movflags=+faststart", str(work / "scene_%03d.mp4")]
    else:
        cmd += ["-movflags", "+faststart", str(work / "scene_001.mp4")]
    cmd[1:1] = ["-progress", "pipe:1", "-nostats"]
    total = info.frames / float(info.fps)
    err_file = work / "ffmpeg_errors.txt"                    # a file, not a pipe: a full pipe would stall ffmpeg
    with open(err_file, "wb") as errf:
        p = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=errf, creationflags=NO_WINDOW,
                             text=True, encoding="utf-8", errors="replace")
        try:
            for line in p.stdout:
                m = re.match(r"out_time_(?:us|ms)=(\d+)", line.strip())
                if m:
                    progress.update(min(0.99, int(m.group(1)) / 1e6 / max(total, 0.1)), f"Encoding previews ({enc})")
            p.wait()
        except BaseException:
            p.kill()
            p.wait()
            errf.close()
            shutil.rmtree(work, ignore_errors=True)
            raise
    err = err_file.read_text(encoding="utf-8", errors="replace") if err_file.exists() else ""
    if p.returncode != 0:
        shutil.rmtree(work, ignore_errors=True)
        raise RuntimeError("preview clips failed: " + " | ".join(err.strip().splitlines()[-4:]))
    for old in clips_dir.glob("scene_*.mp4"):
        old.unlink(missing_ok=True)
    for f in work.glob("scene_*.mp4"):
        os.replace(f, clips_dir / f.name)
    shutil.rmtree(work, ignore_errors=True)
    made = sorted(clips_dir.glob("scene_*.mp4"))
    for sc in scenes:
        f = clips_dir / f"scene_{sc['n']:03d}.mp4"
        sc["clip"] = f"clips/{f.name}" if f.exists() else None
    progress.update(1.0, f"{len(made)} clips")
    return {"encoder": enc, "count": len(made), "size": [w, h]}
