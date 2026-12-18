"""Desktop glue: a real file picker, 'show in folder', and opening the app in its own window."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import webbrowser
from pathlib import Path

from .util import IS_WIN, NO_WINDOW, console_python

VIDEO_TYPES = "*.mp4 *.mov *.mkv *.webm *.avi *.m4v *.mts *.m2ts *.wmv *.flv *.mpg *.mpeg"

_PICKER = r"""
import json, sys, tkinter as tk
from tkinter import filedialog
root = tk.Tk(); root.withdraw()
try: root.attributes('-topmost', True)
except Exception: pass
paths = filedialog.askopenfilenames(title='Choose videos for SceneScope',
                                    filetypes=[('Videos', sys.argv[1]), ('All files', '*.*')])
print(json.dumps(list(paths)))
"""


def pick_files() -> list[str]:
    """Native 'Open' dialog, run in a separate process so it never blocks the server."""
    p = subprocess.run([console_python(), "-c", _PICKER, VIDEO_TYPES], capture_output=True, text=True, timeout=600,
                       stdin=subprocess.DEVNULL,
                       creationflags=NO_WINDOW)
    if p.returncode != 0:
        raise RuntimeError("The file picker is not available here: " + (p.stderr.strip().splitlines() or ["?"])[-1])
    return json.loads(p.stdout.strip() or "[]")


def reveal(path: Path) -> None:
    path = Path(path)
    if IS_WIN:
        if path.is_file():
            subprocess.Popen(["explorer", "/select,", str(path)])
        else:
            os.startfile(str(path))                              # noqa: S606  (Windows only)
    elif sys.platform == "darwin":
        subprocess.Popen(["open", "-R", str(path)] if path.is_file() else ["open", str(path)])
    else:
        subprocess.Popen(["xdg-open", str(path if path.is_dir() else path.parent)])


def _browser_candidates() -> list[str]:
    if IS_WIN:
        roots = [os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)"), os.environ.get("PROGRAMFILES", r"C:\Program Files"),
                 os.environ.get("LOCALAPPDATA", "")]
        rel = [r"Microsoft\Edge\Application\msedge.exe", r"Google\Chrome\Application\chrome.exe"]
        return [str(Path(r) / x) for x in rel for r in roots if r and (Path(r) / x).exists()]
    if sys.platform == "darwin":
        return [p for p in ("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
                            "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge") if Path(p).exists()]
    return [p for p in (shutil.which(n) for n in ("microsoft-edge", "google-chrome", "chromium", "chromium-browser")) if p]


def open_window(url: str) -> str:
    """Open the app as its own window (Edge/Chrome 'app' mode: no tabs or address bar); else the default browser."""
    for exe in _browser_candidates():
        try:
            subprocess.Popen([exe, f"--app={url}", "--window-size=1500,950"], creationflags=NO_WINDOW,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return Path(exe).stem
        except OSError:
            continue
    webbrowser.open(url)
    return "browser"
