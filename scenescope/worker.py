"""Runs one job in its own process, so heavy models never slow the app down and a crash can't take it down.

The worker talks to the app only through files in its job folder:
  job.json      what to do (written by the app before it starts the worker)
  events.jsonl  what is happening: one JSON object per line, appended here and read by the app
  cancel        appears when the user presses Stop
  worker.log    everything Python and the libraries print (the app shows its tail as the job's log)

Why files and not pipes: on Windows a pipe that one thread is waiting on is locked for every other user of it, and
ffmpeg peeks at its inherited stdin, so a "listen for cancel" pipe could freeze the whole analysis. Files have no
such traps, and they leave a log behind when something goes wrong.
"""
from __future__ import annotations

import json
import os
import sys
import threading
import time
import traceback
from pathlib import Path

from . import config  # noqa: F401  (model cache locations)


def _alive(pid: int) -> bool:
    if pid <= 0:
        return True
    if os.name == "nt":
        import ctypes
        k = ctypes.windll.kernel32
        h = k.OpenProcess(0x00100000 | 0x1000, False, pid)        # SYNCHRONIZE | PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return False
        try:
            return k.WaitForSingleObject(h, 0) == 0x102              # WAIT_TIMEOUT = still running
        finally:
            k.CloseHandle(h)
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except OSError:
        return True


class Channel:
    def __init__(self, folder: Path):
        self.folder = folder
        self._out = open(folder / "events.jsonl", "a", encoding="utf-8")
        self._lock = threading.Lock()
        self._cancel_file = folder / "cancel"
        self._cancel = False
        self._checked = 0.0
        self._parent = int(os.environ.get("SCENESCOPE_PARENT", "0") or 0)

    def emit(self, ev: dict) -> None:
        line = json.dumps(dict(ev, t=round(time.time(), 3)), ensure_ascii=True)
        with self._lock:
            self._out.write(line + "\n")
            self._out.flush()

    def cancelled(self) -> bool:
        now = time.monotonic()
        if not self._cancel and now - self._checked > 0.2:
            self._checked = now
            self._cancel = self._cancel_file.exists()
        return self._cancel

    def heartbeat(self) -> None:
        """Every few seconds: tell the app we are alive; stop if the app itself is gone."""
        while True:
            time.sleep(4)
            if not _alive(self._parent):
                self._cancel = True
            try:
                self.emit({"type": "heartbeat"})
            except Exception:                                        # noqa: BLE001
                pass


def main():
    folder = Path(sys.argv[1])
    job = json.loads((folder / "job.json").read_text(encoding="utf-8"))
    ch = Channel(folder)
    threading.Thread(target=ch.heartbeat, daemon=True).start()
    ch.emit({"type": "log", "level": "info", "msg": f"Worker started (Python {sys.version.split()[0]}, process {os.getpid()})"})
    # Load PyTorch up front, with a message: the first start after setup can take minutes while Windows Defender
    # scans its large DLLs, and a card that says why it waits is better than one that looks frozen.
    t0 = time.time()
    steps = job.get("options", {}).get("steps")
    if not steps or {"cuts", "transcribe"} & set(steps):
        ch.emit({"type": "progress", "pct": 0.0, "msg": "loading PyTorch (the first start after setup can take a few minutes)"})
        try:
            import torch  # noqa: F401
        except Exception as e:                                       # noqa: BLE001  (the steps report it properly)
            ch.emit({"type": "log", "level": "warning", "msg": f"PyTorch did not load: {e}"})
    from .pipeline import Options, analyze
    ch.emit({"type": "log", "level": "info", "msg": f"Libraries loaded in {time.time() - t0:.1f} s"})
    opts = Options.from_dict(job.get("options", {}))
    videos = job.get("videos", [])
    for i, video in enumerate(videos):
        ch.emit({"type": "video", "index": i, "total": len(videos), "video": video})
        try:
            analyze(video, opts, ch.emit, cancelled=ch.cancelled)
        except KeyboardInterrupt:
            ch.emit({"type": "cancelled", "video": video})
            return
        except Exception as e:                                       # noqa: BLE001
            ch.emit({"type": "error", "video": video, "msg": str(e), "trace": traceback.format_exc(limit=8)})
            continue
    ch.emit({"type": "job_done"})


if __name__ == "__main__":
    main()
