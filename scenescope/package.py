"""The agent package: scenes.json (all data), AGENT_BRIEF.md (what an AI reads first), kit_beats.py."""
from __future__ import annotations

import datetime as dt
import sys
from pathlib import Path

from . import __version__
from .config import APP_ROOT
from .util import VideoInfo, clock, write_json, write_text
from .timeline import scene_label

SCHEMA = "scenescope/1"


def scene_dicts(bounds, info: VideoInfo) -> list[dict]:
    fps = float(info.fps)
    starts = [0] + [b.frame for b in bounds]
    ends = [b.frame for b in bounds] + [info.frames]
    out = []
    for i, (a, z) in enumerate(zip(starts, ends)):
        b = bounds[i - 1] if i > 0 else None
        sc = {"n": i + 1, "start_frame": a, "end_frame": z, "start": round(a / fps, 3), "end": round(z / fps, 3),
              "duration": round((z - a) / fps, 3), "kind": b.kind if b else "Start", "detail": b.detail if b else "",
              "span": list(b.span) if b and b.span else None, "confidence": round(float(b.confidence), 6) if b else 1.0,
              "found_by": list(b.sources) if b else [], "words": [], "text": "", "frames": [], "description": "", "notes": ""}
        sc["label"] = scene_label(sc)
        out.append(sc)
    return out


def carry_over_notes(scenes: list[dict], old_scenes: list[dict]) -> None:
    """Re-running the cut detection must not throw away descriptions written by a person or an agent."""
    old_by = {(o["start_frame"], o["end_frame"]): o for o in old_scenes}
    for sc in scenes:
        o = old_by.get((sc["start_frame"], sc["end_frame"]))
        if o:
            for k in ("description", "notes", "register"):
                if o.get(k):
                    sc[k] = o[k]


def assign_words(scenes: list[dict], words: list) -> None:
    """A word belongs to the scene its middle falls in."""
    for sc in scenes:
        sc["words"], sc["text"] = [], ""
    k = 0
    for i, w in enumerate(words):
        mid = (w.start + w.end) / 2
        while k + 1 < len(scenes) and mid >= scenes[k + 1]["start"]:
            k += 1
        scenes[k]["words"].append(i)
    for sc in scenes:
        sc["text"] = " ".join(words[i].w for i in sc["words"])


def speech_stats(words: list) -> dict:
    if not words:
        return {"words": 0}
    speech = 0.0
    for a, b in zip(words, words[1:]):
        gap = b.start - a.end
        speech += (b.start - a.start) if gap <= 0.6 else (a.end - a.start)
    speech += words[-1].end - words[-1].start
    return {"words": len(words), "speech_s": round(speech, 2), "words_per_s": round(len(words) / max(speech, 0.1), 2),
            "first_word_s": round(words[0].start, 2), "last_word_s": round(words[-1].end, 2)}


def cli_command() -> str:
    """How an agent runs SceneScope on this PC (absolute paths, copy-paste ready)."""
    if sys.platform.startswith("win"):
        return f'"{APP_ROOT / "scenescope.bat"}"'
    return f'"{APP_ROOT / "scenescope.sh"}"'


def build(info: VideoInfo, out: Path, scenes: list[dict], words: list, meta: dict) -> dict:
    stats = {"scenes": len(scenes), "cuts": sum(s["kind"] == "Cut" for s in scenes),
             "jump_cuts": sum(s["kind"] == "Jump cut" for s in scenes),
             "transitions": sum(s["kind"] == "Transition" for s in scenes),
             "avg_scene_s": round(info.seconds / max(1, len(scenes)), 2),
             "edits_per_s": round((len(scenes) - 1) / max(info.seconds, 0.1), 3),
             "ai_frames": sum(len(s["frames"]) for s in scenes), **speech_stats(words)}
    data = {"schema": SCHEMA, "app": f"SceneScope {__version__}", "created": meta.get("created"),
            "updated": dt.datetime.now().isoformat(timespec="seconds"), "status": meta.get("status", "done"),
            "folder": str(out), "source": info.to_dict(), "stats": stats, "settings": meta.get("settings", {}),
            "detection": meta.get("detection", {}), "transcription": meta.get("transcription", {}),
            "audio": meta.get("audio", {}), "clips": meta.get("clips", {}), "sheets": meta.get("sheets", []),
            "files": meta.get("files", {}), "errors": meta.get("errors", []), "scenes": scenes,
            "words": [w.to_dict() for w in words]}
    write_json(out / "scenes.json", data, indent=None)
    return data


def write_brief(out: Path, data: dict) -> None:
    src, st, files = data["source"], data["stats"], data["files"]
    tr = data.get("transcription", {})
    orient = "vertical" if src["height"] > src["width"] else "horizontal" if src["width"] > src["height"] else "square"
    cmd = cli_command()
    sheets = data.get("sheets", [])
    L = [f"# SceneScope brief: {src['name']}", "",
         "> For AI agents: this folder already contains everything needed to understand the video - cuts, the",
         "> frames that matter, and every spoken word with its time. Read this file, then the contact sheets in",
         "> order. Do not extract frames, detect cuts or transcribe again.", ""]
    if data.get("status") not in (None, "done"):
        L += [f"> NOTE: this analysis did not finish (status: {data.get('status')}). Some files may be missing; "
              "see 'Problems during analysis' at the end.", ""]
    L += ["## Source",
         f"- File: {src['path']}",
         f"- {clock(src['duration'], 1)} - {src['width']}x{src['height']} ({orient}) - {src['fps']:g} fps - {src['frames']} frames"
         + (f" - audio {src['audio_codec']} {src['audio_rate'] / 1000:g} kHz {src['audio_channels']} ch" if src.get("has_audio") else " - no audio"),
         f"- Analysed {data.get('updated', '')} by {data['app']}: cuts by TransNetV2 + OmniShotCut + PySceneDetect"
         + (f"; speech by {tr.get('model', '?')}" + (f" + {tr.get('aligner', 'forced alignment')}" if tr.get("aligned") else "") if tr.get("model") else ""),
         "", "## Numbers",
         f"- Scenes: {st['scenes']} ({st['cuts']} cuts, {st['jump_cuts']} jump cuts, {st['transitions']} transitions); "
         f"average {st['avg_scene_s']} s; {st['edits_per_s']} edits per second"]
    if st.get("words"):
        L.append(f"- Speech: {st['words']} words; {st['words_per_s']} words/s over {st['speech_s']} s of speech; "
                 f"first word {clock(st['first_word_s'])}, last {clock(st['last_word_s'])}")
    elif tr.get("error"):
        L.append(f"- Speech: not transcribed ({tr['error']})")
    if tr.get("timing_note"):
        L.append(f"- Word timing: {tr['timing_note']}")
    L += ["", "## How to read this folder",
          "1. The scene table below: every scene with its start time, length, how it starts and the words spoken in it.",
          f"2. Contact sheets, in order: {', '.join(s['file'] for s in sheets[:3])}{' ...' if len(sheets) > 3 else ''} "
          f"({len(sheets)} sheets, {st['ai_frames']} frames). Each tile is labelled #<scene><letter> and its time; the bar on "
          "the left is blue for a cut, yellow for a jump cut (same scene, the picture jumps), green for a transition. "
          f"A sheet is about 1,500 image tokens; all of them cost about {len(sheets) * 1500:,}.",
          "3. Single frames at full detail, only when a tile is too small: frames/s012a.jpg = scene 12, first frame "
          "(the letter matches the tile label; one-frame scenes use 'a').",
          "4. Exact words with times: transcript.txt (sentences, then one 'start<TAB>end<TAB>word' line per word). "
          "Word timings are forced-aligned (typically within about 0.03 s)." if tr.get("aligned") else
          "4. Exact words with times: transcript.txt (sentences, then one 'start<TAB>end<TAB>word' line per word).",
          f"5. More frames of one scene (written to frames/extra/ and a strip sheet): {cmd} frames \"{data['folder']}\" --scene 12 --count 6",
          f"6. Tell the user what a scene shows (it appears on the scene card in SceneScope): {cmd} describe \"{data['folder']}\" --scene 12 --text \"...\"",
          f"7. Many scenes at once (one call): {cmd} describe \"{data['folder']}\" --batch descriptions.json "
          "(JSON {\"12\": \"text\", ...} or lines \"12: text\"). Descriptions are added to this brief, so the next session "
          "can read them instead of looking at the sheets again.",
          f"8. A closer look at a stretch of scenes in one image: {cmd} zoom \"{data['folder']}\" --scenes 12-18",
          f"9. Cut a character out of a frame as a transparent PNG (saved in cutouts/): {cmd} cutout \"{data['folder']}\" "
          "--frame 12b --people lists the characters it finds, numbered, with a sheet showing them; then add --pick 2, "
          "or --point 0.42,0.55 (fractions of the frame width and height), or --prompt \"the girl in red\". "
          "Without any of these it cuts the main subject. Edges are matched to footage or cartoons automatically "
          "(--style real or toon to force one)."]
    scenes = data["scenes"]
    described = sum(1 for sc in scenes if sc.get("description"))
    has_reg = any(sc.get("register") for sc in scenes)
    if described:
        L += ["", f"> {described} of {len(scenes)} scenes are already described (column 'shows'). Trust those descriptions; "
              "open sheets only for scenes without one or when you need to check a detail."]
    head = "| # | start | dur s | starts with | frames | words spoken |" + (" register |" if has_reg else "") + (" shows |" if described else "")
    L += ["", "## Scenes", "", head, "|" + "---|" * (head.count("|") - 1)]
    for sc in scenes:
        frs = " ".join(f["id"] for f in sc["frames"])
        how = sc["label"].replace("Start of video", "start")
        text = sc["text"].replace("|", "/") if sc["text"] else ""
        row = f"| {sc['n']} | {clock(sc['start'])} | {sc['duration']:.2f} | {how} | {frs} | {text} |"
        if has_reg:
            row += f" {(sc.get('register') or '').replace('|', '/')} |"
        if described:
            row += f" {(sc.get('description') or '').replace('|', '/').replace(chr(10), ' ')} |"
        L.append(row)
    L += ["", "## Files in this folder"]
    names = {"brief": "this file", "scenes_json": "all data: scenes, frames, every word with start/end (for programs)",
             "transcript": "sentences + one word per line with times",
             "words_srt": "subtitles, one word per subtitle (word-level timing)",
             "captions_srt": "subtitles, 2-4 words per subtitle (house caption rules)",
             "words_json": "words with times as JSON",
             "audio_original": "the original audio stream, copied bit for bit",
             "audio_wav": "uncompressed audio, lined up with the video", "audio_mp3": "320 kbps MP3",
             "timeline": "DaVinci Resolve timeline, one clip per scene (File > Import > Timeline)",
             "markers": "Resolve marker EDL (Timelines > Import > Timeline Markers from EDL)",
             "cuts_csv": "the scene list as a spreadsheet", "overview": "one thumbnail per scene, for people",
             "kit_beats": "TEARDOWN beats skeleton for the Flow animation kit (time + VO filled in)"}
    for key, name in files.items():
        L.append(f"- {name}: {names.get(key, key)}")
    L += ["- sheets/: contact sheets for AI agents", "- frames/: the AI frames (s<scene><letter>.jpg)",
          "- thumbs/: small copies for the app", "- clips/: one preview clip per scene (scene_012.mp4)"]
    if data.get("errors"):
        L += ["", "## Problems during analysis"] + [f"- {e}" for e in data["errors"]]
    write_text(out / "AGENT_BRIEF.md", "\n".join(L) + "\n")


def write_kit_beats(out: Path, data: dict) -> None:
    src, st = data["source"], data["stats"]
    orient = "vertical" if src["height"] > src["width"] else "horizontal"
    stats = [(clock(src["duration"], 0), f"runtime, {src['width']}x{src['height']} {orient}"),
             (str(st["scenes"]), f"shots, about {st['avg_scene_s']} s each"),
             (f"{st['edits_per_s']:.2f}", "edit points per second")]
    if st.get("words"):
        stats.append((f"{st['words_per_s']:.1f}", "words per second of speech"))
    L = [f"# TEARDOWN skeleton from SceneScope ({src['name']}). Time and VO are filled in (and the picture/register",
         "# wherever a scene was described); complete the rest, then paste into kit.py's TEARDOWN.", "",
         "TEARDOWN_STATS = [" + ", ".join(f"({a!r}, {b!r})" for a, b in stats) + "]", "", "TEARDOWN_BEATS = ["]
    for sc in data["scenes"]:
        frs = " ".join(f["id"] for f in sc["frames"])
        L.append(f"    ({clock(sc['start'], 0)!r}, {sc['text']!r}, {(sc.get('description') or '')!r}, {(sc.get('register') or '')!r}),"
                 f"   # scene {sc['n']}, {sc['duration']:.2f} s, {sc['label'].lower()}, frames {frs}")
    L.append("]")
    write_text(out / "kit_beats.py", "\n".join(L) + "\n")
