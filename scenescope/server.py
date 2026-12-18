"""The local app server: serves the interface, runs analysis jobs in worker processes, streams progress."""
from __future__ import annotations

import asyncio
import collections
import hashlib
import json
import mimetypes
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
import urllib.request
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlparse

from fastapi import Body, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse, Response
from fastapi.staticfiles import StaticFiles

from . import __version__, config, library, native
from .config import STATIC_DIR, UPLOADS_DIR, DATA_DIR, load_settings, save_settings, APP_ROOT
from .util import read_json, write_json, IS_WIN, NO_WINDOW, console_python

# Windows takes MIME types from the registry, where .js is sometimes "text/plain": the browser then refuses the app's
# scripts and the window stays blank. Pin the types the app serves.
for _ext, _type in {".js": "text/javascript", ".mjs": "text/javascript", ".css": "text/css", ".html": "text/html",
                    ".json": "application/json", ".svg": "image/svg+xml", ".woff2": "font/woff2", ".woff": "font/woff",
                    ".jpg": "image/jpeg", ".png": "image/png", ".mp4": "video/mp4", ".webm": "video/webm"}.items():
    mimetypes.add_type(_type, _ext)

DEFAULT_PORT = 8765


def _build_id() -> str:
    """A fingerprint of this copy of the code, so a newer copy can recognise (and replace) an older one still running."""
    h = hashlib.sha1()
    for f in sorted(Path(__file__).parent.glob("*.py")) + [STATIC_DIR / "index.html"]:
        try:
            h.update(f.name.encode())
            h.update(f.read_bytes())
        except OSError:
            pass
    return h.hexdigest()[:12]


BUILD = _build_id()
JOBS_DIR = DATA_DIR / "jobs"
STAGE_WEIGHTS = {"probe": 1, "decode": 8, "transnet": 14, "omnishotcut": 14, "pyscenedetect": 8, "merge": 3, "frames": 10,
                 "audio": 2, "transcribe": 12, "align": 8, "sheets": 3, "timeline": 1, "clips": 14, "package": 1}


# ----------------------------------------------------------------------------- events to the browser
class Hub:
    def __init__(self):
        self.clients: set[asyncio.Queue] = set()
        self.loop: asyncio.AbstractEventLoop | None = None

    def publish(self, ev: dict):
        if not self.loop:
            return
        def put():
            for q in list(self.clients):
                if q.qsize() < 500:
                    q.put_nowait(ev)
        self.loop.call_soon_threadsafe(put)


HUB = Hub()


# ----------------------------------------------------------------------------- jobs
def planned_stages(opts: dict) -> list[str]:
    steps = set(opts.get("steps") or ["cuts", "frames", "audio", "transcribe", "sheets", "timeline", "clips"])
    out = ["probe"]
    if "cuts" in steps:
        out += ["decode", "transnet", "omnishotcut"] + (["pyscenedetect"] if opts.get("jump_cuts", True) else []) + ["merge"]
        steps |= {"frames", "sheets", "timeline", "clips"}
    if "frames" in steps:
        out.append("frames")
    if "audio" in steps and opts.get("audio_formats"):
        out.append("audio")
    if "transcribe" in steps and opts.get("transcribe", True):
        out += ["transcribe"] + (["align"] if opts.get("precise_timing", True) else [])
    out += [s for s in ("sheets", "timeline") if s in steps]
    if "clips" in steps and opts.get("clips", True):
        out.append("clips")
    return out + ["package"]


class Job:
    def __init__(self, videos: list[str], options: dict, title: str = ""):
        self.id = time.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:4]
        self.videos = videos
        self.options = options
        self.title = title
        self.status = "queued"
        self.created = time.time()
        self.started = self.finished = None
        self.index = 0
        self.stage = ""
        self.stage_label = ""
        self.pct = 0.0
        self.msg = ""
        self.plan = planned_stages(options)
        self.done_stages: dict[str, dict] = {}
        self.logs: collections.deque = collections.deque(maxlen=200)
        self.projects: list[str] = []
        self.errors: list[str] = []
        self.proc: subprocess.Popen | None = None
        self.folder: Path = JOBS_DIR / self.id
        self.rev = 0                 # goes up on every change, so the page never shows older news over newer
        self.updated = time.time()   # last real progress
        self.heartbeat = 0.0         # last sign of life from the worker
        self.current = ""            # project being analysed; listed in .projects only once something is saved
        self._last_pub = 0.0

    def overall(self) -> float:
        total = sum(STAGE_WEIGHTS.get(s, 1) for s in self.plan) or 1
        done = sum(STAGE_WEIGHTS.get(s, 1) for s in self.plan if s in self.done_stages)
        if self.stage and self.stage not in self.done_stages:
            done += STAGE_WEIGHTS.get(self.stage, 1) * self.pct
        per_video = min(1.0, done / total)
        n = max(1, len(self.videos))
        return round((self.index + per_video) / n, 4) if self.status == "running" else (1.0 if self.status == "done" else 0.0)

    def to_dict(self) -> dict:
        return {"id": self.id, "title": self.title, "videos": self.videos, "status": self.status, "index": self.index,
                "total": len(self.videos), "video": self.videos[self.index] if self.index < len(self.videos) else None,
                "stage": self.stage, "stage_label": self.stage_label, "pct": self.pct, "msg": self.msg,
                "overall": self.overall(), "plan": self.plan, "done_stages": self.done_stages,
                "logs": list(self.logs)[-40:], "projects": self.projects, "errors": self.errors,
                "created": self.created, "started": self.started, "finished": self.finished,
                "rev": self.rev, "updated": self.updated, "heartbeat": self.heartbeat, "now": time.time(),
                "log_file": str(self.folder / "worker.log"),
                "options": {k: self.options.get(k) for k in ("language", "transcribe", "clips", "steps")}}


_NOISE = re.compile(r"it/s\]|s/it\]|%\|")


class JobManager:
    def __init__(self):
        self.jobs: dict[str, Job] = {}
        self.order: list[str] = []
        self.lock = threading.Lock()

    def submit(self, videos: list[str], options: dict, title: str = "") -> Job:
        job = Job(videos, options, title or (Path(videos[0]).name if len(videos) == 1 else f"{len(videos)} videos"))
        with self.lock:
            self.jobs[job.id] = job
            self.order.append(job.id)
        self.publish(job, force=True)
        self._kick()
        return job

    def list(self) -> list[dict]:
        return [self.jobs[j].to_dict() for j in self.order[-30:]]

    def publish(self, job: Job, force: bool = False):
        job.rev += 1
        now = time.time()
        if force or now - job._last_pub > 0.15:
            job._last_pub = now
            HUB.publish({"type": "job", "job": job.to_dict()})

    def _kick(self):
        with self.lock:
            if any(self.jobs[j].status == "running" for j in self.order):
                return
            nxt = next((self.jobs[j] for j in self.order if self.jobs[j].status == "queued"), None)
            if not nxt:
                return
            nxt.status = "running"
            nxt.started = time.time()
            nxt.updated = time.time()
        threading.Thread(target=self._run, args=(nxt,), daemon=True).start()

    def _run(self, job: Job):
        """Start the worker with no pipes at all: the job goes in as a file, events come back as a file."""
        folder = job.folder
        cut = sys.modules.get("scenescope.cutout")
        if cut:                              # the analysis needs the GPU memory more than idle cut-out models
            try:
                cut.release_gpu()
            except Exception:                                    # noqa: BLE001
                pass
        try:
            folder.mkdir(parents=True, exist_ok=True)
            write_json(folder / "job.json", {"videos": job.videos, "options": job.options})
            env = dict(os.environ, PYTHONUNBUFFERED="1", PYTHONIOENCODING="utf-8", SCENESCOPE_PARENT=str(os.getpid()))
            env["PYTHONPATH"] = str(APP_ROOT) + os.pathsep + env.get("PYTHONPATH", "")
            kw = dict(stdin=subprocess.DEVNULL, stderr=subprocess.STDOUT, cwd=str(APP_ROOT), env=env)
            if IS_WIN:
                kw["creationflags"] = NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
            else:
                kw["start_new_session"] = True
            with open(folder / "worker.log", "ab") as log:
                job.proc = subprocess.Popen([console_python(), "-u", "-m", "scenescope.worker", str(folder)], stdout=log, **kw)
            job.logs.append({"t": time.time(), "level": "info", "msg": f"Started the worker (process {job.proc.pid})"})
            self.publish(job, force=True)
        except Exception as e:                                       # noqa: BLE001
            job.status, job.finished = "error", time.time()
            job.errors.append(f"Could not start the worker: {e}")
            self.publish(job, force=True)
            return self._kick()
        try:
            self._follow(job)
        except Exception as e:                                       # noqa: BLE001  (never leave a job "running" forever)
            job.errors.append(f"Lost track of the worker: {e}")
        if job.status == "running":
            code = job.proc.poll()
            if code not in (0, None) and not job.errors:
                job.errors.append(f"The worker stopped unexpectedly (exit code {code}). Open the log for details.")
            job.status = "error" if job.errors and not job.projects else "done"
        job.finished = time.time()
        self.publish(job, force=True)
        HUB.publish({"type": "library"})
        self._kick()

    def _follow(self, job: Job):
        events, log = job.folder / "events.jsonl", job.folder / "worker.log"
        ev_pos = log_pos = 0
        ev_buf = log_buf = b""
        launched = time.time()
        warned_start = warned_quiet = False
        while True:
            exited = job.proc.poll() is not None
            if events.exists():
                with open(events, "rb") as f:
                    f.seek(ev_pos)
                    chunk = f.read()
                ev_pos += len(chunk)
                *lines, ev_buf = (ev_buf + chunk).split(b"\n")
                for raw in lines:
                    if raw.strip():
                        try:
                            ev = json.loads(raw)
                        except ValueError:
                            continue
                        self._event(job, ev)
            if log.exists():
                with open(log, "rb") as f:
                    f.seek(log_pos)
                    chunk = f.read()
                log_pos += len(chunk)
                *lines, log_buf = (log_buf + chunk).replace(b"\r", b"\n").split(b"\n")
                fresh = [l.decode("utf-8", "replace").rstrip() for l in lines]
                fresh = [l for l in fresh if l and not _NOISE.search(l)]
                for line in fresh[-50:]:
                    job.logs.append({"t": time.time(), "level": "debug", "msg": line[:500]})
                if fresh:
                    self.publish(job)
            if exited:
                return
            now = time.time()
            if not job.heartbeat and not warned_start and now - launched > 60:
                warned_start = True
                job.logs.append({"t": now, "level": "warning", "msg": "The worker has not reported anything for a minute. "
                                 f"Its output is in {log}."})
                self.publish(job, force=True)
            if job.heartbeat and now - job.heartbeat > 45 and not warned_quiet:
                warned_quiet = True
                job.logs.append({"t": now, "level": "warning", "msg": "No sign of life from the worker for 45 s."})
                self.publish(job, force=True)
            time.sleep(0.2)

    def _event(self, job: Job, ev: dict):
        t = ev.get("type")
        force = False
        if t == "heartbeat":
            job.heartbeat = time.time()
            self.publish(job)
            return
        job.updated = job.heartbeat = time.time()
        if t == "video":
            job.index = ev["index"]
            job.current = ""
            job.done_stages = {}
            job.stage, job.pct = "", 0.0
            force = True
        elif t == "stage":
            job.stage, job.stage_label, job.pct, job.msg = ev["stage"], ev["label"], 0.0, ""
            force = True
        elif t == "progress":
            job.pct, job.msg = ev["pct"], ev.get("msg", "")
        elif t == "stage_done":
            job.done_stages[ev["stage"]] = {"secs": ev.get("secs"), "msg": ev.get("msg", "")}
            job.pct = 1.0
            force = True
        elif t == "log":
            job.logs.append({"t": time.time(), "level": ev.get("level", "info"), "msg": ev["msg"]})
            force = True
        elif t == "project":
            job.current = ev["id"]       # not openable yet: nothing is saved until the frames are done
            force = True
        elif t in ("partial", "done"):
            pid = ev.get("id") or job.current
            if pid and pid not in job.projects:
                job.projects.append(pid)
            HUB.publish({"type": "project", "id": pid, "status": ev.get("status", "done")})
            HUB.publish({"type": "library"})
            force = True
        elif t == "error":
            job.errors.append(f"{Path(ev.get('video', '')).name}: {ev.get('msg')}")
            job.logs.append({"t": time.time(), "level": "error", "msg": ev.get("trace", ev.get("msg", ""))})
            force = True
        elif t == "cancelled":
            job.status = "cancelled"
            force = True
        elif t == "job_done":
            job.status = "error" if job.errors and not job.projects else "done"
            force = True
        self.publish(job, force=force)

    def cancel(self, jid: str) -> bool:
        job = self.jobs.get(jid)
        if not job:
            return False
        if job.status == "queued":
            job.status, job.finished = "cancelled", time.time()
            self.publish(job, force=True)
            return True
        if job.status == "running" and job.proc:
            try:
                (job.folder / "cancel").touch()
            except OSError:
                pass
            job.logs.append({"t": time.time(), "level": "info", "msg": "Stopping at the next checkpoint..."})
            self.publish(job, force=True)
            threading.Timer(15.0, self._hard_kill, args=(job,)).start()
            return True
        return False

    def _hard_kill(self, job: Job):
        p = job.proc
        if p and p.poll() is None:
            if IS_WIN:
                subprocess.run(["taskkill", "/F", "/T", "/PID", str(p.pid)], capture_output=True, stdin=subprocess.DEVNULL,
                               creationflags=NO_WINDOW)
            else:
                try:
                    os.killpg(os.getpgid(p.pid), signal.SIGKILL)
                except OSError:
                    pass
            job.status = "cancelled"
            self.publish(job, force=True)

    def log_tail(self, jid: str, lines: int = 400) -> dict:
        job = self.jobs.get(jid)
        folder = job.folder if job else JOBS_DIR / jid
        path = folder / "worker.log"
        text = ""
        if path.exists():
            with open(path, "rb") as f:
                f.seek(0, 2)
                size = f.tell()
                f.seek(max(0, size - 400_000))
                text = f.read().decode("utf-8", "replace").replace("\r\n", "\n").replace("\r", "\n")
            text = "\n".join(l for l in text.split("\n") if l.strip() and not _NOISE.search(l))
            text = "\n".join(text.split("\n")[-lines:])
        return {"path": str(path), "log": text}

    def shutdown(self):
        for j in self.jobs.values():
            if j.proc and j.proc.poll() is None:
                self._hard_kill(j)


def _tidy_job_folders(keep: int = 40):
    try:
        folders = sorted((p for p in JOBS_DIR.iterdir() if p.is_dir()), key=lambda p: p.name)
    except OSError:
        return
    for old in folders[:-keep]:
        shutil.rmtree(old, ignore_errors=True)


JOBS = JobManager()
_SYSTEM: dict = {}
_WATCH: dict[str, list] = {}           # project id -> [scenes.json path, mtime]; projects open in the app


def _probe_system():
    from .doctor import report
    _SYSTEM.update(report(full=True))
    HUB.publish({"type": "system", "system": _SYSTEM})


def _watch_loop():
    """When an agent runs `scenescope describe` or `analyze` from the command line, files change on disk: tell the
    open app to refresh (scenes.json of open projects, and the library list)."""
    lib_mt = None
    while True:
        time.sleep(1.5)
        try:
            mt = config.LIBRARY_FILE.stat().st_mtime
        except OSError:
            mt = None
        if lib_mt is not None and mt != lib_mt:
            HUB.publish({"type": "library"})
        lib_mt = mt
        for pid, item in list(_WATCH.items()):
            try:
                mt = item[0].stat().st_mtime
            except OSError:
                continue
            if mt != item[1]:
                item[1] = mt
                HUB.publish({"type": "project", "id": pid, "status": "changed"})


def _watch(pid: str, path: Path):
    try:
        _WATCH[pid] = [path, path.stat().st_mtime]
    except OSError:
        return
    while len(_WATCH) > 8:
        _WATCH.pop(next(iter(_WATCH)))


@asynccontextmanager
async def lifespan(_app):
    HUB.loop = asyncio.get_running_loop()
    JOBS_DIR.mkdir(parents=True, exist_ok=True)
    _tidy_job_folders()
    threading.Thread(target=_probe_system, daemon=True).start()
    threading.Thread(target=_watch_loop, daemon=True).start()
    yield
    JOBS.shutdown()


class LocalOnly:
    """Answer only requests addressed to this PC (blocks DNS-rebinding), and only accept changes from the app's own
    page (blocks other websites from posting to the local server)."""
    LOCAL = {"127.0.0.1", "localhost", "::1"}

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            headers = dict(scope.get("headers") or [])
            host = headers.get(b"host", b"").decode("latin-1")
            host = host.rsplit(":", 1)[0] if not host.startswith("[") else host.split("]")[0] + "]"
            ok = host.strip("[]") in self.LOCAL
            if ok and scope.get("method") not in ("GET", "HEAD", "OPTIONS"):
                origin = headers.get(b"origin", b"").decode("latin-1")
                ok = not origin or (urlparse(origin).hostname or "") in self.LOCAL
            if not ok:
                await JSONResponse({"detail": "SceneScope only accepts requests from this PC."}, status_code=403)(scope, receive, send)
                return
        await self.app(scope, receive, send)


app = FastAPI(title="SceneScope", version=__version__, lifespan=lifespan)
app.add_middleware(LocalOnly)


# ----------------------------------------------------------------------------- API
def _project_folder(pid: str) -> Path:
    p = library.get(pid)
    if not p:
        raise HTTPException(404, "Unknown project")
    return Path(p["folder"])


@app.get("/api/status")
def status():
    return {"app": "SceneScope", "version": __version__, "build": BUILD, "pid": os.getpid(), "settings": load_settings(),
            "system": _SYSTEM or None}


@app.post("/api/quit")
def quit_app():
    """Used by a newer copy of SceneScope that starts while this one still runs."""
    def bye():
        JOBS.shutdown()
        os._exit(0)
    threading.Timer(0.3, bye).start()
    return {"ok": True}


@app.get("/api/system")
def system():
    if not _SYSTEM:
        from .doctor import report
        _SYSTEM.update(report(full=True))
    return _SYSTEM


@app.get("/api/settings")
def get_settings():
    return load_settings()


@app.put("/api/settings")
async def put_settings(req: Request):
    return save_settings(await req.json())


@app.get("/api/projects")
def projects():
    out = []
    for p in library.load():
        p = dict(p)
        p["exists"] = Path(p["folder"], "scenes.json").exists()
        out.append(p)
    return out


@app.get("/api/projects/{pid}")
def project(pid: str):
    folder = _project_folder(pid)
    data = read_json(folder / "scenes.json")
    if data is None:
        raise HTTPException(404, "scenes.json is missing - the folder was moved or deleted")
    data["id"] = pid
    data["base"] = f"/media/{pid}/"
    data["video_exists"] = Path(data["source"]["path"]).exists()
    cut_dir = folder / "cutouts"
    data["cutouts"] = sum(1 for _ in cut_dir.glob("*_cut*.png")) if cut_dir.is_dir() else 0
    _watch(pid, folder / "scenes.json")
    return data


@app.delete("/api/projects/{pid}")
def forget(pid: str):
    library.remove(pid)
    HUB.publish({"type": "library"})
    return {"ok": True}


@app.post("/api/projects/{pid}/scenes/{n}")
async def update_scene(pid: str, n: int, req: Request):
    body = await req.json()
    folder = _project_folder(pid)
    data = read_json(folder / "scenes.json")
    sc = next((s for s in data["scenes"] if s["n"] == n), None)
    if not sc:
        raise HTTPException(404, "No such scene")
    for k in ("description", "notes", "register"):
        if k in body:
            sc[k] = str(body[k]).strip()[:5000]
    write_json(folder / "scenes.json", data, indent=None)
    try:                                     # the brief carries descriptions, so the next agent session reads them
        from .package import write_brief, write_kit_beats
        write_brief(folder, data)
        write_kit_beats(folder, data)
    except Exception:                        # noqa: BLE001
        pass
    return {k: sc.get(k, "") for k in ("description", "notes", "register")}


@app.post("/api/projects/{pid}/reveal")
async def reveal(pid: str, req: Request):
    body = await req.json() if (await req.body()) else {}
    folder = _project_folder(pid)
    target = (folder / body.get("file", "")).resolve() if body.get("file") else folder
    if folder.resolve() not in target.parents and target != folder.resolve():
        raise HTTPException(400, "Outside the project folder")
    native.reveal(target)
    return {"ok": True}


@app.post("/api/projects/{pid}/rerun")
async def rerun(pid: str, req: Request):
    body = await req.json()
    p = library.get(pid)
    if not p:
        raise HTTPException(404, "Unknown project")
    opts = {**load_settings(), **body.get("options", {}), "out_dir": p["folder"], "steps": body.get("steps")}
    job = JOBS.submit([p["video"]], opts, title=f"{p['name']}: redo {', '.join(body.get('steps') or ['all'])}")
    return job.to_dict()


@app.post("/api/pick")
def pick():
    try:
        return {"paths": native.pick_files()}
    except Exception as e:                                       # noqa: BLE001
        raise HTTPException(501, str(e))


@app.put("/api/upload")
async def upload(req: Request, name: str):
    UPLOADS_DIR.mkdir(parents=True, exist_ok=True)
    safe = re.sub(r"[^\w.\- ()]+", "_", Path(name).name).strip() or "video.mp4"
    dst = UPLOADS_DIR / safe
    stem, k = dst.stem, 1
    while dst.exists():
        dst = UPLOADS_DIR / f"{stem} ({k}){dst.suffix}"
        k += 1
    with open(dst, "wb") as f:
        async for chunk in req.stream():
            f.write(chunk)
    return {"path": str(dst)}


@app.post("/api/check-path")
async def check_path(req: Request):
    body = await req.json()
    out = []
    for raw in body.get("paths", []):
        p = Path(str(raw).strip().strip('"')).expanduser()
        out.append({"path": str(p), "ok": p.is_file(), "size": p.stat().st_size if p.is_file() else 0})
    return out


@app.post("/api/jobs")
async def create_job(req: Request):
    body = await req.json()
    videos = [str(Path(v.strip().strip('"')).expanduser()) for v in body.get("videos", []) if str(v).strip()]
    missing = [v for v in videos if not Path(v).is_file()]
    if not videos or missing:
        raise HTTPException(400, f"File not found: {missing[0] if missing else '(none given)'}")
    opts = {**load_settings(), **body.get("options", {})}
    if body.get("separate", True) and len(videos) > 1:
        return [JOBS.submit([v], opts).to_dict() for v in videos]
    return [JOBS.submit(videos, opts).to_dict()]


@app.get("/api/jobs")
def jobs():
    return JOBS.list()


@app.post("/api/jobs/{jid}/cancel")
def cancel(jid: str):
    return {"ok": JOBS.cancel(jid)}


@app.get("/api/jobs/{jid}/log")
def job_log(jid: str):
    if not re.fullmatch(r"[\w-]+", jid):
        raise HTTPException(400, "Bad job id")
    return JOBS.log_tail(jid)


@app.get("/api/events")
async def events(req: Request):
    q: asyncio.Queue = asyncio.Queue()
    HUB.clients.add(q)

    async def stream():
        try:
            yield f"data: {json.dumps({'type': 'hello', 'jobs': JOBS.list(), 'system': _SYSTEM or None})}\n\n"
            while True:
                if await req.is_disconnected():
                    break
                try:
                    ev = await asyncio.wait_for(q.get(), timeout=15)
                    yield f"data: {json.dumps(ev)}\n\n"
                except asyncio.TimeoutError:
                    yield ": ping\n\n"
        finally:
            HUB.clients.discard(q)
    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


# ----------------------------------------------------------------------------- character cut-out
_CUT_SEQ: dict[str, int] = {}


@app.post("/api/projects/{pid}/cutout")
def cutout_make(pid: str, body: dict = Body(...)):
    """One cut of one frame. Clicks arrive faster than cuts finish on a slow PC: a cut that a newer click from the
    same window has replaced is skipped."""
    from . import cutout
    cutout.GPU_IN_USE = lambda: any(j.status == "running" for j in JOBS.jobs.values())
    folder = _project_folder(pid)
    client, seq = str(body.get("client") or ""), int(body.get("seq") or 0)
    if client:
        _CUT_SEQ[client] = max(seq, _CUT_SEQ.get(client, 0))
    try:
        with cutout.MODELS.lock:
            if client and _CUT_SEQ.get(client, 0) > seq:
                return {"superseded": True}
            frame = cutout.load_frame(folder, str(body.get("frame") or ""))
            res = cutout.cut(frame, cutout.Prompt.from_dict(body), str(body.get("style") or "auto"),
                             find_people=bool(body.get("people", True)))
    except cutout.CutError as e:
        raise HTTPException(422, str(e))
    except Exception as e:                                       # noqa: BLE001  (show it in the panel, keep it in the log)
        import traceback
        traceback.print_exc()
        raise HTTPException(500, f"The cut-out failed: {type(e).__name__}: {e}")
    res["preview"] = f"/api/cutout/{res['token']}.png?canvas=frame&max=1600&fast=1"
    return res


@app.get("/api/cutout/status")
def cutout_status():
    from . import cutout
    return {"msg": cutout.STATUS["msg"], "since": cutout.STATUS["since"], "models": cutout.models_state(),
            "loaded": sorted(cutout.MODELS.loaded), "device": cutout.MODELS.device}


@app.get("/api/cutout/{token}.png")
def cutout_png(token: str, bg: str = "transparent", canvas: str = "crop", max: int = 0, fast: int = 0):  # noqa: A002
    from . import cutout
    if not re.fullmatch(r"[0-9a-f]{12}", token):
        raise HTTPException(400, "Bad cut-out id")
    try:
        data = cutout.png_bytes(token, bg, "frame" if canvas == "frame" else "crop", max_side=max, fast=bool(fast))
    except cutout.CutError as e:
        raise HTTPException(404, str(e))
    return Response(data, media_type="image/png", headers={"Cache-Control": "no-store"})


@app.post("/api/projects/{pid}/cutout/save")
def cutout_save(pid: str, body: dict = Body(...)):
    from . import cutout
    folder = _project_folder(pid)
    bg = str(body.get("bg") or "transparent")
    if bg != "transparent" and bg not in cutout.BACKGROUNDS:
        raise HTTPException(400, "Unknown background")
    try:
        path = cutout.save(folder, str(body.get("token") or ""), bg, "frame" if body.get("canvas") == "frame" else "crop")
    except cutout.CutError as e:
        raise HTTPException(404, str(e))
    HUB.publish({"type": "project", "id": pid, "status": "changed"})
    return {"path": str(path), "file": path.relative_to(folder).as_posix()}


@app.api_route("/media/{pid}/{path:path}", methods=["GET", "HEAD"])
def media(pid: str, path: str, request: Request):
    folder = _project_folder(pid).resolve()
    if path == "__source__":
        data = read_json(folder / "scenes.json") or {}
        target = Path(data.get("source", {}).get("path", ""))
    else:
        target = (folder / path).resolve()
        if folder not in target.parents:
            raise HTTPException(400, "Outside the project folder")
    if not target.is_file():
        raise HTTPException(404, "Not found")
    headers = {"Cache-Control": "public, max-age=31536000, immutable"} if request.query_params.get("v") else {"Cache-Control": "no-cache"}
    return FileResponse(target, headers=headers)


# The interface (built files). Hash-based routing, so index.html is the only page.
if STATIC_DIR.exists():
    app.mount("/", StaticFiles(directory=STATIC_DIR, html=True), name="static")
else:
    @app.get("/")
    def no_ui():
        return Response("The interface has not been built (scenescope/static is missing).", media_type="text/plain")


# ----------------------------------------------------------------------------- start
def _running_info(port: int) -> dict | None:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/status", timeout=1.5) as r:
            d = json.loads(r.read())
            return d if d.get("app") == "SceneScope" else None
    except Exception:                                            # noqa: BLE001
        return None


def _running_instance(port: int) -> bool:
    return _running_info(port) is not None


def _pid_on_port(port: int) -> int | None:
    """Windows: the process listening on the port (netstat; works in every display language)."""
    try:
        out = subprocess.run(["netstat", "-ano", "-p", "tcp"], capture_output=True, text=True, stdin=subprocess.DEVNULL,
                             creationflags=NO_WINDOW, timeout=10).stdout
    except Exception:                                            # noqa: BLE001
        return None
    for line in out.splitlines():
        parts = line.split()
        if len(parts) >= 5 and parts[1].endswith(f":{port}") and parts[2] in ("0.0.0.0:0", "[::]:0") and parts[-1].isdigit():
            return int(parts[-1])
    return None


def _replace_instance(port: int, info: dict) -> None:
    """An older copy is still running (a stuck job keeps it alive): ask it to quit, and end it if it will not."""
    def gone(wait: float) -> bool:
        end = time.time() + wait
        while time.time() < end:
            if not _running_instance(port):
                return True
            time.sleep(0.25)
        return False
    try:
        req = urllib.request.Request(f"http://127.0.0.1:{port}/api/quit", data=b"", method="POST")
        urllib.request.urlopen(req, timeout=2).read()
        if gone(6):
            return
    except Exception:                                            # noqa: BLE001  (older copies have no quit)
        pass
    pid = info.get("pid") or (_pid_on_port(port) if IS_WIN else None)
    if not pid or pid == os.getpid():
        return
    if IS_WIN:
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(pid)], capture_output=True, stdin=subprocess.DEVNULL,
                       creationflags=NO_WINDOW)
    else:
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            pass
    gone(6)


def _free_port(preferred: int) -> int:
    for port in [preferred] + list(range(preferred + 1, preferred + 20)):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            if not IS_WIN:       # like uvicorn: a just-closed copy's lingering connections must not count as "busy"
                s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                s.bind(("127.0.0.1", port))
                return port
            except OSError:
                continue
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _auto_exit_watch(grace_s: float = 90.0):
    """Started from the desktop shortcut: quit once no app window has been open for a while and no job runs."""
    last_seen = time.time()
    while True:
        time.sleep(5)
        busy = any(j.status in ("running", "queued") for j in JOBS.jobs.values())
        if HUB.clients or busy:
            last_seen = time.time()
        elif time.time() - last_seen > grace_s:
            JOBS.shutdown()
            os._exit(0)


def main(port: int = 0, open_window: bool = True, auto_exit: bool = False):
    import uvicorn
    port = port or DEFAULT_PORT
    info = _running_info(port)
    if info and info.get("build") != BUILD:
        print("An older copy of SceneScope is still running - replacing it with this one.", flush=True)
        _replace_instance(port, info)
        info = _running_info(port)
        if info and info.get("build") != BUILD:
            info = None          # could not end it: run this copy on the next free port instead
    if info:
        url = f"http://127.0.0.1:{port}/"
        print(f"SceneScope is already running at {url} - opening a window.")
        if open_window:
            native.open_window(url)
        return
    port = _free_port(port)
    url = f"http://127.0.0.1:{port}/"
    print(f"\n  SceneScope {__version__} is running at {url}\n  Keep this window open while you use the app; close it to quit.\n", flush=True)
    if open_window:
        def opener():
            for _ in range(100):
                if _running_instance(port):
                    break
                time.sleep(0.1)
            how = native.open_window(url)
            print(f"  Opened in {how}.", flush=True)
        threading.Thread(target=opener, daemon=True).start()
    if auto_exit:
        threading.Thread(target=_auto_exit_watch, daemon=True).start()
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")
