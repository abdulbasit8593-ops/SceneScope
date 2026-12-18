"""Small shared helpers: running ffmpeg, probing videos, timecodes, atomic writes, progress reporting."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass, field
from fractions import Fraction
from pathlib import Path
from typing import Callable

import numpy as np

IS_WIN = os.name == "nt"
NO_WINDOW = 0x08000000 if IS_WIN else 0          # CREATE_NO_WINDOW: no console flashes on Windows


class ToolError(RuntimeError):
    pass


_TOOLS: dict[str, str] = {}


def console_python() -> str:
    """The python.exe next to this interpreter (child processes need real stdout pipes; pythonw has none)."""
    exe = Path(sys.executable)
    if exe.name.lower() == "pythonw.exe" and (exe.parent / "python.exe").exists():
        return str(exe.parent / "python.exe")
    return sys.executable


def tool(name: str) -> str:
    """Find ffmpeg/ffprobe: on PATH, in the app folder (ffmpeg/bin), or where winget puts it even before a re-login."""
    if name in _TOOLS:
        return _TOOLS[name]
    path = shutil.which(name)
    if not path:
        app = Path(__file__).resolve().parent.parent
        exe = name + (".exe" if IS_WIN else "")
        spots = [app / "ffmpeg" / "bin" / exe, app / "ffmpeg" / exe]
        if IS_WIN:
            local = Path(os.environ.get("LOCALAPPDATA", ""))
            spots += [local / "Microsoft" / "WinGet" / "Links" / exe]
            spots += sorted((local / "Microsoft" / "WinGet" / "Packages").glob(f"Gyan.FFmpeg*/*/bin/{exe}"), reverse=True)
        path = next((str(p) for p in spots if p.is_file()), None)
    if not path:
        raise ToolError(f"{name} was not found. Install ffmpeg (Windows: winget install Gyan.FFmpeg) and reopen SceneScope.")
    _TOOLS[name] = path
    return path


def no_stdin(cmd: list[str]) -> list[str]:
    """ffmpeg reads the keyboard from stdin while it works; never let it (on Windows that can freeze it)."""
    if cmd and Path(cmd[0]).stem.lower() == "ffmpeg" and "-nostdin" not in cmd:
        return [cmd[0], "-nostdin", *cmd[1:]]
    return cmd


def frames_expr(frames: list[int], escape: bool = True) -> str:
    """An ffmpeg expression that is true on any of these frame numbers: eq(n,7)+eq(n,34)+...

    Built as a balanced tree of sums, ((a+b)+(c+d)), not a flat chain. FFmpeg 8 refuses expressions nested more than
    100 levels deep (and reports it as "Cannot allocate memory"); a flat a+b+c+... chain nests one level per term, so
    a video with more than about 100 picked frames failed. The tree nests only about log2(terms) levels."""
    sep = "\\," if escape else ","
    terms = [f"eq(n{sep}{int(f)})" for f in frames]

    def tree(t: list[str]) -> str:
        if len(t) == 1:
            return t[0]
        mid = len(t) // 2
        return f"({tree(t[:mid])}+{tree(t[mid:])})"
    return tree(terms) if terms else "0"


def run(cmd: list[str], check: bool = True) -> bytes:
    cmd = no_stdin(cmd)
    p = subprocess.run(cmd, capture_output=True, stdin=subprocess.DEVNULL, creationflags=NO_WINDOW)
    if check and p.returncode != 0:
        err = p.stderr.decode("utf-8", "replace").strip().splitlines()
        short = [line if len(line) <= 300 else line[:300] + " ..." for line in err[-6:]]   # ffmpeg echoes whole filters
        raise ToolError(f"{Path(cmd[0]).stem} failed: " + " | ".join(short))
    return p.stdout


# ----------------------------------------------------------------------------- probing
@dataclass
class VideoInfo:
    path: Path
    fps: Fraction
    frames: int
    width: int
    height: int
    duration: float
    vcodec: str = ""
    has_audio: bool = False
    audio_codec: str = ""
    audio_rate: int = 48000
    audio_channels: int = 2
    audio_start: float = 0.0
    video_start: float = 0.0
    size_bytes: int = 0
    bitrate: int = 0
    vfr: bool = False

    @property
    def seconds(self) -> float:
        return self.frames / float(self.fps)

    @property
    def portrait(self) -> bool:
        return self.height > self.width

    def to_dict(self) -> dict:
        return dict(path=str(self.path), name=self.path.name, fps=float(self.fps), fps_fraction=f"{self.fps.numerator}/{self.fps.denominator}",
                    frames=self.frames, width=self.width, height=self.height, duration=round(self.seconds, 3),
                    vcodec=self.vcodec, has_audio=self.has_audio, audio_codec=self.audio_codec, audio_rate=self.audio_rate,
                    audio_channels=self.audio_channels, size_bytes=self.size_bytes, vfr=self.vfr)


def _rotation(stream: dict) -> int:
    for sd in stream.get("side_data_list", []) or []:
        if "rotation" in sd:
            try:
                return int(round(float(sd["rotation"])))
            except (TypeError, ValueError):
                pass
    try:
        return int(stream.get("tags", {}).get("rotate", 0))
    except (TypeError, ValueError):
        return 0


def probe(path: Path | str) -> VideoInfo:
    path = Path(path)
    if not path.is_file():
        raise ToolError(f"File not found: {path}")
    out = json.loads(run([tool("ffprobe"), "-v", "error", "-count_packets", "-show_entries",
                          "stream=index,codec_type,codec_name,width,height,avg_frame_rate,r_frame_rate,nb_read_packets,"
                          "sample_rate,channels,start_time,duration,side_data_list:stream_tags=rotate:"
                          "format=duration,size,bit_rate", "-of", "json", str(path)]))
    streams = out.get("streams", [])
    v = next((s for s in streams if s.get("codec_type") == "video" and s.get("codec_name") not in ("mjpeg", "png")), None)
    if v is None:
        raise ToolError("This file has no video stream.")
    a = next((s for s in streams if s.get("codec_type") == "audio"), None)
    fr = v.get("avg_frame_rate") or "0/0"
    if fr in ("0/0", "0"):
        fr = v.get("r_frame_rate") or "30/1"
    fps = Fraction(fr).limit_denominator(1001)
    if fps <= 0:
        fps = Fraction(30)
    vfr = (v.get("r_frame_rate") not in (None, "0/0") and Fraction(v["r_frame_rate"]) != Fraction(fr)
           and abs(float(Fraction(v["r_frame_rate"])) - float(fps)) > 0.01)
    w, h = int(v["width"]), int(v["height"])
    if abs(_rotation(v)) in (90, 270):                       # ffmpeg decodes upright, so report the upright size
        w, h = h, w
    fmt = out.get("format", {})
    duration = float(fmt.get("duration") or v.get("duration") or 0)
    frames = int(v.get("nb_read_packets") or 0)
    if vfr or frames <= 0:                                    # we decode at constant fps, so count it that way
        frames = int(round(duration * float(fps)))
    return VideoInfo(path=path, fps=fps, frames=frames, width=w, height=h, duration=duration, vcodec=v.get("codec_name", ""),
                     has_audio=a is not None, audio_codec=(a or {}).get("codec_name", ""),
                     audio_rate=int((a or {}).get("sample_rate") or 48000), audio_channels=int((a or {}).get("channels") or 2),
                     audio_start=float((a or {}).get("start_time") or 0), video_start=float(v.get("start_time") or 0),
                     size_bytes=int(fmt.get("size") or 0), bitrate=int(fmt.get("bit_rate") or 0), vfr=bool(vfr))


def decode(path: Path, w: int, h: int, fps: Fraction) -> np.ndarray:
    """Every frame as a (T, h, w, 3) uint8 RGB array, squashed to w x h, at a constant frame rate
    (so frame numbers line up with an editor's timeline)."""
    raw = run([tool("ffmpeg"), "-v", "error", "-i", str(path), "-vf", f"fps={fps},scale={w}:{h}",
               "-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:"])
    return np.frombuffer(raw, np.uint8).reshape(-1, h, w, 3)


# ----------------------------------------------------------------------------- time formats
def tc(frame: int, fps: Fraction) -> str:
    """Frame number -> HH:MM:SS:FF (non-drop), timeline starting at 00:00:00:00."""
    nominal = max(1, round(float(fps)))
    ff = frame % nominal
    s = frame // nominal
    return f"{s // 3600:02d}:{s // 60 % 60:02d}:{s % 60:02d}:{ff:02d}"


def clock(sec: float, digits: int = 2) -> str:
    """Seconds -> m:ss.ss, the way you'd say it out loud."""
    sec = max(0.0, round(sec, digits))          # round first so 59.96 s becomes 1:00.0, never 0:60.0
    m = int(sec // 60)
    s = sec - 60 * m
    width = 3 + digits if digits else 2
    return f"{m}:{s:0{width}.{digits}f}"


def srt_time(sec: float) -> str:
    ms = int(round(max(0.0, sec) * 1000))
    h, ms = divmod(ms, 3_600_000)
    m, ms = divmod(ms, 60_000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


# ----------------------------------------------------------------------------- files
def write_json(path: Path, data, indent: int | None = 1):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, indent=indent, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


def write_text(path: Path, text: str):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8", newline="\n")
    os.replace(tmp, path)


def read_json(path: Path, default=None):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


# ----------------------------------------------------------------------------- progress
@dataclass
class Progress:
    """Reports what the pipeline is doing. `emit` receives plain dicts (the GUI worker forwards them as
    JSON lines; the command line prints them)."""
    emit: Callable[[dict], None]
    stage_name: str = ""
    t0: float = field(default_factory=time.time)
    _last: float = 0.0
    cancelled: Callable[[], bool] = lambda: False

    def stage(self, name: str, label: str):
        self.stage_name = name
        self.t0 = time.time()
        self.emit({"type": "stage", "stage": name, "label": label})

    def update(self, frac: float, msg: str = "", force: bool = False):
        now = time.time()
        if force or now - self._last > 0.25 or frac >= 1:
            self._last = now
            self.emit({"type": "progress", "stage": self.stage_name, "pct": round(max(0.0, min(1.0, frac)), 4), "msg": msg})
        if self.cancelled():
            raise KeyboardInterrupt("cancelled")

    def done(self, msg: str = "", **extra):
        self.emit({"type": "stage_done", "stage": self.stage_name, "secs": round(time.time() - self.t0, 1), "msg": msg, **extra})

    def log(self, msg: str, level: str = "info"):
        self.emit({"type": "log", "level": level, "msg": msg})


def console_emit(ev: dict):
    t = ev.get("type")
    if t == "stage":
        print(f"\n> {ev['label']}", flush=True)
    elif t == "progress":
        bar = int(ev["pct"] * 30)
        sys.stdout.write(f"\r  [{'#' * bar}{'.' * (30 - bar)}] {ev['pct'] * 100:5.1f}%  {ev.get('msg', '')[:60]:60s}")
        sys.stdout.flush()
    elif t == "stage_done":
        print(f"\r  done in {ev['secs']}s. {ev.get('msg', '')}" + " " * 50, flush=True)
    elif t == "log":
        print(f"  {ev['level']}: {ev['msg']}", flush=True)
    elif t == "error":
        print(f"\nERROR: {ev['msg']}", flush=True)
