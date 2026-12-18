"""Runs every step for one video and writes the package. Used by the app's worker and by the CLI."""
from __future__ import annotations

import datetime as dt
import gc
import hashlib
import traceback
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Callable

from . import audio, captions, clips, cuts, frames, library, package, timeline
from .config import LIBRARY_OUT_DIR
from .util import Progress, VideoInfo, probe, read_json, write_json

ALL_STEPS = ["cuts", "frames", "audio", "transcribe", "sheets", "timeline", "clips"]


@dataclass
class Options:
    output: str = "next_to_video"          # or "library"
    out_dir: str | None = None
    transcribe: bool = True
    language: str = "en"
    precise_timing: bool = True
    aligner: str = "mms"                    # "mms" (most accurate, many languages) or "w2v" (wav2vec2, English only)
    audio_formats: list[str] = field(default_factory=lambda: ["original", "wav"])
    frame_size: int = 768
    max_frames_per_scene: int = 4
    clips: bool = True
    timeline: bool = True
    jump_cuts: bool = True
    device: str = "auto"
    steps: list[str] | None = None         # None = everything; a subset re-runs only those steps

    @staticmethod
    def from_dict(d: dict) -> "Options":
        keys = Options.__dataclass_fields__.keys()
        return Options(**{k: v for k, v in (d or {}).items() if k in keys})


def output_dir(video: Path, opts: Options) -> Path:
    if opts.out_dir:
        return Path(opts.out_dir)
    if opts.output != "library":
        d = video.parent / f"{video.stem}_scenescope"
        try:
            d.mkdir(parents=True, exist_ok=True)
            probe_file = d / ".write_test"
            probe_file.write_text("ok")
            probe_file.unlink()
            return d
        except OSError:
            pass
    h = hashlib.sha1(str(video.resolve()).lower().encode()).hexdigest()[:6]
    return LIBRARY_OUT_DIR / f"{video.stem}_{h}"


def _free_gpu():
    gc.collect()
    try:
        import torch
        if torch.cuda.is_available():
            torch.cuda.empty_cache()
    except Exception:                                    # noqa: BLE001
        pass


def analyze(video: str | Path, opts: Options, emit: Callable[[dict], None],
            cancelled: Callable[[], bool] = lambda: False) -> Path:
    video = Path(video).expanduser().resolve()
    progress = Progress(emit, cancelled=cancelled)
    steps = set(opts.steps or ALL_STEPS)

    progress.stage("probe", "Reading the video")
    info: VideoInfo = probe(video)
    out = output_dir(video, opts)
    out.mkdir(parents=True, exist_ok=True)
    cache = out / ".cache"
    stem = video.stem
    old = read_json(out / "scenes.json", {}) or {}
    meta = {"created": old.get("created") or dt.datetime.now().isoformat(timespec="seconds"), "status": "processing",
            "settings": asdict(opts), "detection": old.get("detection", {}), "transcription": old.get("transcription", {}),
            "audio": old.get("audio", {}), "clips": old.get("clips", {}), "sheets": old.get("sheets", []),
            "files": {k: v for k, v in (old.get("files") or {}).items()}, "errors": []}
    progress.done(f"{info.width}x{info.height}, {info.seconds:.1f}s, {float(info.fps):g} fps")
    emit({"type": "project", "folder": str(out), "name": video.name, "id": library.project_id(out)})
    try:
        return _analyze(video, opts, emit, progress, steps, info, out, cache, stem, old, meta)
    except BaseException:
        # stopped before this run saved anything: the folder may hold a mix of old and new files
        if old and not meta.get("_saved"):
            old["status"] = "incomplete"
            old.setdefault("errors", []).append("A re-run was stopped before it finished; run it again.")
            try:
                write_json(out / "scenes.json", old, indent=None)
                library.upsert(library.entry_from(old))
            except Exception:                    # noqa: BLE001
                pass
        raise


def _analyze(video, opts, emit, progress, steps, info, out, cache, stem, old, meta):

    words: list = []
    scenes: list[dict]
    if "cuts" in steps or not old.get("scenes"):
        bounds, small, _ = cuts.detect(info, cache, progress, device=opts.device, jump_cuts=opts.jump_cuts)
        scenes = package.scene_dicts(bounds, info)
        package.carry_over_notes(scenes, old.get("scenes") or [])
        meta["detection"] = {"detectors": ["TransNetV2", "OmniShotCut v1.5"] + (["PySceneDetect"] if opts.jump_cuts else []),
                             "threshold": cuts.TRANSNET_THRESHOLD}
        steps |= {"frames", "sheets", "timeline", "clips"}
    else:
        scenes = old["scenes"]
        small = None
        info.frames = old["source"]["frames"]
        from .transcribe import Word
        words = [Word(w=d["w"], start=d["start"], end=d["end"], src=d.get("src", "parakeet")) for d in old.get("words", [])]

    if "frames" in steps:
        progress.stage("frames", "Picking the frames an AI needs")
        if small is None:
            small = cuts.small_frames(info)
        frames.plan(scenes, small, float(info.fps), opts.max_frames_per_scene)
        frames.extract(info, scenes, out, opts.frame_size, progress)
        progress.done(f"{sum(len(s['frames']) for s in scenes)} frames for {len(scenes)} scenes")
    small = None
    _free_gpu()

    def save(status: str):
        meta["status"] = status
        meta["_saved"] = True
        data = package.build(info, out, scenes, words, {k: v for k, v in meta.items() if k != "_saved"})
        library.upsert(library.entry_from(data))
        emit({"type": "partial", "status": status})
        return data

    save("processing")
    if "transcribe" in steps:
        steps.add("timeline")        # the timeline's marker notes and the CSV carry the spoken words
    try:
        _later_steps(info, video, out, stem, opts, steps, scenes, words, meta, progress, save)
    except BaseException as e:      # cancelled or failed half-way: keep what is done, mark it, write a brief anyway
        meta["errors"].append("Stopped before the end" if isinstance(e, KeyboardInterrupt) else f"Stopped: {e}")
        try:
            data = save("incomplete")
            package.write_brief(out, data)
            package.write_kit_beats(out, data)
        except Exception:            # noqa: BLE001
            pass
        raise
    emit({"type": "done", "folder": str(out), "id": library.project_id(out)})
    return out


def _later_steps(info, video, out, stem, opts, steps, scenes, words, meta, progress, save):
    if "audio" in steps and opts.audio_formats:
        progress.stage("audio", "Extracting the audio")
        try:
            meta["audio"] = audio.extract(info, out, stem, opts.audio_formats, progress)
            for kind, name in meta["audio"].get("files", {}).items():
                meta["files"][f"audio_{kind}"] = name
            progress.done(", ".join(meta["audio"].get("files", {}).values()) or meta["audio"].get("note", ""))
        except Exception as e:                           # noqa: BLE001
            meta["errors"].append(f"Audio: {e}")
            progress.log(f"Audio failed: {e}", "error")

    if "transcribe" in steps and opts.transcribe:
        if not info.has_audio:
            meta["transcription"] = {"error": "no audio track"}
        else:
            words[:] = _transcribe(info, out, stem, opts, progress, meta)
        package.assign_words(scenes, words)
        save("processing")

    if "sheets" in steps:
        progress.stage("sheets", "Building contact sheets for AI agents")
        meta["sheets"] = frames.build_sheets(info, scenes, out, progress)
        meta["files"]["overview"] = frames.build_overview(info, scenes, out)
        progress.done(f"{len(meta['sheets'])} sheets")

    if "timeline" in steps and opts.timeline:
        progress.stage("timeline", "Writing the DaVinci Resolve timeline")
        timeline.write_fcpxml(out / f"{stem}_timeline.fcpxml", scenes, info, video.as_uri())
        timeline.write_marker_edl(out / f"{stem}_markers.edl", scenes, info)
        timeline.write_csv(out / f"{stem}_cuts.csv", scenes, info)
        meta["files"].update(timeline=f"{stem}_timeline.fcpxml", markers=f"{stem}_markers.edl", cuts_csv=f"{stem}_cuts.csv")
        progress.done()

    if "clips" in steps and opts.clips:
        progress.stage("clips", "Making preview clips")
        try:
            meta["clips"] = clips.make_clips(info, scenes, out, progress)
            progress.done(f"{meta['clips']['count']} clips ({meta['clips']['encoder']})")
        except Exception as e:                           # noqa: BLE001
            meta["errors"].append(f"Preview clips: {e}")
            progress.log(f"Preview clips failed: {e}", "error")

    progress.stage("package", "Writing the AI brief")
    meta["files"]["scenes_json"] = "scenes.json"
    meta["files"]["brief"] = "AGENT_BRIEF.md"
    meta["files"]["kit_beats"] = "kit_beats.py"
    data = save("done")
    package.write_brief(out, data)
    package.write_kit_beats(out, data)
    progress.done(str(out))


def _transcribe(info: VideoInfo, out: Path, stem: str, opts: Options, progress: Progress, meta: dict) -> list:
    from .transcribe import load_asr, transcribe
    progress.stage("transcribe", "Transcribing speech (NVIDIA Parakeet)")
    tr: dict = {"language": opts.language}
    words: list = []
    try:
        samples = audio.speech_audio(info)
        engine = load_asr(opts.language, opts.device)
        tr.update(model=engine.label, device=engine.device, quantization=engine.quantization)
        for n in engine.notes:
            progress.log(n, "warning")
        words = transcribe(samples, engine, progress)
        del engine
        _free_gpu()
        progress.done(f"{len(words)} words on {tr['device'].upper()}")
        if opts.precise_timing and words:
            from .align import Aligner, aligner_for, refine
            kind = aligner_for(opts.aligner, opts.language)
            progress.stage("align", "Tightening word timings (forced alignment)")
            if kind is None:
                tr["timing_note"] = ("Exact timing for languages other than English needs the MMS aligner "
                                     "(Settings > Word timing model). Parakeet's own word times were kept (~0.07 s).")
                progress.done("kept Parakeet's word times (no aligner for this language)")
            else:
                aligner = Aligner(opts.device, kind)
                st = refine(words, samples, aligner, progress, opts.language)
                tr.update(aligned=True, aligner=aligner.label, aligner_device=aligner.device, **st)
                del aligner
                _free_gpu()
                progress.done(f"{st['words_aligned']} of {len(words)} words aligned")
        meta["files"].update(captions.write_all(out, stem, words, {"source": info.path.name, "model": tr.get("model"),
                                                                   "aligned": bool(tr.get("aligned"))}))
    except Exception as e:                               # noqa: BLE001
        tr["error"] = str(e)
        meta["errors"].append(f"Transcription: {e}")
        progress.log(f"Transcription failed: {e}\n{traceback.format_exc(limit=3)}", "error")
    meta["transcription"] = tr
    return words
