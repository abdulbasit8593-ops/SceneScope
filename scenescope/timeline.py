"""DaVinci Resolve outputs: FCPXML timeline (one clip per scene, marker on each), marker EDL, CSV."""
from __future__ import annotations

import csv
from fractions import Fraction
from pathlib import Path
from xml.dom import minidom
from xml.etree import ElementTree as ET

from .util import VideoInfo, tc, clock

MARKER_COLOURS = {"Cut": "Blue", "Transition": "Green", "Jump cut": "Yellow", "Start": "Cream"}


def scene_label(sc: dict) -> str:
    k = sc["kind"]
    if k == "Start":
        return "Start of video"
    if k == "Transition":
        d = sc.get("detail") or ""
        return f"Transition ({d})" if d and d != "Gradual" else "Transition (gradual)"
    return k


def _rt(frames: int, fps: Fraction) -> str:
    return "0s" if frames == 0 else f"{frames * fps.denominator}/{fps.numerator}s"


def write_fcpxml(path: Path, scenes: list[dict], info: VideoInfo, media_uri: str):
    fps = info.fps
    root = ET.Element("fcpxml", version="1.9")
    res = ET.SubElement(root, "resources")
    ET.SubElement(res, "format", id="r1", name=f"FFVideoFormat{info.height}p{round(float(fps) * 100):04d}",
                  frameDuration=_rt(1, fps), width=str(info.width), height=str(info.height))
    attrs = dict(id="r2", name=info.path.name, start="0s", duration=_rt(info.frames, fps), hasVideo="1",
                 format="r1", videoSources="1")
    if info.has_audio:
        attrs.update(hasAudio="1", audioSources="1", audioChannels=str(info.audio_channels), audioRate=str(info.audio_rate))
    asset = ET.SubElement(res, "asset", **attrs)
    ET.SubElement(asset, "media-rep", kind="original-media", src=media_uri)
    ev = ET.SubElement(ET.SubElement(root, "library"), "event", name="SceneScope")
    proj = ET.SubElement(ev, "project", name=f"{info.path.stem} - scenes")
    sattrs = dict(format="r1", duration=_rt(info.frames, fps), tcStart="0s", tcFormat="NDF")
    if info.has_audio:
        sattrs.update(audioLayout="stereo" if info.audio_channels >= 2 else "mono",
                      audioRate="44.1k" if info.audio_rate == 44100 else "48k")
    spine = ET.SubElement(ET.SubElement(proj, "sequence", **sattrs), "spine")
    for sc in scenes:
        a, b = sc["start_frame"], sc["end_frame"]
        lab = scene_label(sc)
        clip = ET.SubElement(spine, "asset-clip", name=f"Scene {sc['n']:02d} - {lab}", ref="r2", offset=_rt(a, fps),
                             start=_rt(a, fps), duration=_rt(b - a, fps), format="r1", tcFormat="NDF")
        words = (sc.get("text") or "").strip()
        note = f"Starts {tc(a, fps)} ({clock(sc['start'])}), lasts {sc['duration']:.2f}s. {lab}."
        if words:
            note += f' Says: "{words[:180]}"'
        ET.SubElement(clip, "marker", start=_rt(a, fps), duration=_rt(1, fps), value=f"Scene {sc['n']} - {lab}", note=note)
    xml = minidom.parseString(ET.tostring(root, encoding="unicode")).toprettyxml(indent="  ")
    xml = xml.replace('<?xml version="1.0" ?>', '<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE fcpxml>')
    Path(path).write_text(xml, encoding="utf-8")


def write_marker_edl(path: Path, scenes: list[dict], info: VideoInfo):
    """Resolve's own marker-EDL layout (what 'Timelines > Export > Timeline Markers to EDL' writes)."""
    fps = info.fps
    lines = [f"TITLE: {info.path.stem} scenes", "FCM: NON-DROP FRAME", ""]
    for i, sc in enumerate(scenes, 1):
        span = sc.get("span")
        dur = (span[1] - span[0] + 1) if span else 1
        at = span[0] if span else sc["start_frame"]
        a, z = tc(at, fps), tc(at + 1, fps)
        name = f"Scene {sc['n']} - {scene_label(sc)}".replace("|", "/")
        lines += [f"{i:03d}  001      V     C        {a} {z} {a} {z}  ",
                  f" |C:ResolveColor{MARKER_COLOURS.get(sc['kind'], 'Blue')} |M:{name} |D:{dur}", ""]
    Path(path).write_text("\n".join(lines), encoding="utf-8")


def write_csv(path: Path, scenes: list[dict], info: VideoInfo):
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["scene", "starts_at_timecode", "starts_at_seconds", "ends_at_timecode", "length_seconds",
                    "how_it_starts", "transition_frames", "confidence", "found_by", "words_spoken"])
        for sc in scenes:
            span = sc.get("span")
            sp = f"{tc(span[0], info.fps)}-{tc(span[1], info.fps)}" if span else ""
            w.writerow([sc["n"], tc(sc["start_frame"], info.fps), f"{sc['start']:.3f}", tc(sc["end_frame"], info.fps),
                        f"{sc['duration']:.2f}", scene_label(sc), sp, f"{sc.get('confidence', 1):.2f}",
                        "+".join(sc.get("found_by", [])), sc.get("text", "")])
