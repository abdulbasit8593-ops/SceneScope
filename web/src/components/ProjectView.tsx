import { useWindowVirtualizer } from '@tanstack/react-virtual';
import { memo, useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { api } from '../api';
import { countUp, gsap } from '../anim';
import { go, useDebounced, useWidth, useWindowEvent } from '../hooks';
import { play, stop, usePlayer } from '../player';
import { loadProject, rerun, setLocal, useStore } from '../store';
import type { Job, Project, Scene, Source } from '../types';
import { agentPrompt, clock, copy, duration, media, storageGet, storageSet, toast } from '../util';
import { Lightbox, type LightItem } from './Lightbox';
import { Loading, Spinner } from './Loading';
import { SceneRow, type RowGeo } from './SceneRow';
import { Timeline } from './Timeline';
import { FilterChip, ToggleIcon } from './Toggles';

const APPBAR = 64;
type Filter = 'all' | 'Cut' | 'Jump cut' | 'Transition' | 'speech' | 'silent' | 'described';

export function ProjectView({ id, scene }: { id: string; scene?: number }) {
  const p = useStore((s) => s.projects[id]);
  const err = useStore((s) => s.projectErrors[id]);
  useEffect(() => {
    loadProject(id);
  }, [id]);
  useEffect(() => () => stop(), [id]);

  if (!p) {
    if (err) {
      const unknown = /unknown project/i.test(err);
      return (
        <div className="page">
          <div className="notice bad">
            <mdui-icon-error-outline></mdui-icon-error-outline>
            <div className="notice-body">
              <b>{unknown ? 'This analysis was never saved.' : 'This analysis could not be opened.'}</b>
              <div>
                {unknown
                  ? 'It stopped before its first results were ready, so there is nothing to open. Analyse the video again.'
                  : err}
              </div>
            </div>
            <mdui-button variant="tonal" onClick={() => go('#/')}>
              Back to the library
            </mdui-button>
          </div>
        </div>
      );
    }
    return <Loading label="Opening the analysis…" />;
  }
  return <ProjectBody key={id} p={p} initialScene={scene} />;
}

function geometry(src: Source, compact: boolean, width: number): RowGeo {
  const aspect = src.width / Math.max(1, src.height);
  let vw: number;
  let vh: number;
  if (aspect < 0.95) {
    vw = compact ? 150 : 216;
    vh = Math.round(vw / aspect);
  } else if (aspect > 1.05) {
    vh = compact ? 190 : 264;
    vw = Math.round(vh * aspect);
  } else {
    vw = vh = compact ? 220 : 300;
  }
  const listW = width || 1200;
  const cap = Math.max(150, Math.round(listW * 0.42));
  if (vw > cap) {
    vw = cap;
    vh = Math.round(vw / aspect);
  }
  const h = Math.max(vh, compact ? 236 : 300);
  const detailW = listW - vw - 14;
  const wide = detailW >= 700;
  const thumbH = compact ? (aspect < 1 ? 84 : 56) : aspect < 1 ? 132 : 84; // stacked layout (narrow windows)
  return { h, vw, thumbH, aspect, wide, thumbMax: h - 104, framesW: Math.round(detailW * 0.5) - 24 };
}

function matches(sc: Scene, f: Filter, q: string): boolean {
  if (f === 'speech' && !sc.words.length) return false;
  if (f === 'silent' && sc.words.length) return false;
  if (f === 'described' && !sc.description) return false;
  if ((f === 'Cut' || f === 'Jump cut' || f === 'Transition') && sc.kind !== f) return false;
  if (!q) return true;
  const n = q.replace(/^#/, '');
  if (/^\d+$/.test(n)) return String(sc.n) === n || sc.text.toLowerCase().includes(q);
  return sc.text.toLowerCase().includes(q) || sc.description.toLowerCase().includes(q);
}

function ProjectBody({ p, initialScene }: { p: Project; initialScene?: number }) {
  const compact = useStore((s) => s.compact);
  const hover = useStore((s) => s.hoverPreview);
  const job = useStore((s) => findJob(s.jobs, p));
  const activeN = usePlayer((s) => s.active);
  const [filter, setFilter] = useState<Filter>('all');
  const [query, setQuery] = useState('');
  const q = useDebounced(query.trim().toLowerCase(), 120);
  const [lb, setLb] = useState<{ items: LightItem[]; start: number } | null>(null);
  const [through, setThrough] = useState(() => storageGet('ss.through', true));
  const headRef = useRef<HTMLDivElement>(null);
  const barRef = useRef<HTMLDivElement>(null);
  const listRef = useRef<HTMLDivElement>(null);
  const searchRef = useRef<HTMLElement & { focus: () => void }>(null);
  const width = useWidth(listRef);
  const [offset, setOffset] = useState(0);
  const [barH, setBarH] = useState(100);

  const scenes = useMemo(() => p.scenes.filter((sc) => matches(sc, filter, q)), [p.scenes, filter, q]);
  const geo = useMemo(() => geometry(p.source, compact, width), [p.source, compact, width]);
  const gap = compact ? 12 : 16;
  const rowSize = geo.h + gap;

  useLayoutEffect(() => {
    const measure = () => {
      if (listRef.current) setOffset(Math.round(listRef.current.getBoundingClientRect().top + window.scrollY));
      if (barRef.current) setBarH(barRef.current.offsetHeight);
    };
    measure();
    const ro = new ResizeObserver(measure);
    if (headRef.current) ro.observe(headRef.current);
    if (barRef.current) ro.observe(barRef.current);
    window.addEventListener('resize', measure);
    return () => {
      ro.disconnect();
      window.removeEventListener('resize', measure);
    };
  }, []);

  const virt = useWindowVirtualizer({
    count: scenes.length,
    estimateSize: () => rowSize,
    overscan: 3,
    scrollMargin: offset,
    scrollPaddingStart: APPBAR + barH + 8,
    getItemKey: (i) => scenes[i]?.n ?? i,
  });
  useEffect(() => {
    virt.measure();
  }, [rowSize, virt]);

  // ----- navigation
  const scenesRef = useRef(scenes);
  scenesRef.current = scenes;
  const pendingJump = useRef<number | null>(null);

  const flash = (n: number) => {
    window.setTimeout(() => {
      const el = document.querySelector(`.row[data-n="${n}"] .dcard`);
      if (el) gsap.fromTo(el, { '--flash': 1 }, { '--flash': 0, duration: 1.2, ease: 'power2.out' });
    }, 420);
  };

  const jump = useCallback(
    (n: number, smooth = true) => {
      const idx = scenesRef.current.findIndex((s) => s.n === n);
      if (idx < 0) {
        pendingJump.current = n;
        setFilter('all');
        setQuery('');
        return;
      }
      virt.scrollToIndex(idx, { align: 'start', behavior: smooth ? 'smooth' : 'auto' });
      flash(n);
    },
    [virt],
  );

  useEffect(() => {
    if (pendingJump.current != null && scenes.some((s) => s.n === pendingJump.current)) {
      const n = pendingJump.current;
      pendingJump.current = null;
      requestAnimationFrame(() => jump(n));
    }
  }, [scenes, jump]);

  useEffect(() => {
    if (initialScene && offset) requestAnimationFrame(() => jump(initialScene, false));
    // only once, after the list is placed
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [offset > 0]);

  // ----- frames lightbox
  const frames = useMemo(() => {
    const items: LightItem[] = [];
    const index = new Map<string, number>();
    for (const sc of p.scenes)
      for (const f of sc.frames) {
        index.set(f.id, items.length);
        items.push({
          src: media(p, f.file),
          title: `Scene ${sc.n} · frame ${f.id} · ${clock(f.t)}`,
          sub: sc.text ? `“${sc.text}”` : 'No speech in this scene',
          cut: { pid: p.id, frame: f.id },
        });
      }
    return { items, index };
  }, [p]);

  const onFrame = useCallback((id: string) => setLb({ items: frames.items, start: frames.index.get(id) ?? 0 }), [frames]);

  const openSheets = () =>
    setLb({
      items: p.sheets.map((s, i) => ({
        src: media(p, s.file),
        title: `Contact sheet ${i + 1} of ${p.sheets.length} · scenes ${s.scenes[0]}–${s.scenes[1]}`,
        sub: `${s.frames} frames, exactly as the AI agent sees them`,
      })),
      start: 0,
    });

  // ----- play-through
  const throughRef = useRef(through);
  throughRef.current = through;
  const onEnded = useCallback(
    (n: number) => {
      if (!throughRef.current) return;
      const list = scenesRef.current;
      const i = list.findIndex((s) => s.n === n);
      const next = list[i + 1];
      if (!next) return stop();
      play(next.n);
      virt.scrollToIndex(i + 1, { align: 'auto', behavior: 'smooth' });
    },
    [virt],
  );

  // ----- keyboard
  useWindowEvent('keydown', (e) => {
    if (lb) return;
    const t = e.target as HTMLElement;
    const typing = t.closest('input, textarea, mdui-text-field, [contenteditable]');
    if (e.key === '/' && !typing) {
      e.preventDefault();
      searchRef.current?.focus();
      return;
    }
    if (typing) return;
    if (e.key === 'Escape' && usePlayer.getState().active != null) stop();
    else if (e.key === 'j' || e.key === 'k') {
      const first = Math.floor((window.scrollY + APPBAR + barH + 10 - offset) / rowSize);
      const idx = Math.max(0, Math.min(scenes.length - 1, first + (e.key === 'j' ? 1 : -1)));
      if (scenes[idx]) jump(scenes[idx].n);
    } else if (e.key === ' ' && usePlayer.getState().active != null) {
      const v = document.querySelector<HTMLVideoElement>(`.row[data-n="${usePlayer.getState().active}"] video`);
      if (v) {
        e.preventDefault();
        if (v.paused) v.play();
        else v.pause();
      }
    }
  });

  // ----- what is on screen (for the timeline)
  const y = virt.scrollOffset ?? 0;
  let view: [number, number] | null = null;
  if (scenes.length && offset) {
    const i0 = Math.max(0, Math.min(scenes.length - 1, Math.floor((y + APPBAR + barH - offset) / rowSize)));
    const i1 = Math.max(i0, Math.min(scenes.length - 1, Math.floor((y + window.innerHeight - 1 - offset) / rowSize)));
    view = [scenes[i0].start, scenes[i1].end];
  }

  const counts = useMemo(() => {
    const c = { Cut: 0, 'Jump cut': 0, Transition: 0, speech: 0, silent: 0, described: 0 };
    for (const sc of p.scenes) {
      if (sc.kind in c) c[sc.kind as 'Cut']++;
      if (sc.words.length) c.speech++;
      else c.silent++;
      if (sc.description) c.described++;
    }
    return c;
  }, [p.scenes]);

  const chip = (f: Filter, label: string, n: number) =>
    n > 0 && (
      <FilterChip key={f} selected={filter === f} onToggle={(on) => setFilter(on ? f : 'all')}>
        {label} <span className="chip-n">{n}</span>
      </FilterChip>
    );

  const items = virt.getVirtualItems();

  return (
    <div className="page project">
      <div ref={headRef}>
        <ProjectHeader p={p} job={job} onSheets={openSheets} />
      </div>

      <div className="pbar" ref={barRef}>
        <Timeline p={p} view={view} activeN={activeN} onJump={jump} />
        <div className="pbar-row">
          <mdui-text-field
            ref={searchRef}
            className="psearch"
            variant="outlined"
            placeholder="Search words or scene number   ( / )"
            clearable
            value={query}
            onInput={(e) => setQuery((e.currentTarget as HTMLInputElement).value)}
          >
            <mdui-icon-search slot="icon"></mdui-icon-search>
          </mdui-text-field>
          <div className="chips">
            {chip('Cut', 'Cuts', counts.Cut)}
            {chip('Jump cut', 'Jump cuts', counts['Jump cut'])}
            {chip('Transition', 'Transitions', counts.Transition)}
            {chip('speech', 'Speech', counts.speech)}
            {chip('silent', 'No speech', counts.silent)}
            {chip('described', 'Described', counts.described)}
          </div>
          <span className="spacer" />
          <span className="pcount muted">{scenes.length === p.scenes.length ? `${p.scenes.length} scenes` : `${scenes.length} of ${p.scenes.length}`}</span>
          <ToggleIcon
            selected={through}
            onToggle={(v) => {
              setThrough(v);
              storageSet('ss.through', v);
            }}
            label={through ? 'Play through: on (next scene plays after this one)' : 'Play through: off'}
            on={<mdui-icon-playlist-play></mdui-icon-playlist-play>}
          />
          <ToggleIcon selected={hover} onToggle={(v) => setLocal('hoverPreview', v)} label={hover ? 'Preview on hover: on' : 'Preview on hover: off'} on={<mdui-icon-play-circle-outline></mdui-icon-play-circle-outline>} />
          <ToggleIcon
            selected={compact}
            onToggle={(v) => setLocal('compact', v)}
            label={compact ? 'Compact rows' : 'Comfortable rows'}
            on={<mdui-icon-view-agenda></mdui-icon-view-agenda>}
            off={<mdui-icon-view-day></mdui-icon-view-day>}
          />
        </div>
      </div>

      <div ref={listRef} className="scenes" style={{ height: virt.getTotalSize() }}>
        {offset > 0 &&
          items.map((it) => {
            const sc = scenes[it.index];
            if (!sc) return null;
            return <SceneRow key={sc.n} p={p} sc={sc} top={it.start - virt.options.scrollMargin} geo={geo} onFrame={onFrame} onEnded={onEnded} />;
          })}
        {scenes.length === 0 && (
          <div className="noresults muted">
            No scene matches.{' '}
            <mdui-button
              variant="text"
              onClick={() => {
                setFilter('all');
                setQuery('');
              }}
            >
              Show all
            </mdui-button>
          </div>
        )}
      </div>

      {lb && (
        <Lightbox
          items={lb.items}
          start={lb.start}
          onClose={() => setLb(null)}
          onReveal={(file) => api.reveal(p.id, file).catch((e: Error) => toast(e.message, 'error'))}
        />
      )}
    </div>
  );
}

function findJob(jobs: Record<string, Job>, p: Project): Job | null {
  for (const j of Object.values(jobs)) {
    if ((j.status === 'running' || j.status === 'queued') && (j.projects.includes(p.id) || j.video === p.source.path)) return j;
  }
  return null;
}

// ------------------------------------------------------------------------------------------------ header
const FILE_LABELS: [string, string][] = [
  ['brief', 'AGENT_BRIEF.md (what the AI reads first)'],
  ['transcript', 'Transcript with word times (TXT)'],
  ['words_srt', 'Subtitles, one word each (SRT)'],
  ['captions_srt', 'Captions, 2-4 words (SRT)'],
  ['words_json', 'Words with times (JSON)'],
  ['audio_original', 'Audio, original track'],
  ['audio_wav', 'Audio, WAV'],
  ['audio_mp3', 'Audio, MP3'],
  ['timeline', 'DaVinci Resolve timeline (FCPXML)'],
  ['markers', 'Resolve markers (EDL)'],
  ['cuts_csv', 'Scene list (CSV)'],
  ['kit_beats', 'Flow kit beats (kit_beats.py)'],
  ['overview', 'Overview image'],
  ['scenes_json', 'All data (scenes.json)'],
];

const ProjectHeader = memo(function ProjectHeader({ p, job, onSheets }: { p: Project; job: Job | null; onSheets: () => void }) {
  const st = p.stats;
  const src = p.source;
  const statsRef = useRef<HTMLDivElement>(null);
  const tokens = Math.round((p.sheets.length * 1500 + p.scenes.length * 30 + 600) / 100) * 100;

  useLayoutEffect(() => {
    statsRef.current?.querySelectorAll<HTMLElement>('[data-count]').forEach((el) => countUp(el, Number(el.dataset.count), Number(el.dataset.dec || 0)));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [p.id]);

  const reveal = (file?: string) => api.reveal(p.id, file).catch((e: Error) => toast(e.message, 'error'));
  const tr = p.transcription || {};

  return (
    <section className="phead">
      <div className="phead-main">
        <div className="phead-text">
          <h1 className="headline">{src.name}</h1>
          <div className="muted small mono phead-path" title={p.folder} onClick={() => reveal()}>
            {p.folder}
          </div>
          <div className="phead-meta muted">
            {duration(src.duration)} · {src.width}×{src.height} · {Math.round(src.fps * 100) / 100} fps
            {src.has_audio ? ` · ${src.audio_codec} ${Math.round(src.audio_rate / 100) / 10} kHz` : ' · no audio'}
            {tr.model ? ` · ${tr.model}${tr.aligned ? ` + ${(tr.aligner || 'forced alignment').replace(/ \(.*\)$/, '')}` : ''} on ${String(tr.device || '').toUpperCase()}` : ''}
          </div>
        </div>
        <div className="phead-actions">
          <mdui-button variant="filled" onClick={() => copy(agentPrompt(p), 'Prompt copied. Paste it into Claude Code, Antigravity or Gemini.')}>
            <mdui-icon-smart-toy slot="icon"></mdui-icon-smart-toy>
            Copy AI prompt
          </mdui-button>
          <mdui-button variant="tonal" onClick={() => reveal()}>
            <mdui-icon-folder-open slot="icon"></mdui-icon-folder-open>
            Open folder
          </mdui-button>
          <mdui-dropdown placement="bottom-end">
            <mdui-button slot="trigger" variant="outlined">
              <mdui-icon-insert-drive-file slot="icon"></mdui-icon-insert-drive-file>
              Files
            </mdui-button>
            <mdui-menu>
              {FILE_LABELS.filter(([k]) => p.files[k]).map(([k, label]) => (
                <mdui-menu-item key={k} onClick={() => reveal(p.files[k])}>
                  {label}
                </mdui-menu-item>
              ))}
              <mdui-divider></mdui-divider>
              <mdui-menu-item onClick={() => reveal('sheets')}>Contact sheets folder</mdui-menu-item>
              <mdui-menu-item onClick={() => reveal('frames')}>AI frames folder</mdui-menu-item>
              {p.clips?.count ? <mdui-menu-item onClick={() => reveal('clips')}>Preview clips folder</mdui-menu-item> : null}
              {p.cutouts ? <mdui-menu-item onClick={() => reveal('cutouts')}>Cut-outs folder ({p.cutouts})</mdui-menu-item> : null}
            </mdui-menu>
          </mdui-dropdown>
          <mdui-dropdown placement="bottom-end">
            <mdui-button-icon slot="trigger" aria-label="Redo a step" title="Redo a step">
              <mdui-icon-refresh></mdui-icon-refresh>
            </mdui-button-icon>
            <mdui-menu>
              <mdui-menu-item onClick={() => rerun(p.id, ['transcribe'], 'Transcription')}>Transcribe again</mdui-menu-item>
              <mdui-menu-item onClick={() => rerun(p.id, ['frames', 'sheets'], 'Frames and sheets')}>Pick frames and sheets again</mdui-menu-item>
              <mdui-menu-item onClick={() => rerun(p.id, ['audio'], 'Audio export')}>Export audio again</mdui-menu-item>
              <mdui-menu-item onClick={() => rerun(p.id, ['clips'], 'Preview clips')}>Make preview clips again</mdui-menu-item>
              <mdui-divider></mdui-divider>
              <mdui-menu-item onClick={() => rerun(p.id, null, 'Full analysis')}>Analyse everything again</mdui-menu-item>
            </mdui-menu>
          </mdui-dropdown>
        </div>
      </div>

      <div className="stats" ref={statsRef}>
        <Stat n={st.scenes} label="scenes" />
        <Stat n={st.cuts} label="cuts" cls="k-cut" />
        <Stat n={st.jump_cuts} label="jump cuts" cls="k-jump" />
        {st.transitions > 0 && <Stat n={st.transitions} label="transitions" cls="k-trans" />}
        <Stat n={st.avg_scene_s} dec={2} label="s per scene" />
        <Stat n={st.words || 0} label="words" />
        <Stat n={st.ai_frames} label="AI frames" />
        <button className="stat stat-btn" onClick={onSheets} disabled={!p.sheets.length} title="See the contact sheets the AI reads">
          <b data-count={p.sheets.length}>{p.sheets.length}</b>
          <span>
            contact sheets <mdui-icon-photo-library></mdui-icon-photo-library>
          </span>
        </button>
        <div className="stat tokens" title="Approximate cost for an AI agent to read the whole video: the brief plus every contact sheet">
          <b>≈{(tokens / 1000).toFixed(tokens < 10000 ? 1 : 0)}k</b>
          <span>tokens for the whole video</span>
        </div>
      </div>

      {(job || p.status === 'processing') && (
        <div className="notice info">
          <Spinner size={28} />
          <div className="notice-body">
            <b>{job ? job.stage_label || 'Working' : 'Analysis still running'}</b>
            <div className="muted small">{job?.msg || 'Scenes appear as soon as they are ready; captions and clips follow.'}</div>
            {job && <mdui-linear-progress value={job.overall} max={1}></mdui-linear-progress>}
          </div>
        </div>
      )}
      {!job && p.status === 'incomplete' && (
        <div className="notice warn">
          <mdui-icon-warning-amber></mdui-icon-warning-amber>
          <div className="notice-body">
            <b>This analysis stopped before the end.</b>
            <div className="small">Everything shown here is usable; missing steps can be run again.</div>
          </div>
          <mdui-button variant="tonal" onClick={() => rerun(p.id, null, 'Full analysis')}>
            Analyse again
          </mdui-button>
        </div>
      )}
      {tr.timing_note && (
        <div className="notice warn">
          <mdui-icon-warning-amber></mdui-icon-warning-amber>
          <div>{tr.timing_note}</div>
        </div>
      )}
      {tr.error && (
        <div className="notice warn">
          <mdui-icon-warning-amber></mdui-icon-warning-amber>
          <div>
            <b>Speech was not transcribed.</b> {tr.error}
          </div>
        </div>
      )}
      {p.errors.length > 0 && (
        <div className="notice bad">
          <mdui-icon-error-outline></mdui-icon-error-outline>
          <div>
            <b>Some steps had problems</b>
            {p.errors.map((e, i) => (
              <div key={i} className="small">
                {e}
              </div>
            ))}
          </div>
        </div>
      )}
      {!p.video_exists && (
        <div className="notice warn">
          <mdui-icon-warning-amber></mdui-icon-warning-amber>
          <div>The original video was moved or deleted. The analysis and preview clips still work; re-running steps needs the video.</div>
        </div>
      )}
    </section>
  );
});

function Stat({ n, label, cls, dec = 0 }: { n: number; label: string; cls?: string; dec?: number }) {
  return (
    <div className={`stat${cls ? ` ${cls}` : ''}`}>
      <b data-count={n} data-dec={dec}>
        {n.toLocaleString(undefined, { minimumFractionDigits: dec, maximumFractionDigits: dec })}
      </b>
      <span>{label}</span>
    </div>
  );
}
