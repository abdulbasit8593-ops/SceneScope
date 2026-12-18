import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { api } from '../api';
import { gsap } from '../anim';
import type { CutResult } from '../types';
import { storageGet, storageSet, toast } from '../util';
import { Spinner } from './Loading';
import { FilterChip, Segmented } from './Toggles';

/** Which frame to cut: project id + AI frame id ("23a"). */
export interface CutTarget {
  pid: string;
  frame: string;
}

type Pt = [number, number, 0 | 1];
type Level = 'auto' | 'medium' | 'small';
type Style = 'auto' | 'real' | 'toon';
type View = 'frame' | 'checker' | 'white' | 'black' | 'green';

/** What the user asked for. base "subject": clicks add to / take from the main subject. */
interface Ask {
  base: '' | 'subject';
  points: Pt[];
  box: number[] | null;
  text: string;
  pick: number | null;
  level: Level;
}
const SUBJECT: Ask = { base: 'subject', points: [], box: null, text: '', pick: null, level: 'auto' };
const SELECT: Ask = { base: '', points: [], box: null, text: '', pick: null, level: 'auto' };

export interface Cut {
  target: CutTarget | null;
  ask: Ask;
  res: CutResult | null;
  busy: boolean;
  status: string;
  error: string;
  style: Style;
  view: View;
  hover: number | null;
  saved: string[];
  run: (a: Ask) => void;
  click: (x: number, y: number, how: 'new' | 'add' | 'remove') => void;
  drawBox: (b: number[]) => void;
  undo: () => void;
  setStyle: (s: Style) => void;
  setView: (v: View) => void;
  setHover: (n: number | null) => void;
  save: (bg?: string, canvas?: string) => void;
  copyImage: () => void;
}

/** All the cut-out state for one lightbox. A new frame starts over with its main subject. */
export function useCut(target: CutTarget | null): Cut {
  const client = useMemo(() => Math.random().toString(36).slice(2), []);
  const seq = useRef(0);
  const [ask, setAsk] = useState<Ask>(SUBJECT);
  const [res, setRes] = useState<CutResult | null>(null);
  const [busy, setBusy] = useState(false);
  const [status, setStatus] = useState('');
  const [error, setError] = useState('');
  const [hover, setHover] = useState<number | null>(null);
  const [saved, setSaved] = useState<string[]>([]);
  const [style, setStyleState] = useState<Style>(() => storageGet('ss.cutStyle', 'auto'));
  const [view, setViewState] = useState<View>(() => storageGet('ss.cutView', 'frame'));
  const live = useRef({ target, style, ask, res });
  live.current = { target, style, ask, res };

  const run = useCallback(
    async (next: Ask, st?: Style) => {
      const t = live.current.target;
      if (!t) return;
      const my = ++seq.current;
      setAsk(next);
      setBusy(true);
      setError('');
      try {
        const r = await api.cutout(t.pid, { frame: t.frame, ...next, style: st ?? live.current.style, client, seq: my, people: true });
        if (my !== seq.current || r.superseded) return;
        setRes(r);
      } catch (e) {
        if (my === seq.current) setError((e as Error).message);
      } finally {
        if (my === seq.current) setBusy(false);
      }
    },
    [client],
  );

  // a new frame: start over with the main subject (and stop showing the last frame's cut)
  const key = target ? `${target.pid}/${target.frame}` : '';
  useEffect(() => {
    setRes(null);
    setSaved([]);
    setError('');
    if (key) run(SUBJECT);
    else seq.current++;
  }, [key, run]);

  // while it works: what it is doing (downloading a model, finding the characters...)
  useEffect(() => {
    if (!busy) {
      setStatus('');
      return;
    }
    let alive = true;
    const tick = async () => {
      try {
        const s = await api.cutoutStatus();
        if (alive) setStatus(s.msg);
      } catch {
        /* the cut itself reports errors */
      }
    };
    const t = window.setInterval(tick, 500);
    tick();
    return () => {
      alive = false;
      window.clearInterval(t);
    };
  }, [busy]);

  const click = useCallback(
    (x: number, y: number, how: 'new' | 'add' | 'remove') => {
      const a = live.current.ask;
      const pt: Pt = [round(x), round(y), how === 'remove' ? 0 : 1];
      if (how === 'new') run({ ...SELECT, points: [pt] });
      else run({ ...a, points: [...a.points, pt].slice(-12), level: 'auto' });
    },
    [run],
  );

  const drawBox = useCallback((b: number[]) => run({ ...SELECT, box: b.map(round) }), [run]);

  const undo = useCallback(() => {
    const a = live.current.ask;
    if (a.points.length > (a.base === 'subject' ? 0 : 1)) run({ ...a, points: a.points.slice(0, -1) });
    else if (a.base !== 'subject') run(SUBJECT);
  }, [run]);

  const setStyle = useCallback(
    (s: Style) => {
      setStyleState(s);
      storageSet('ss.cutStyle', s);
      if (live.current.target) run(live.current.ask, s);
    },
    [run],
  );

  const setView = useCallback((v: View) => {
    setViewState(v);
    storageSet('ss.cutView', v);
  }, []);

  const save = useCallback(async (bg = 'transparent', canvas = 'crop') => {
    const { target: t, res: r } = live.current;
    if (!t || !r) return;
    try {
      const out = await api.cutoutSave(t.pid, { token: r.token, bg, canvas });
      setSaved((s) => [out.file, ...s.filter((f) => f !== out.file)].slice(0, 6));
      toast(`Saved ${out.file}`);
    } catch (e) {
      toast(`Could not save: ${(e as Error).message}`, 'error');
    }
  }, []);

  const copyImage = useCallback(async () => {
    const r = live.current.res;
    if (!r) return;
    try {
      const blob = fetch(`/api/cutout/${r.token}.png?canvas=crop`).then((x) => {
        if (!x.ok) throw new Error(x.statusText);
        return x.blob();
      });
      await navigator.clipboard.write([new ClipboardItem({ 'image/png': blob })]);
      toast('Cut-out copied. Paste it into any app.');
    } catch (e) {
      toast(`Could not copy the picture: ${(e as Error).message}`, 'error');
    }
  }, []);

  return { target, ask, res, busy, status, error, style, view, hover, saved, run, click, drawBox, undo, setStyle, setView, setHover, save, copyImage };
}

const round = (v: number) => Math.round(Math.min(1, Math.max(0, v)) * 10000) / 10000;

// ------------------------------------------------------------------------------------------------ the picture
/** The frame with the cut-out laid over it. Click a character, Shift+click to add, right-click to leave out,
 *  drag to draw a box. */
export function CutCanvas({ cut, src, alt }: { cut: Cut; src: string; alt: string }) {
  const wrap = useRef<HTMLDivElement>(null);
  const start = useRef<{ x: number; y: number; cx: number; cy: number; btn: number; shift: boolean; alt: boolean } | null>(null);
  const [drag, setDrag] = useState<number[] | null>(null);
  const r = cut.res;
  const shown = r;

  const pos = (e: React.PointerEvent) => {
    const b = wrap.current!.getBoundingClientRect();
    return [Math.min(1, Math.max(0, (e.clientX - b.left) / b.width)), Math.min(1, Math.max(0, (e.clientY - b.top) / b.height))];
  };
  const down = (e: React.PointerEvent) => {
    if (e.button !== 0 && e.button !== 2) return;
    e.stopPropagation();
    wrap.current?.setPointerCapture(e.pointerId);
    const [x, y] = pos(e);
    start.current = { x, y, cx: e.clientX, cy: e.clientY, btn: e.button, shift: e.shiftKey, alt: e.altKey };
  };
  const move = (e: React.PointerEvent) => {
    const s = start.current;
    if (!s || s.btn !== 0) return;
    if (Math.hypot(e.clientX - s.cx, e.clientY - s.cy) < 6 && !drag) return;
    const [x, y] = pos(e);
    setDrag([Math.min(s.x, x), Math.min(s.y, y), Math.max(s.x, x), Math.max(s.y, y)]);
  };
  const up = (e: React.PointerEvent) => {
    const s = start.current;
    start.current = null;
    if (!s) return;
    e.stopPropagation();
    if (drag) {
      setDrag(null);
      if (drag[2] - drag[0] > 0.01 && drag[3] - drag[1] > 0.01) cut.drawBox(drag);
      return;
    }
    cut.click(s.x, s.y, s.btn === 2 || s.alt ? 'remove' : s.shift ? 'add' : 'new');
  };

  const box = cut.ask.box ?? (cut.ask.pick || cut.ask.text ? r?.box : null);
  return (
    <div
      ref={wrap}
      className={`cut-wrap view-${cut.view}${shown ? ' has-cut' : ''}${cut.busy ? ' busy' : ''}`}
      onPointerDown={down}
      onPointerMove={move}
      onPointerUp={up}
      onContextMenu={(e) => e.preventDefault()}
      onClick={(e) => e.stopPropagation()}
    >
      <img className="lb-img cut-frame" src={src} alt={alt} draggable={false} />
      {shown && <img className="cut-preview" src={shown.preview} alt="" draggable={false} />}
      <svg className="cut-marks" viewBox="0 0 1 1" preserveAspectRatio="none" aria-hidden="true">
        {r?.people.map((p) => (
          <rect
            key={p.n}
            className={`cut-person${cut.hover === p.n || cut.ask.pick === p.n ? ' on' : ''}`}
            x={p.box[0]}
            y={p.box[1]}
            width={p.box[2] - p.box[0]}
            height={p.box[3] - p.box[1]}
          />
        ))}
        {box && <rect className="cut-box" x={box[0]} y={box[1]} width={box[2] - box[0]} height={box[3] - box[1]} />}
        {drag && <rect className="cut-drag" x={drag[0]} y={drag[1]} width={drag[2] - drag[0]} height={drag[3] - drag[1]} />}
      </svg>
      {r?.people.map((p) => (
        <button
          key={p.n}
          className={`cut-badge${cut.ask.pick === p.n ? ' on' : ''}`}
          style={{ left: `${p.box[0] * 100}%`, top: `${p.box[1] * 100}%` }}
          title={`Cut out character ${p.n}`}
          onPointerDown={(e) => e.stopPropagation()}
          onPointerUp={(e) => e.stopPropagation()}
          onClick={(e) => {
            e.stopPropagation();
            cut.run({ ...SELECT, pick: p.n });
          }}
          onMouseEnter={() => cut.setHover(p.n)}
          onMouseLeave={() => cut.setHover(null)}
        >
          {p.n}
        </button>
      ))}
      {cut.ask.points.map((p, i) => (
        <i key={i} className={`cut-pt ${p[2] ? 'keep' : 'drop'}`} style={{ left: `${p[0] * 100}%`, top: `${p[1] * 100}%` }}>
          {p[2] ? '+' : '−'}
        </i>
      ))}
      {cut.busy && (
        <div className="cut-busy">
          <Spinner size={40} />
        </div>
      )}
    </div>
  );
}

// ------------------------------------------------------------------------------------------------ the panel
export function CutPanel({ cut, onClose, onReveal }: { cut: Cut; onClose: () => void; onReveal: (file?: string) => void }) {
  const el = useRef<HTMLElement>(null);
  const [text, setText] = useState('');
  const r = cut.res;
  const a = cut.ask;
  const oneClick = a.base === '' && a.points.length === 1 && a.points[0][2] === 1 && !a.box && !a.pick && !a.text;

  useLayoutEffect(() => {
    if (el.current) gsap.fromTo(el.current, { x: 24, autoAlpha: 0 }, { x: 0, autoAlpha: 1, duration: 0.28, ease: 'power2.out' });
  }, []);

  const find = () => {
    const t = text.trim();
    if (t) cut.run({ ...SELECT, text: t });
  };

  return (
    <aside ref={el} className="cut-panel" onClick={(e) => e.stopPropagation()} aria-label="Cut out">
      <div className="cut-head">
        <mdui-icon-content-cut></mdui-icon-content-cut>
        <b>Cut out</b>
        <span className="spacer" />
        <mdui-button-icon onClick={cut.undo} disabled={cut.busy || (a.base === 'subject' && !a.points.length)} aria-label="Undo (Ctrl+Z)" title="Undo (Ctrl+Z)">
          <mdui-icon-undo></mdui-icon-undo>
        </mdui-button-icon>
        <mdui-button-icon onClick={onClose} aria-label="Done (Esc)" title="Done (Esc)">
          <mdui-icon-close></mdui-icon-close>
        </mdui-button-icon>
      </div>
      <p className="cut-hint">
        <b>Click</b> a character to cut it out. <b>Shift</b>+click adds a part it missed, <b>right-click</b> leaves a part out, <b>drag</b> draws a box.
      </p>

      <section className="cut-sec">
        <div className="cut-label">What</div>
        <div className="cut-chips">
          <FilterChip selected={a.base === 'subject'} onToggle={() => cut.run(SUBJECT)}>
            Main subject
          </FilterChip>
          {r?.people.map((p) => (
            <span key={p.n} onMouseEnter={() => cut.setHover(p.n)} onMouseLeave={() => cut.setHover(null)}>
              <FilterChip selected={a.pick === p.n} onToggle={(on) => cut.run(on ? { ...SELECT, pick: p.n } : SUBJECT)}>
                Character {p.n}
              </FilterChip>
            </span>
          ))}
        </div>
        <mdui-text-field
          variant="outlined"
          className="cut-text"
          placeholder="Or type it: girl in red"
          value={text}
          clearable
          onInput={(e) => setText((e.currentTarget as HTMLInputElement).value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter') find();
          }}
        >
          <mdui-button-icon slot="end-icon" onClick={find} aria-label="Find it" disabled={!text.trim()}>
            <mdui-icon-search></mdui-icon-search>
          </mdui-button-icon>
        </mdui-text-field>
        {oneClick && (
          <div className="cut-row">
            <span className="muted small">Size</span>
            <Segmented
              value={a.level}
              options={[
                ['auto', 'Whole'],
                ['medium', 'Part'],
                ['small', 'Detail'],
              ]}
              onChange={(v) => cut.run({ ...a, level: v as Level })}
            />
          </div>
        )}
      </section>

      <section className="cut-sec">
        <div className="cut-label">Edges</div>
        <Segmented
          value={cut.style}
          options={[
            ['auto', 'Auto'],
            ['real', 'Real footage'],
            ['toon', 'Cartoon'],
          ]}
          onChange={(v) => cut.setStyle(v as Style)}
        />
      </section>

      <section className="cut-sec">
        <div className="cut-label">Check it on</div>
        <Segmented
          value={cut.view}
          options={[
            ['frame', 'Frame'],
            ['checker', 'Clear'],
            ['white', 'White'],
            ['black', 'Black'],
            ['green', 'Green'],
          ]}
          onChange={(v) => cut.setView(v as View)}
        />
      </section>

      <div className="cut-status" aria-live="polite">
        {cut.busy ? (
          <>
            <Spinner size={26} />
            <span>{cut.status || 'Working…'}</span>
          </>
        ) : cut.error ? (
          <span className="bad">{cut.error}</span>
        ) : r ? (
          <span className="muted">
            {r.mode === 'subject' ? 'Main subject' : 'Selection'} · {r.style === 'toon' ? 'cartoon' : 'real-footage'} edges
            {r.auto_style ? ' (auto)' : ''} · {r.secs < 10 ? r.secs.toFixed(1) : Math.round(r.secs)} s on {r.device === 'cuda' ? 'the GPU' : 'the CPU'} ·{' '}
            {r.source === 'video' ? `${r.size[0]}×${r.size[1]} from the video` : 'from the 768 px frame (video missing)'}
          </span>
        ) : null}
      </div>
      {r?.note && !cut.busy && <div className="cut-note">{r.note}</div>}

      <div className="cut-actions">
        <mdui-button variant="filled" disabled={!r || cut.busy} onClick={() => cut.save()}>
          <mdui-icon-save slot="icon"></mdui-icon-save>
          Save PNG
        </mdui-button>
        <mdui-button variant="tonal" disabled={!r || cut.busy} onClick={cut.copyImage}>
          <mdui-icon-content-copy slot="icon"></mdui-icon-content-copy>
          Copy
        </mdui-button>
        <mdui-dropdown placement="top-end">
          <mdui-button-icon slot="trigger" disabled={!r || cut.busy} aria-label="More ways to save" title="More ways to save">
            <mdui-icon-more-vert></mdui-icon-more-vert>
          </mdui-button-icon>
          <mdui-menu>
            <mdui-menu-item onClick={() => cut.save('white')}>Save on white</mdui-menu-item>
            <mdui-menu-item onClick={() => cut.save('black')}>Save on black</mdui-menu-item>
            <mdui-menu-item onClick={() => cut.save('green')}>Save on green screen</mdui-menu-item>
            <mdui-menu-item onClick={() => cut.save('transparent', 'frame')}>Save at frame size (for compositing)</mdui-menu-item>
          </mdui-menu>
        </mdui-dropdown>
      </div>

      {cut.saved.length > 0 && (
        <div className="cut-saved">
          {cut.saved.map((f) => (
            <button key={f} className="cut-file mono" onClick={() => onReveal(f)} title="Show in folder">
              <mdui-icon-check></mdui-icon-check>
              {f}
            </button>
          ))}
          <mdui-button variant="text" onClick={() => onReveal('cutouts')}>
            <mdui-icon-folder-open slot="icon"></mdui-icon-folder-open>
            Open the cut-outs folder
          </mdui-button>
        </div>
      )}
    </aside>
  );
}
