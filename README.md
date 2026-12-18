# SceneScope

**Local-first video analysis studio and CLI that converts any video into a compact, AI-agent-ready package.**

![Python 3.10-3.13](https://img.shields.io/badge/Python-3.10--3.13-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/Backend-FastAPI-009688?logo=fastapi&logoColor=white)
![React 19](https://img.shields.io/badge/Frontend-React%2019%20%2B%20TypeScript-61DAFB?logo=react&logoColor=black)
![CUDA & CPU](https://img.shields.io/badge/Runtime-CUDA%20%7C%20CPU-76B900?logo=nvidia&logoColor=white)
![Local Only](https://img.shields.io/badge/Privacy-100%25%20Local-4B5563)

SceneScope eliminates repetitive frame-grabbing and transcription when inspecting videos with humans or multimodal AI agents (such as Claude Code, Gemini, or Antigravity). For each video, it detects every shot boundary with a three-detector ensemble, selects the sharpest representative keyframes, packs them onto labeled ~1.1 MP contact sheets, extracts frame-aligned audio, transcribes speech with NVIDIA Parakeet TDT 0.6B, tightens every word boundary via CTC forced alignment, exports a DaVinci Resolve timeline, renders per-scene preview clips, and supports full-resolution interactive character cutouts — all running locally with no cloud API keys required.

A typical 3-minute video becomes one structured `AGENT_BRIEF.md` plus ~10 contact sheets (~15–25k tokens total instead of frame-by-frame polling), ready to browse in the desktop web app or query via CLI.

---

## Key Capabilities

- **Three-Detector Shot Boundary Ensemble:** Combines **TransNetV2** (48×27 sliding 100-frame windows for cuts, dissolves, and fades), **OmniShotCut v1.5** (named transitions such as slides, wipes, and pushes), and **PySceneDetect** `AdaptiveDetector` (jump-cut candidates). Candidates must pass a 75th-percentile block-change stickiness test to reject flashes and caption swaps, followed by HSV histogram + grayscale layout correlation to distinguish **Cut** vs. **Jump cut** vs. **Transition**.
- **Adaptive Keyframe Selection & Contact Sheets:** Picks 1 frame for static shots and up to `max_frames_per_scene` (default `4`) when visual drift or duration warrants it, skipping transition spans and cut-edge frames while scoring typicality minus Laplacian sharpness variance. Packs ~15–18 labeled tiles onto `~1.1 MP` JPEG contact sheets (keeping each scene's frames together) with color-coded boundary bars, plus a 10-column `overview.jpg`.
- **Frame-Aligned Audio Extraction:** Outputs optional lossless stream copy (`_audio_original.*`, falling back to `.mka`), uncompressed WAV (`pcm_s16le` or `pcm_s24le` for high-res sources), and 320 kbps MP3, compensating for audio/video start-time offsets via FFmpeg `adelay`/`atrim`.
- **ONNX Speech Transcription & Forced Word Alignment:** Runs **NVIDIA Parakeet TDT 0.6B v2** (English) or **v3** (25 European languages) through ONNX Runtime (20 s windows, 3 s overlap; CUDA on NVIDIA GPUs, `int8` on CPU) so Windows needs no NeMo toolkit. A second pass runs **CTC Viterbi forced alignment** on a 20 ms grid using **MMS-300m** (default, multilingual) or **wav2vec2-base-960h** (English fallback) with `num2words` normalization and calibrated boundary-bias correction (~25 ms mean error, 76% within one 30 fps frame).
- **Smart Phrase Captioning:** Generates word-level `_words.srt`, dynamic-programming 2–4 unit `_captions.srt` (keeps compound terms and number+noun pairs intact, avoids trailing function words, respects sentence breaks and pauses), `_words.json`, and `transcript.txt`.
- **DaVinci Resolve & NLE Exports:** Produces an **FCPXML v1.9** timeline (one `asset-clip` per scene with markers and spoken-word notes), a color-coded **Resolve Marker EDL** (`Blue` cut, `Yellow` jump cut, `Green` transition, `Cream` start), and a CSV cut sheet — all at constant-frame-rate exact indices.
- **Single-Pass Preview Clips:** Encodes 540p-short-side per-scene MP4 clips in one FFmpeg pass by forcing keyframes on exact scene boundaries (using a balanced binary-tree `eq(n,...)` filter expression to avoid FFmpeg's expression-depth limit) via `h264_nvenc` or `libx264`.
- **Full-Resolution Character & Subject Cut-Out:** Available in the lightbox UI and via CLI (`scenescope cutout`). Pairs **Grounding DINO Base** (auto-detecting `person. animal.` boxes and free-text prompts) and **SAM 2.1 Hiera Large** (point/box/multi-mask selection) with **BiRefNet dynamic matting** (real footage) or **ToonOut** (cartoons/anime, selected automatically via a flat-color/texture heuristic). Masks out touching neighbors, applies blur-fusion foreground color decontamination to remove halos, and exports cropped or full-frame PNGs on transparent, white, black, grey, or green backgrounds.
- **Batch Take Timing CLI (`scenescope words`):** Loads Parakeet and the forced aligner once across multiple short clips and emits JSON word timings without writing files beside the videos (designed for automated take-verification workflows such as FlowPilot).
- **Desktop Web App & Live Agent Sync:** FastAPI server bound strictly to `127.0.0.1` (default port `8765`) with `LocalOnly` Host/Origin middleware, single-instance build-fingerprint auto-replacement, Edge/Chrome `--app=` window launch, optional 90 s idle auto-exit, and a virtualized React 19 + Material Design 3 (`mdui`) UI. Analysis runs in an isolated worker subprocess communicating solely via files (no stdin/stdout pipe deadlocks on Windows). A background filesystem watcher pushes SSE updates whenever an external agent runs `scenescope analyze` or `scenescope describe`.

---

## Architecture

```mermaid
flowchart TB
    subgraph clients["Clients and Entry Points"]
        ui["React 19 + mdui SPA (Edge/Chrome App Mode or Browser)"]
        cli["CLI Wrappers (scenescope.bat / scenescope.sh)"]
        agents["AI Agents and Pipelines (Claude Code, Gemini, FlowPilot)"]
    end

    subgraph server["Local FastAPI Server (127.0.0.1:8765)"]
        guard["LocalOnly Middleware (Host and Origin Check)"]
        api["REST API, /media Server, and SSE Hub (/api/events)"]
        jm["JobManager (Sequential Queue and Log Tailer)"]
        watch["Disk Watcher (library.json and scenes.json mtime)"]
        native["Desktop Glue (Tkinter Picker, Reveal, App Window)"]
        cutout["Cut-Out Engine (In-Process, LRU Cache, 8m Idle Unload)"]
    end

    subgraph ipc["File-Backed Worker IPC (data/jobs/job-id)"]
        ipcf["job.json, events.jsonl, cancel, worker.log"]
    end

    subgraph worker["Isolated Worker Subprocess (scenescope.worker)"]
        wk["Worker Loop (worker.py and Heartbeat)"]
        pipe["Pipeline Orchestrator (pipeline.py)"]
        takes["Batch Take Timer (takes.py)"]
        ffmpeg["FFmpeg and ffprobe"]
        ml["PyTorch CUDA/CPU + ONNX Runtime + Transformers"]
    end

    subgraph storage["Local Storage and Model Caches"]
        hf["models/ (Hugging Face and Torch Hub)"]
        data["data/ (library.json, settings.json, uploads/, projects/)"]
        pkg["Package Folder (video_scenescope/)"]
    end

    ui -->|"HTTP REST and SSE"| guard
    guard --> api
    agents -->|"Subprocess"| cli
    agents -.->|"Reads Brief and Sheets"| pkg
    cli -->|"analyze / frames / zoom"| pipe
    cli -->|"words"| takes
    cli -->|"cutout"| cutout
    cli -->|"describe / list / info"| pkg
    cli -->|"list"| data

    api --> jm
    api --> native
    api --> cutout
    api --> data
    api --> pkg
    watch -->|"1.5s poll"| data
    watch -->|"1.5s poll"| pkg
    watch -->|"SSE refresh"| api

    jm -->|"Release GPU"| cutout
    jm -->|"Write job.json / cancel"| ipcf
    ipcf -->|"Tail events.jsonl / log"| jm
    ipcf <-->|"Read / Append / Heartbeat"| wk
    wk --> pipe

    pipe --> ffmpeg
    pipe --> ml
    takes --> ffmpeg
    takes --> ml
    cutout --> ffmpeg
    cutout --> ml

    ml -->|"Load Weights"| hf
    pipe -->|"Atomic Write + Checkpoints"| pkg
    pipe -->|"Upsert Index"| data
    cutout -->|"Save cutouts/*.png"| pkg

    classDef client fill:#0b6e99,stroke:#084c6b,color:#ffffff
    classDef srv fill:#1f6f54,stroke:#144937,color:#ffffff
    classDef wrk fill:#6b4c9a,stroke:#483269,color:#ffffff
    classDef ipccls fill:#b45309,stroke:#78350f,color:#ffffff
    classDef store fill:#374151,stroke:#1f2937,color:#ffffff

    class ui,cli,agents client
    class guard,api,jm,watch,native,cutout srv
    class pipe,takes,ffmpeg,ml,wk wrk
    class ipcf ipccls
    class hf,data,pkg store
```

---

## End-to-End Video Processing Pipeline

```mermaid
flowchart LR
    subgraph s1["1. Ingest"]
        direction TB
        src["Source Video"]
        probe["ffprobe (CFR fps, rotation, audio offset)"]
        small["Decode Small RGB (160x90 or 90x160)"]
        src --> probe --> small
    end

    subgraph s2["2. Shot Detection (Cached)"]
        direction TB
        tn["TransNetV2 (48x27, 100f window)"]
        osc["OmniShotCut v1.5 (Transitions)"]
        psd["PySceneDetect (AdaptiveDetector)"]
        merge["Merge Votes + Jump Test + Same-Scene"]
        tn --> merge
        osc --> merge
        psd --> merge
    end

    subgraph s3["3. Keyframes and Audio"]
        direction TB
        fplan["Plan 1-4 Picks (Drift + Sharpness)"]
        fext["Extract Frames (768px) + Thumbs (320px)"]
        ckpt1["Checkpoint Save (scenes.json)"]
        aud["Extract Audio (Copy, WAV, MP3)"]
        fplan --> fext --> ckpt1 --> aud
    end

    subgraph s4["4. Speech and Alignment"]
        direction TB
        pcm["16 kHz Mono Float32 (Synced)"]
        asr["Parakeet TDT 0.6B (ONNX, 20s / 3s overlap)"]
        aln["CTC Viterbi Align (MMS-300m / wav2vec2)"]
        caps["Captions (words.srt, captions.srt, transcript.txt)"]
        ckpt2["Assign Words + Save"]
        pcm --> asr --> aln --> caps --> ckpt2
    end

    subgraph s5["5. Packaging and Exports"]
        direction TB
        sheets["Contact Sheets (~1.1 MP) + overview.jpg"]
        tl["FCPXML v1.9 + Marker EDL + cuts.csv"]
        clips["Preview Clips (NVENC / x264, 540p)"]
        brief["AGENT_BRIEF.md + kit_beats.py + scenes.json"]
        sheets --> brief
        tl --> brief
        clips --> brief
    end

    probe --> tn
    probe --> osc
    probe --> psd
    small --> merge
    merge --> fplan
    small -.-> fplan
    ckpt1 --> pcm
    ckpt2 --> sheets
    ckpt2 --> tl
    ckpt2 --> clips

    classDef stg1 fill:#0b6e99,stroke:#084c6b,color:#ffffff
    classDef stg2 fill:#6b4c9a,stroke:#483269,color:#ffffff
    classDef stg3 fill:#1f6f54,stroke:#144937,color:#ffffff
    classDef stg4 fill:#b45309,stroke:#78350f,color:#ffffff
    classDef stg5 fill:#374151,stroke:#1f2937,color:#ffffff

    class src,probe,small stg1
    class tn,osc,psd,merge stg2
    class fplan,fext,ckpt1,aud stg3
    class pcm,asr,aln,caps,ckpt2 stg4
    class sheets,tl,clips,brief stg5
```

- **Resilience & Partial Reruns:** Detector outputs are cached in `<package>/.cache/` (keyed by file size, mtime, and frame count). `scenes.json` is saved after keyframe extraction, after transcription, and on completion; canceling mid-run marks the project `incomplete` while still writing `AGENT_BRIEF.md` and preserving prior scene `description`/`notes`/`register` fields on re-detection. Any subset of steps (`cuts,frames,audio,transcribe,sheets,timeline,clips`) can be re-run without redoing the rest.
- **GPU Memory Coordination:** When a new analysis job starts, `JobManager` calls `cutout.release_gpu()` so the worker receives full VRAM. If a user triggers a cutout during an active analysis (or hits CUDA OOM), the cutout engine automatically falls back to CPU (with a 180 s cooldown after OOM) and notifies the UI.

---

## Package Schema (`scenescope/1`)

```mermaid
erDiagram
    LIBRARY ||--o{ PROJECT : "indexes by sha1 id"
    PROJECT ||--|| SOURCE_VIDEO : "probes"
    PROJECT ||--|{ SCENE : "segments into"
    PROJECT ||--o{ WORD : "contains timed"
    PROJECT ||--o{ SHEET : "packs"
    PROJECT ||--o{ EXPORT_FILE : "generates"
    SCENE ||--o{ FRAME : "selects 1 to N"
    SCENE }o--o{ WORD : "indexes by midpoint"
    FRAME ||--o{ CUTOUT : "exports PNG"
    SHEET ||--o{ FRAME : "displays tiles"

    LIBRARY {
        string id PK
        string name
        string folder
        string status
        int scenes
        int words
    }
    PROJECT {
        string schema
        string status
        string folder
        json stats
        json detection
        json transcription
    }
    SOURCE_VIDEO {
        string path
        string fps_fraction
        int frames
        int width
        int height
        float duration
        bool has_audio
        bool vfr
    }
    SCENE {
        int n PK
        int start_frame
        int end_frame
        float start
        float duration
        string kind
        string detail
        float confidence
        string clip
        string description
        string register
    }
    FRAME {
        string id PK
        int frame
        float t
        string file
        string thumb
        int sheet
    }
    WORD {
        string w
        float start
        float end
        string src
    }
    SHEET {
        string file PK
        int frames
        json scenes
    }
    CUTOUT {
        string file PK
        string style
        string bg
        string canvas
    }
    EXPORT_FILE {
        string key PK
        string filename
    }
```

### What Lands in `<video>_scenescope/`

| Path | Description |
|---|---|
| `AGENT_BRIEF.md` | Agent entry document: source specs, edit/speech stats, reading guide, ready-to-run CLI commands, and full scene table |
| `scenes.json` | Complete structured package (`schema: "scenescope/1"`) |
| `sheets/sheet_01.jpg ...` | Labeled ~1.1 MP contact sheets (`#12b 0:21.4`, color bar = boundary type); `zoom_*.jpg` created on demand |
| `frames/s012a.jpg ...` | Extracted AI frames (default 768 px long side); `frames/extra/` holds on-demand `scenescope frames` outputs |
| `thumbs/s012a.jpg ...` | 320 px UI thumbnails |
| `overview.jpg` | 10-column human overview grid (one thumbnail per scene) |
| `clips/scene_001.mp4 ...` | Frame-exact 540p preview MP4 per scene |
| `cutouts/s023a_cut1.png ...` | Saved full-resolution cutouts (created when running cutout via UI or CLI) |
| `transcript.txt` | Sentence blocks (`## start-end: ...`) followed by `start<TAB>end<TAB>word` lines |
| `<stem>_words.srt` | One subtitle entry per spoken word |
| `<stem>_captions.srt` | Readable 2–4 unit phrase captions |
| `<stem>_words.json` | Word timings and transcription metadata as JSON |
| `<stem>_audio_original.*` | Original audio stream copied bit-for-bit |
| `<stem>_audio.wav` / `.mp3` | Frame-aligned PCM WAV (16/24-bit) and optional 320 kbps MP3 |
| `<stem>_timeline.fcpxml` | DaVinci Resolve FCPXML v1.9 timeline (one clip + marker per scene) |
| `<stem>_markers.edl` | DaVinci Resolve colored timeline markers EDL |
| `<stem>_cuts.csv` | Spreadsheet export of scenes, timecodes, detectors, and spoken words |
| `kit_beats.py` | `TEARDOWN_STATS` / `TEARDOWN_BEATS` Python skeleton populated with timestamps, text, descriptions, and registers |
| `.cache/` | Cached raw detector outputs (`transnet_scores.npy`, `omnishotcut.json`, `pyscenedetect.json`, `cuts_meta.json`) |

---

## Repository Structure

```text
SceneScope/
├── README.md
├── requirements.txt             # Python deps (PyTorch & ONNX Runtime installed per-GPU by setup)
├── setup.bat / setup.sh         # Automated installer (.venv, FFmpeg check, CUDA/CPU wheels, model prefetch)
├── start.bat / start.sh         # Launches the desktop app window (Windows uses --auto-exit via pythonw)
├── scenescope.bat / scenescope.sh # CLI wrapper for terminals and AI agents
├── scenescope/
│   ├── __init__.py              # Package version (1.0.0) and vendor/ sys.path wiring
│   ├── __main__.py              # CLI entrypoint (11 subcommands)
│   ├── config.py                # Paths, HF/Torch cache env vars, DEFAULT_SETTINGS
│   ├── server.py                # FastAPI app, LocalOnly middleware, JobManager, SSE Hub, disk watcher
│   ├── worker.py                # Isolated job subprocess with file-backed IPC & heartbeat
│   ├── pipeline.py              # Step orchestrator, checkpoints, GPU cleanup, partial reruns
│   ├── cuts.py                  # TransNetV2 + OmniShotCut + PySceneDetect ensemble & merge
│   ├── frames.py                # Keyframe planner/extractor, contact sheets, overview grid
│   ├── audio.py                 # Synced audio extraction (copy/WAV/MP3) and 16 kHz speech reader
│   ├── transcribe.py            # NVIDIA Parakeet TDT 0.6B via onnx-asr (windowed + overlap)
│   ├── align.py                 # CTC Viterbi forced aligner (MMS-300m / wav2vec2) + num2words
│   ├── captions.py              # DP phrase captioner + SRT/JSON/transcript writers
│   ├── clips.py                 # Single-pass keyframe-forced FFmpeg preview clip encoder
│   ├── timeline.py              # FCPXML v1.9, Resolve marker EDL, and CSV writers
│   ├── package.py               # scenes.json, AGENT_BRIEF.md, and kit_beats.py builders
│   ├── cutout.py                # BiRefNet / ToonOut / SAM 2.1 / Grounding DINO cutout engine
│   ├── extra.py                 # On-demand extra scene frames strip & zoomed contact sheets
│   ├── takes.py                 # Batch word-timing helper for short clips (scenescope words)
│   ├── library.py               # Lock-file-protected data/library.json index
│   ├── native.py                # Native Tkinter picker, OS file reveal, Edge/Chrome app launcher
│   ├── doctor.py                # Environment diagnostic report (Python, FFmpeg, CUDA, ORT, models)
│   ├── util.py                  # ffprobe/ffmpeg helpers, balanced frames_expr, timecodes, Progress
│   ├── assets/                  # App icons (scenescope.ico, scenescope.png)
│   └── static/                  # Prebuilt React/Vite frontend bundle (served when Node.js is absent)
├── vendor/
│   ├── README.md
│   └── omnishotcut/             # Vendored OmniShotCut v1.5 pure-Python inference code (MIT)
└── web/                         # Frontend source (React 19, TypeScript, Vite 8, mdui, GSAP, Zustand)
    ├── index.html
    ├── package.json
    ├── package-lock.json
    ├── tsconfig.json
    ├── vite.config.ts
    └── src/
        ├── App.tsx, main.tsx, api.ts, store.ts, types.ts, util.ts
        ├── anim.ts, hooks.ts, mdui.ts, player.ts, styles.css, env.d.ts
        └── components/          # AppBar, CutOut, DropOverlay, JobCard, Library, Lightbox,
                                 # Loading, NewAnalysis, ProjectView, SceneRow, SettingsDialog,
                                 # Timeline, Toggles
```

---

## CLI & API Reference

### CLI Commands

Invoke via `"%SCENESCOPE_HOME%\scenescope.bat"` (Windows) or `./scenescope.sh` (Linux/macOS):

| Command | Purpose | Key Flags |
|---|---|---|
| `serve` *(default)* | Launch the local FastAPI server and desktop window | `--port`, `--no-window`, `--auto-exit` |
| `analyze <video...>` | Run the full or partial analysis pipeline | `--out`, `--language {en,multi}`, `--no-transcribe`, `--no-clips`, `--fast-timing`, `--steps` |
| `frames <folder>` | Extract extra frames + strip sheet into `frames/extra/` | `--scene N` *(req)*, `--count 6`, `--size 1024` |
| `zoom <folder>` | Build a high-detail zoomed contact sheet (up to 24 tiles) | `--scenes 12-18` or `3,7,9` *(req)* |
| `describe <folder>` | Save scene descriptions/registers (updates `AGENT_BRIEF.md` & `kit_beats.py`) | `--scene N --text "..." --register "..."`, or `--batch FILE` (`-` for stdin; JSON or `12: text`) |
| `cutout [folder]` | Export a character/subject cutout PNG into `cutouts/` | `--scene`, `--frame`, `--time`, `--image`, `--people`, `--pick`, `--point`, `--remove`, `--box`, `--prompt`, `--level`, `--style`, `--bg`, `--full-frame` |
| `words <clip...>` | Batch-transcribe and force-align short clips (models load once) | `--json OUT`, `--language {en,multi}`, `--fast-timing` |
| `list` | List all indexed projects in `data/library.json` | — |
| `info <folder>` | Print a one-paragraph summary of a package or video | — |
| `doctor` | Output JSON diagnostics (Python, FFmpeg, GPU, ORT, encoder, models, disk) | — |
| `prefetch` | Pre-download AI models into `models/` | `--languages en,multi`, `--no-cutout` |

<details>
<summary><strong>Example CLI Workflows</strong></summary>

```bat
"%SCENESCOPE_HOME%\scenescope.bat" analyze "<VIDEO_DIR>\ad.mp4"
"%SCENESCOPE_HOME%\scenescope.bat" zoom "<VIDEO_DIR>\ad_scenescope" --scenes 12-18
"%SCENESCOPE_HOME%\scenescope.bat" frames "<VIDEO_DIR>\ad_scenescope" --scene 12 --count 6
"%SCENESCOPE_HOME%\scenescope.bat" describe "<VIDEO_DIR>\ad_scenescope" --batch descriptions.json
"%SCENESCOPE_HOME%\scenescope.bat" cutout "<VIDEO_DIR>\ad_scenescope" --frame 23a --people
"%SCENESCOPE_HOME%\scenescope.bat" cutout "<VIDEO_DIR>\ad_scenescope" --frame 23a --pick 2 --style auto
"%SCENESCOPE_HOME%\scenescope.bat" cutout "<VIDEO_DIR>\ad_scenescope" --time 0:41.2 --prompt "the girl in red"
"%SCENESCOPE_HOME%\scenescope.bat" words take1.mp4 take2.mp4 --json words.json
```

</details>

### Local HTTP API (`http://127.0.0.1:8765`)

All endpoints are guarded by `LocalOnly` middleware (rejects non-loopback `Host` headers and cross-origin write requests).

| Method & Route | Description |
|---|---|
| `GET /api/status` | App version, code build fingerprint, PID, settings, and system info |
| `GET /api/system` | On-demand full `doctor` report |
| `GET /api/settings`, `PUT /api/settings` | Read or update `data/settings.json` |
| `POST /api/quit` | Gracefully shuts down running workers and exits (used for instance replacement) |
| `GET /api/projects`, `GET /api/projects/{pid}`, `DELETE /api/projects/{pid}` | List library, load project `scenes.json` (and attach mtime watcher), or forget entry (files remain on disk) |
| `POST /api/projects/{pid}/scenes/{n}` | Update `description`, `notes`, or `register` and regenerate `AGENT_BRIEF.md` / `kit_beats.py` |
| `POST /api/projects/{pid}/rerun` | Queue a full or partial-step rerun for an existing project |
| `POST /api/projects/{pid}/reveal` | Open the package folder or select a file in Explorer/Finder/file manager |
| `POST /api/pick`, `POST /api/check-path`, `PUT /api/upload?name=...` | Native OS file picker, path validation, and drag-and-drop streaming upload to `data/uploads/` |
| `POST /api/jobs`, `GET /api/jobs`, `POST /api/jobs/{jid}/cancel`, `GET /api/jobs/{jid}/log` | Submit, inspect, cancel (graceful via `cancel` file, hard-kill after 15 s), or read worker log tail |
| `GET /api/events` | Server-Sent Events stream (`hello`, `job`, `library`, `project`, `system`, plus 15 s keepalive pings) |
| `POST /api/projects/{pid}/cutout`, `GET /api/cutout/status` | Compute a cutout (supersedes stale clicks via `client`/`seq`) and query loaded model state |
| `GET /api/cutout/{token}.png`, `POST /api/projects/{pid}/cutout/save` | Fetch preview/rendered PNG (`bg`, `canvas`, `max`, `fast`) or persist into `cutouts/` |
| `GET\|HEAD /media/{pid}/{path}` | Serve project artifacts (or `__source__` for the original video) with path-traversal protection |

---

## Prerequisites & Setup

- **Python:** 3.10–3.13 (3.12 recommended).
- **FFmpeg & ffprobe:** On `PATH`, in `<SCENESCOPE_DIR>/ffmpeg/bin/`, or installed via `winget` (`setup.bat` installs `Gyan.FFmpeg` automatically on Windows).
- **GPU (recommended):** NVIDIA GPU with driver `>= 580` (CUDA 13 / `cu130`) or `>= 528` on Windows / `>= 525` on Linux (CUDA 12 / `cu126`). CPU-only mode works automatically without an NVIDIA GPU.
- **Disk Space:** ~8–10 GB free for `.venv` (PyTorch + ONNX Runtime) and cached Hugging Face / Torch models.
- **Node.js (developers only):** Not required to run the app (a prebuilt frontend bundle ships in `scenescope/static/`). Required only if modifying `web/`.

### Windows

```bat
git clone https://github.com/abdulbasit8593-ops/SceneScope.git "<SCENESCOPE_DIR>"
cd /d "<SCENESCOPE_DIR>"
setup.bat
```

`setup.bat` creates `.venv/`, detects your NVIDIA driver to install matching PyTorch and ONNX Runtime builds, installs `requirements.txt`, prefetches the AI models into `models/`, sets `SCENESCOPE_HOME`, creates a **SceneScope** desktop shortcut, and runs `scenescope doctor`.

Launch via the desktop shortcut or `start.bat` (auto-exits 90 s after all browser windows close and no jobs are queued/running), or run `scenescope.bat` with no arguments to keep the server log visible in a console.

### Linux & macOS

```bash
git clone https://github.com/abdulbasit8593-ops/SceneScope.git SceneScope
cd SceneScope
./setup.sh
./start.sh
```

Export `SCENESCOPE_HOME="$PWD"` in your shell profile if external agents invoke the CLI by environment variable. On Linux/macOS, install FFmpeg via your package manager (`brew install ffmpeg` or `sudo apt install ffmpeg`).

### Frontend Development

```bash
cd web
npm install
npm run dev      # Vite dev server on http://127.0.0.1:5173 (proxies /api and /media to :8765)
npm run build    # Outputs production bundle into ../scenescope/static
```

---

## Configuration

SceneScope requires **no API keys or `.env` file**. Runtime settings are stored in `data/settings.json` (created automatically with defaults from `scenescope/config.py`):

| Key | Default | Options / Notes |
|---|---|---|
| `output` | `"next_to_video"` | `"next_to_video"` (`<video>_scenescope/`) or `"library"` (`data/projects/<stem>_<hash>/`) |
| `transcribe` | `true` | Enable NVIDIA Parakeet transcription |
| `language` | `"en"` | `"en"` (Parakeet v2) or `"multi"` (Parakeet v3, 25 European languages) |
| `precise_timing` | `true` | Run CTC Viterbi forced-alignment pass |
| `aligner` | `"mms"` | `"mms"` (MMS-300m, multilingual, default) or `"w2v"` (wav2vec2-base-960h, English only) |
| `audio_formats` | `["original", "wav"]` | Any combination of `"original"`, `"wav"`, `"mp3"` |
| `frames` | `true` | Stored in `DEFAULT_SETTINGS` (pipeline extracts keyframes unless omitted via `--steps`) |
| `frame_size` | `768` | Long side of extracted AI frames (px) |
| `max_frames_per_scene` | `4` | Upper bound on frames picked per scene |
| `clips` | `true` | Encode per-scene 540p preview MP4 clips |
| `timeline` | `true` | Export FCPXML, marker EDL, and CSV |
| `jump_cuts` | `true` | Enable PySceneDetect + jump-cut candidate verification |
| `hover_preview` | `true` | Silently preview scene clips on hover in the UI |

Model cache paths default to `models/huggingface` (`HF_HOME`) and `models/torch` (`TORCH_HOME`) unless already set in your environment. UI preferences (`ss.theme`, `ss.hoverPreview`, `ss.compact`) are persisted in browser `localStorage`.

---

## Measured Accuracy Benchmarks

**Word-boundary alignment** (measured on 160 human-labeled TIMIT sentences, 1,362 words; both start and end boundaries counted):

| Method | Mean Error | Within 20 ms | Within 1 Frame (33 ms @ 30 fps) | Within 50 ms | Within 100 ms |
|---|---:|---:|---:|---:|---:|
| Parakeet TDT 0.6B raw timestamps | 66 ms | 20% | 33% | 46% | 77% |
| + MMS-300m aligner *(default)* | 25 ms | 50% | 76% | 89% | 99% |
| + wav2vec2-base-960h *(English only)* | 30 ms | 43% | 67% | 84% | 98% |

*(Held-out half after bias calibration: 26.9 ms mean error for MMS, 31.5 ms for wav2vec2.)*

**Cut-out edge matting:** On 8 ToonOut anime test images with ground-truth alpha mattes, ToonOut achieved 99.8% pixel accuracy (worst 99.5%) versus 97.7% (worst 87%) for the real-footage BiRefNet matting model, with 4× lower edge error — motivating the automatic real-vs-cartoon style selector (overridable manually).

---

## Notes on Excluded Data & Models

The following directories and binaries are intentionally excluded from Git and created or downloaded locally during setup/runtime:

- **`models/` (~5.95 GB+):** Downloaded automatically by `setup.bat` / `setup.sh` (`scenescope prefetch`) or on first use:
  - `uva-cv-lab/OmniShotCut_v1.5` (transition detector, ~210 MB) + ResNet-18 backbone in `models/torch/` (~47 MB)
  - `istupakov/parakeet-tdt-0.6b-v2-onnx` (or `v3` for `--languages multi`) via `onnx-asr`
  - `MahmoudAshraf/mms-300m-1130-forced-aligner` (~1.2 GB) and/or `facebook/wav2vec2-base-960h` (~360 MB)
  - `ZhengPeng7/BiRefNet_dynamic-matting` (~0.45 GB, pinned commit), `joelseytre/toonout` (~0.89 GB + pinned `ZhengPeng7/BiRefNet` code), `facebook/sam2.1-hiera-large` (~0.90 GB, pinned commit), and `IDEA-Research/grounding-dino-base` (~0.93 GB, pinned commit)
- **`.venv/` and `web/node_modules/`:** Local Python and Node environments.
- **`data/`:** Local runtime library (`library.json`), settings (`settings.json`), server log (`scenescope.log`), job folders (`jobs/`), dropped uploads (`uploads/`), and library-mode outputs (`projects/`).
- **`ffmpeg/`:** Optional local FFmpeg binaries if placed inside the repo folder instead of `PATH`.
- **`*_scenescope/`:** Generated per-video analysis folders, preview clips, and `.cache/` detector outputs.
- **Note on `vendor/omnishotcut/`:** Contains pure-Python inference code only (no compiled binaries), bundled from [UVA-Computer-Vision-Lab/OmniShotCut](https://github.com/UVA-Computer-Vision-Lab/OmniShotCut) (commit `40ecf12a`, MIT License) so installation does not require `git`.
- **Note on `scenescope/static/`:** Contains only the active compiled Vite UI bundle (`index.html`, JS, CSS, and self-hosted Roboto fonts) so the app runs out of the box without Node.js. Rebuild via `cd web && npm install && npm run build`.

---

## Credits & Third-Party Licenses

- **Shot Detection:** TransNetV2 (MIT) · OmniShotCut v1.5 (MIT, vendored in `vendor/omnishotcut/`) · PySceneDetect (BSD-3-Clause)
- **Speech & Alignment:** NVIDIA Parakeet TDT 0.6B v2/v3 (CC-BY-4.0) via `onnx-asr` (MIT) · MMS-300m Forced Aligner (CC-BY-NC-4.0) · `wav2vec2-base-960h` (Apache-2.0)
- **Character Cut-Out:** BiRefNet Dynamic Matting (MIT) · ToonOut (MIT) · SAM 2.1 Hiera Large (Apache-2.0) · Grounding DINO Base (Apache-2.0)
- **Media & Backend:** FFmpeg · FastAPI · Uvicorn · PyTorch · ONNX Runtime · Hugging Face Transformers
- **Frontend:** React 19 · TypeScript · Vite · mdui (Material Design 3, MIT) · GSAP · TanStack Virtual · Zustand · `@banegasn/m3-loading-indicator` (MIT)
