"""Audio extraction.

Three outputs, all lined up with the video's first frame (if the audio track starts late or early in
the file, silence is added or the extra is trimmed, so second 12.40 in the audio is second 12.40 in
the video):
  original : the exact audio stream copied out bit for bit (no re-encoding, no quality change)
  wav      : uncompressed PCM at the original sample rate and channels (for editors and timing work)
  mp3      : 320 kbps MP3 (small, plays everywhere)
"""
from __future__ import annotations

from pathlib import Path

import numpy as np

from .util import VideoInfo, Progress, run, tool, ToolError

CONTAINER = {
    "aac": "m4a", "alac": "m4a", "mp3": "mp3", "mp2": "mp2", "opus": "opus", "vorbis": "ogg", "flac": "flac",
    "ac3": "ac3", "eac3": "eac3", "dts": "dts", "truehd": "thd", "wmav2": "wma",
    "pcm_s16le": "wav", "pcm_s24le": "wav", "pcm_s32le": "wav", "pcm_f32le": "wav", "pcm_u8": "wav",
    "pcm_s16be": "aiff", "pcm_s24be": "aiff",
}
HIGH_RES = ("pcm_s24le", "pcm_s24be", "pcm_s32le", "pcm_f32le", "flac", "alac", "truehd")


def _sync_filter(info: VideoInfo) -> list[str]:
    offset = info.audio_start - info.video_start          # > 0: the audio starts after the first frame
    if offset > 0.0005:
        return ["-af", f"adelay={int(round(offset * 1000))}:all=1"]
    if offset < -0.0005:
        return ["-af", f"atrim=start={-offset:.6f},asetpts=PTS-STARTPTS"]
    return []


def extract(info: VideoInfo, out_dir: Path, stem: str, formats: list[str], progress: Progress) -> dict:
    """Write the requested audio files; returns {'files': {kind: name}, 'codec': ..., 'offset_s': ...}."""
    result = {"files": {}, "codec": info.audio_codec, "sample_rate": info.audio_rate, "channels": info.audio_channels,
              "offset_s": round(info.audio_start - info.video_start, 4)}
    if not info.has_audio:
        result["note"] = "This video has no audio track."
        return result
    ff, src = tool("ffmpeg"), str(info.path)
    base = [ff, "-v", "error", "-y", "-i", src, "-map", "0:a:0", "-vn", "-sn", "-dn"]
    todo = [f for f in ("original", "wav", "mp3") if f in formats]
    for i, kind in enumerate(todo):
        progress.update(i / max(1, len(todo)), f"Writing {kind}")
        if kind == "original":
            ext = CONTAINER.get(info.audio_codec, "mka")
            out = out_dir / f"{stem}_audio_original.{ext}"
            extra = ["-movflags", "+faststart"] if ext == "m4a" else []
            try:
                run(base + ["-c:a", "copy"] + extra + [str(out)])
            except ToolError:                                  # odd codec/container pair: Matroska takes anything
                out.unlink(missing_ok=True)
                out = out_dir / f"{stem}_audio_original.mka"
                run(base + ["-c:a", "copy", str(out)])
        elif kind == "wav":
            out = out_dir / f"{stem}_audio.wav"
            fmt = "pcm_s24le" if info.audio_codec in HIGH_RES else "pcm_s16le"
            run(base + _sync_filter(info) + ["-c:a", fmt, "-ar", str(info.audio_rate), str(out)])
        else:
            out = out_dir / f"{stem}_audio.mp3"
            run(base + _sync_filter(info) + ["-c:a", "libmp3lame", "-b:a", "320k", "-ar",
                                             str(info.audio_rate if info.audio_rate in (32000, 44100, 48000) else 48000), str(out)])
        result["files"][kind] = out.name
    progress.update(1.0, "Audio written")
    return result


def speech_audio(info: VideoInfo) -> np.ndarray:
    """16 kHz mono float32 samples for the speech models, aligned to the video's first frame."""
    if not info.has_audio:
        return np.zeros(0, np.float32)
    raw = run([tool("ffmpeg"), "-v", "error", "-i", str(info.path), "-map", "0:a:0", "-vn"] + _sync_filter(info)
              + ["-ac", "1", "-ar", "16000", "-f", "f32le", "pipe:"])
    return np.frombuffer(raw, np.float32).copy()
