"""The list of analysed videos shown on the home screen (data/library.json)."""
from __future__ import annotations

import hashlib
import os
import time
from contextlib import contextmanager
from pathlib import Path

from .config import LIBRARY_FILE, DATA_DIR
from .util import read_json, write_json


def project_id(folder: Path | str) -> str:
    return hashlib.sha1(str(Path(folder).resolve()).lower().encode("utf-8")).hexdigest()[:10]


@contextmanager
def _lock():
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    lock = LIBRARY_FILE.with_suffix(".lock")
    t0 = time.time()
    while True:
        try:
            fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            break
        except FileExistsError:
            if time.time() - t0 > 5:                     # stale lock left by a crash
                try:
                    lock.unlink()
                except OSError:
                    pass
                t0 = time.time()
            time.sleep(0.05)
    try:
        yield
    finally:
        os.close(fd)
        try:
            lock.unlink()
        except OSError:
            pass


def load() -> list[dict]:
    return (read_json(LIBRARY_FILE, {}) or {}).get("projects", [])


def upsert(entry: dict) -> dict:
    entry = dict(entry)
    entry["id"] = project_id(entry["folder"])
    with _lock():
        items = [p for p in load() if p.get("id") != entry["id"]]
        old = next((p for p in load() if p.get("id") == entry["id"]), {})
        merged = {**old, **entry}
        items.insert(0, merged)
        write_json(LIBRARY_FILE, {"projects": items})
    return merged


def remove(pid: str) -> None:
    with _lock():
        write_json(LIBRARY_FILE, {"projects": [p for p in load() if p.get("id") != pid]})


def get(pid: str) -> dict | None:
    return next((p for p in load() if p.get("id") == pid), None)


def entry_from(data: dict) -> dict:
    sc = data.get("scenes", [])
    return {"name": data["source"]["name"], "video": data["source"]["path"], "folder": data["folder"],
            "created": data.get("created"), "updated": data.get("updated"), "status": data.get("status", "done"),
            "scenes": len(sc), "duration": data["source"]["duration"], "words": data.get("stats", {}).get("words", 0),
            "width": data["source"]["width"], "height": data["source"]["height"],
            "poster": sc[0].get("poster_thumb") if sc and sc[0].get("poster_thumb") else None,
            "errors": len(data.get("errors", []))}
