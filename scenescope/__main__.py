"""SceneScope command line (also what AI agents call).

  scenescope                     open the app
  scenescope analyze VIDEO...    analyse videos without the app (prints progress)
  scenescope frames FOLDER --scene 12 [--count 6] [--size 1024]
                                 extra frames of one scene + a strip sheet (frames/extra/)
  scenescope describe FOLDER --scene 12 --text "..."
                                 store what a scene shows (appears on its card in the app and in AGENT_BRIEF.md)
  scenescope describe FOLDER --batch FILE
                                 many scenes in one call: JSON {"12": "text"} / [{"scene": 12, "text": ...}] or lines "12: text"
  scenescope zoom FOLDER --scenes 12-18
                                 one sheet with bigger tiles for a stretch of scenes
  scenescope list                every analysed video and its package folder
  scenescope info FOLDER         one-paragraph summary of an analysed folder (or give the video)
  scenescope doctor              check ffmpeg, GPU, models
  scenescope prefetch            download the AI models now (setup does this), so the first analysis starts at once
  scenescope cutout FOLDER --scene 23 [--pick 2 | --point X,Y | --box X0,Y0,X1,Y1 | --prompt "the girl in red"]
                                 cut a character out of a frame as a transparent PNG (into FOLDER/cutouts)
  scenescope words CLIP... [--json OUT]
                                 word timings of many short clips in one go (FlowPilot checks every take with this)
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import config  # noqa: F401  (sets model cache folders before anything downloads)


def _folder(p: str) -> Path:
    """A package folder from: the folder itself, its scenes.json, or the video (next to it, or found in the library)."""
    f = Path(p.strip().strip('"')).expanduser().resolve()
    if f.is_file() and f.name == "scenes.json":
        f = f.parent
    if (f / "scenes.json").exists():
        return f
    alt = f.parent / f"{f.stem}_scenescope"
    if f.suffix and (alt / "scenes.json").exists():
        return alt
    from . import library
    for e in library.load():
        if Path(e.get("video", "")).resolve() == f or Path(e.get("folder", "")).resolve() == f:
            if Path(e["folder"], "scenes.json").exists():
                return Path(e["folder"])
    sys.exit(f"No SceneScope package for {f}. Analyse it first: scenescope analyze \"{f}\"  (or see: scenescope list)")


def cmd_list(a):
    from . import library
    items = library.load()
    if not items:
        print("Nothing analysed yet.")
        return
    for e in items:
        ok = Path(e["folder"], "scenes.json").exists()
        print(f"{e.get('name')}  |  {e.get('scenes', 0)} scenes, {e.get('words', 0)} words, {e.get('status')}"
              f"{'' if ok else ', FOLDER MISSING'}  |  video: {e.get('video')}  |  package: {e.get('folder')}")


def cmd_analyze(a):
    from .pipeline import Options, analyze
    from .util import console_emit
    s = config.load_settings()
    opts = Options.from_dict({**s, "language": a.language or s.get("language", "en")})
    if a.out:
        opts.out_dir = a.out
    if a.no_transcribe:
        opts.transcribe = False
    if a.no_clips:
        opts.clips = False
    if a.fast_timing:
        opts.precise_timing = False
    if a.steps:
        opts.steps = a.steps.split(",")
    for v in a.videos:
        out = analyze(v, opts, console_emit)
        print(f"\nDone. Read: {out / 'AGENT_BRIEF.md'}")


def cmd_frames(a):
    from .extra import extra_frames
    out = extra_frames(_folder(a.folder), a.scene, a.count, a.size)
    print(json.dumps(out, indent=1))


def _parse_batch(raw: str) -> list[tuple[int, str | None, str | None]]:
    import re
    raw = raw.strip()
    out: list[tuple[int, str | None, str | None]] = []
    if raw[:1] in "[{":
        data = json.loads(raw)
        if isinstance(data, dict):
            for k, v in data.items():
                if isinstance(v, dict):
                    out.append((int(str(k).lstrip("#")), v.get("text", v.get("description")), v.get("register")))
                else:
                    out.append((int(str(k).lstrip("#")), str(v), None))
        else:
            for item in data:
                out.append((int(item["scene"]), item.get("text", item.get("description")), item.get("register")))
        return out
    for line in raw.splitlines():
        m = re.match(r"\s*(?:scene\s*)?#?(\d+)\s*[:|\-\t]\s*(.+)$", line, re.I)
        if m:
            out.append((int(m.group(1)), m.group(2).strip(), None))
    return out


def cmd_describe(a):
    from .package import write_brief, write_kit_beats
    from .util import read_json, write_json
    f = _folder(a.folder)
    data = read_json(f / "scenes.json")
    by_n = {s["n"]: s for s in data["scenes"]}
    updates: list[tuple[int, str | None, str | None]] = []
    if a.batch:
        raw = sys.stdin.read() if a.batch == "-" else Path(a.batch).read_text(encoding="utf-8-sig")
        try:
            updates = _parse_batch(raw)
        except (ValueError, KeyError, TypeError) as e:
            sys.exit(f"Could not read the batch ({e}). Use JSON {{\"12\": \"text\"}} or lines like '12: text'.")
    if a.scene is not None:
        updates.append((a.scene, a.text, a.register))
    if not updates:
        sys.exit("Nothing to store: give --scene N --text \"...\" or --batch FILE")
    missing = sorted({n for n, _, _ in updates if n not in by_n})
    if missing:
        sys.exit(f"No scene {missing[0]} (scenes are 1-{len(by_n)}). Nothing was changed.")
    for n, text, reg in updates:
        if text is not None:
            by_n[n]["description"] = str(text).strip()[:5000]
        if reg is not None:
            by_n[n]["register"] = str(reg).strip()[:200]
    write_json(f / "scenes.json", data, indent=None)
    write_brief(f, data)
    write_kit_beats(f, data)
    done = sum(1 for s in data["scenes"] if s.get("description"))
    print(f"Stored {len(updates)} description(s). {done} of {len(by_n)} scenes are described; AGENT_BRIEF.md and kit_beats.py are updated.")


def cmd_zoom(a):
    from .extra import zoom_sheet
    print(json.dumps(zoom_sheet(_folder(a.folder), a.scenes), indent=1))


def cmd_info(a):
    from .util import read_json, clock
    d = read_json(_folder(a.folder) / "scenes.json")
    st, src = d["stats"], d["source"]
    print(f"{src['name']}: {clock(src['duration'])}, {src['width']}x{src['height']}, {st['scenes']} scenes "
          f"({st['cuts']} cuts, {st['jump_cuts']} jump cuts, {st['transitions']} transitions), "
          f"{st.get('words', 0)} words, {st['ai_frames']} AI frames on {len(d.get('sheets', []))} sheets. "
          f"Brief: {Path(d['folder']) / 'AGENT_BRIEF.md'}")


def cmd_prefetch(a):
    import os
    from huggingface_hub import hf_hub_download, snapshot_download
    print(f"Downloading models into {os.environ.get('HF_HOME')}")
    print("- OmniShotCut v1.5 (transition detector, ~210 MB)", flush=True)
    hf_hub_download("uva-cv-lab/OmniShotCut_v1.5", "OmniShotCut_ckpt.pth")
    from .align import ALIGNERS
    kind = config.load_settings().get("aligner", "mms")
    repo, _, _, _, label = ALIGNERS.get(kind, ALIGNERS["mms"])
    print(f"- {label} (exact word timing, {'~1.2 GB' if kind == 'mms' else '~360 MB'})", flush=True)
    snapshot_download(repo, allow_patterns=["*.json", "*.txt", "model.safetensors"])
    for lang in (a.languages or "en").split(","):
        from .transcribe import PARAKEET, load_asr
        print(f"- {PARAKEET.get(lang, PARAKEET['en'])[1]}", flush=True)
        eng = load_asr(lang, "auto")
        print(f"  ready, runs on {eng.device.upper()}" + (f" ({eng.quantization})" if eng.quantization else ""))
        for n in eng.notes:
            print(f"  note: {n}")
    if not getattr(a, "no_cutout", False):
        print("Character cut-out models:", flush=True)
        from .cutout import prefetch
        prefetch(log=lambda m: print(m, flush=True))
    print("All models are ready.")


def _seconds(text: str) -> float:
    """0:40.5, 1:02:03 or 40.5 -> seconds."""
    v = 0.0
    for part in text.strip().split(":"):
        v = v * 60 + float(part)
    return v


def _fractions(text: str, n: int, what: str) -> list[float]:
    try:
        vals = [float(v) for v in text.replace(" ", "").split(",")]
    except ValueError:
        vals = []
    if len(vals) != n or not all(0 <= v <= 1 for v in vals):
        sys.exit(f"{what} takes {n} numbers between 0 and 1 (fractions of the frame width and height), e.g. "
                 + ("0.42,0.55" if n == 2 else "0.1,0.2,0.6,0.95"))
    return vals


def cmd_cutout(a):
    from . import cutout as C
    try:
        if a.image:
            img = Path(a.image).expanduser().resolve()
            frame, folder = C.load_image(img), img.parent
        else:
            if not a.folder:
                sys.exit("Give the package folder (or the video), or --image PICTURE.")
            folder = _folder(a.folder)
            frame = C.load_frame(folder, a.frame or "", a.scene, _seconds(a.time) if a.time else None)
        C.MODELS.device = C.MODELS.want_device()
        if a.people:
            sheet = C.people_sheet(frame, folder / "cutouts" / f"{frame.stem}_people.jpg")
            print(json.dumps({"frame": frame.frame_id, "people": C.people(frame), "sheet": str(sheet)}, indent=1))
            return
        pts = [_fractions(p, 2, "--point") + [1] for p in a.point or []]
        pts += [_fractions(p, 2, "--remove") + [0] for p in a.remove or []]
        prompt = C.Prompt(points=pts, box=_fractions(a.box, 4, "--box") if a.box else None, text=a.prompt or "",
                          pick=a.pick, level=a.level)
        res = C.cut(frame, prompt, a.style, find_people=bool(a.pick or pts))
        path = C.save(folder, res["token"], a.bg, "frame" if a.full_frame else "crop")
    except C.CutError as e:
        sys.exit(str(e))
    print(json.dumps({"file": str(path), "frame": res["frame"], "mode": res["mode"], "style": res["style"],
                      "from": "full-resolution video frame" if res["source"] == "video" else res["source"],
                      "note": res["note"], "seconds": res["secs"], "device": res["device"]}, indent=1))


def cmd_words(a):
    from .takes import time_words
    res = time_words(a.videos, language=a.language, precise=False if a.fast_timing else None,
                     log=lambda m: print(m, file=sys.stderr, flush=True))
    text = json.dumps(res, ensure_ascii=False)
    if a.json:
        Path(a.json).write_text(text, encoding="utf-8")
        print(f"{len(res['files'])} file(s), {res['seconds']} s -> {a.json}", file=sys.stderr, flush=True)
    else:
        print(text)


def cmd_doctor(a):
    from .doctor import report
    print(json.dumps(report(full=True), indent=1))


def cmd_serve(a):
    from .server import main
    main(port=a.port, open_window=not a.no_window, auto_exit=a.auto_exit)


def _quiet_console():
    """Started with pythonw (no console): send output to a log file instead of nowhere."""
    if sys.stdout is None or sys.stderr is None:
        from .config import DATA_DIR
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        log = open(DATA_DIR / "scenescope.log", "a", encoding="utf-8", buffering=1)
        sys.stdout = sys.stdout or log
        sys.stderr = sys.stderr or log


def main(argv=None):
    _quiet_console()
    p = argparse.ArgumentParser(prog="scenescope", description="SceneScope: AI-ready video analysis")
    sub = p.add_subparsers(dest="cmd")
    s = sub.add_parser("serve", help="open the app (default)")
    s.add_argument("--port", type=int, default=0)
    s.add_argument("--no-window", action="store_true")
    s.add_argument("--auto-exit", action="store_true", help="quit when the app window has been closed for a while")
    s.set_defaults(fn=cmd_serve)
    s = sub.add_parser("analyze", help="analyse one or more videos")
    s.add_argument("videos", nargs="+")
    s.add_argument("--out", help="output folder (default: <video>_scenescope next to the video)")
    s.add_argument("--language", choices=["en", "multi"])
    s.add_argument("--no-transcribe", action="store_true")
    s.add_argument("--no-clips", action="store_true")
    s.add_argument("--fast-timing", action="store_true", help="skip the forced-alignment pass")
    s.add_argument("--steps", help="comma list to re-run only some steps: cuts,frames,audio,transcribe,sheets,timeline,clips")
    s.set_defaults(fn=cmd_analyze)
    s = sub.add_parser("frames", help="extra frames of one scene")
    s.add_argument("folder")
    s.add_argument("--scene", type=int, required=True)
    s.add_argument("--count", type=int, default=6)
    s.add_argument("--size", type=int, default=1024)
    s.set_defaults(fn=cmd_frames)
    s = sub.add_parser("describe", help="store what scenes show (one, or many with --batch)")
    s.add_argument("folder")
    s.add_argument("--scene", type=int)
    s.add_argument("--text")
    s.add_argument("--register")
    s.add_argument("--batch", help="file with many descriptions (JSON or '12: text' lines); '-' reads stdin")
    s.set_defaults(fn=cmd_describe)
    s = sub.add_parser("zoom", help="one sheet with bigger tiles for a range of scenes")
    s.add_argument("folder")
    s.add_argument("--scenes", required=True, help="e.g. 12-18 or 3,7,9")
    s.set_defaults(fn=cmd_zoom)
    s = sub.add_parser("list", help="every analysed video and its package folder")
    s.set_defaults(fn=cmd_list)
    s = sub.add_parser("info", help="summary of an analysed folder")
    s.add_argument("folder")
    s.set_defaults(fn=cmd_info)
    s = sub.add_parser("doctor", help="check the setup")
    s.set_defaults(fn=cmd_doctor)
    s = sub.add_parser("prefetch", help="download the AI models now")
    s.add_argument("--languages", default="en", help="en, multi or en,multi")
    s.add_argument("--no-cutout", action="store_true", help="skip the character cut-out models (about 3.2 GB)")
    s.set_defaults(fn=cmd_prefetch)
    s = sub.add_parser("cutout", help="cut a character out of a frame (transparent PNG in FOLDER/cutouts)")
    s.add_argument("folder", nargs="?", help="package folder or video")
    s.add_argument("--scene", type=int, help="scene number (its first AI frame unless --frame says otherwise)")
    s.add_argument("--frame", help="AI frame id, e.g. 23b (as on the contact sheets)")
    s.add_argument("--time", help="any moment instead of an AI frame, e.g. 0:41.2")
    s.add_argument("--image", help="cut from a picture file instead of a package")
    s.add_argument("--people", action="store_true", help="list the characters found (numbered) and save a sheet showing them")
    s.add_argument("--pick", type=int, help="the character number from --people")
    s.add_argument("--point", action="append", help="X,Y (0-1) on the character to keep; repeat for more")
    s.add_argument("--remove", action="append", help="X,Y (0-1) on something to leave out; repeatable")
    s.add_argument("--box", help="X0,Y0,X1,Y1 (0-1) around the character")
    s.add_argument("--prompt", help='words for what to cut, e.g. "the girl in the red dress"')
    s.add_argument("--level", default="auto", choices=["auto", "medium", "small"], help="with one --point: whole (auto) or a part")
    s.add_argument("--style", default="auto", choices=["auto", "real", "toon"],
                   help="edges for real footage, or for cartoons/anime (ToonOut); auto guesses from the frame")
    s.add_argument("--bg", default="transparent", choices=["transparent", "white", "black", "grey", "green"])
    s.add_argument("--full-frame", action="store_true", help="keep the frame size (for compositing) instead of cropping")
    s.set_defaults(fn=cmd_cutout)
    s = sub.add_parser("words", help="word timings of many short clips in one go (the studio's take checks)")
    s.add_argument("videos", nargs="+")
    s.add_argument("--json", help="write the result to this file (default: print it)")
    s.add_argument("--language", choices=["en", "multi"])
    s.add_argument("--fast-timing", action="store_true", help="skip the forced-alignment pass")
    s.set_defaults(fn=cmd_words)
    a = p.parse_args(argv)
    if not getattr(a, "fn", None):
        a = p.parse_args(["serve"] + (argv or sys.argv[1:]))
    a.fn(a)


if __name__ == "__main__":
    main()
