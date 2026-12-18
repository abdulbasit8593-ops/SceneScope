import { memo, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { play, setPreview, stop, usePlayer } from '../player';
import { saveScene, useStore } from '../store';
import type { Project, Scene, Word } from '../types';
import { clock, copy, KIND_CLASS, media, sceneForAgent, sceneWords, toast, wordAt } from '../util';
import { Spinner } from './Loading';

export interface RowGeo {
  h: number; // row height
  vw: number; // video card width
  thumbH: number; // AI-frame thumbnail height in the stacked (narrow) layout
  aspect: number; // width / height of the video
  wide: boolean; // details card wide enough for two columns (text | frames)
  thumbMax: number; // tallest a frame may be in the two-column layout
  framesW: number; // width available to the frames column
}

/** Biggest thumbnail height that fits n frames in the frames column (1-3 rows). */
function fitThumbs(n: number, g: RowGeo): { h: number; perRow: number } {
  let best = { h: 40, perRow: n };
  for (let rows = 1; rows <= Math.min(3, n); rows++) {
    const perRow = Math.ceil(n / rows);
    const byH = (g.thumbMax - (rows - 1) * 8) / rows;
    const byW = (g.framesW - (perRow - 1) * 8) / (perRow * g.aspect);
    const h = Math.floor(Math.min(byH, byW));
    if (h > best.h) best = { h, perRow };
  }
  return best;
}

interface Props {
  p: Project;
  sc: Scene;
  top: number;
  geo: RowGeo;
  onFrame: (frameId: string) => void;
  onEnded: (n: number) => void;
}

const KIND_TEXT: Record<string, string> = { Start: 'Start', Cut: 'Cut', 'Jump cut': 'Jump cut', Transition: 'Transition' };

export const SceneRow = memo(function SceneRow({ p, sc, top, geo, onFrame, onEnded }: Props) {
  const active = usePlayer((s) => s.active === sc.n);
  const previewing = usePlayer((s) => s.preview === sc.n);
  const hoverOn = useStore((s) => s.hoverPreview);
  const words = useMemo(() => sceneWords(p, sc), [p, sc]);
  const [cur, setCur] = useState(-1);
  const curRef = useRef(-1);
  const hoverTimer = useRef<number | undefined>(undefined);
  const canPlay = !!sc.clip || p.video_exists;

  useEffect(
    () => () => {
      window.clearTimeout(hoverTimer.current);
      if (usePlayer.getState().preview === sc.n) setPreview(null);
    },
    [sc.n],
  );

  useEffect(() => {
    if (!active && curRef.current !== -1) {
      curRef.current = -1;
      setCur(-1);
    }
  }, [active]);

  const onTime = (t: number) => {
    const i = wordAt(words, t);
    if (i !== curRef.current) {
      curRef.current = i;
      setCur(i);
    }
  };

  const enter = () => {
    if (!hoverOn || !canPlay || usePlayer.getState().active === sc.n) return;
    window.clearTimeout(hoverTimer.current);
    hoverTimer.current = window.setTimeout(() => setPreview(sc.n), 350);
  };
  const leave = () => {
    window.clearTimeout(hoverTimer.current);
    if (usePlayer.getState().preview === sc.n) setPreview(null);
  };

  const kindClass = KIND_CLASS[sc.kind] || 'k-cut';
  const fit = geo.wide ? fitThumbs(Math.max(1, sc.frames.length), geo) : { h: geo.thumbH, perRow: sc.frames.length };
  const th = fit.h;
  const tw = Math.round(th * geo.aspect);
  const poster = media(p, sc.poster || sc.frames[0]?.file);

  return (
    <div className="row" style={{ transform: `translateY(${top}px)`, height: geo.h }} data-n={sc.n}>
      <mdui-card
        variant="filled"
        className={`vcard${active ? ' playing' : ''}`}
        style={{ width: geo.vw }}
        onMouseEnter={enter}
        onMouseLeave={leave}
      >
        {poster ? <img className="poster" src={poster} alt="" decoding="async" loading="lazy" draggable={false} /> : <div className="poster none" />}
        {(active || previewing) && canPlay && (
          <ScenePlayer p={p} sc={sc} mode={active ? 'play' : 'preview'} onTime={active ? onTime : undefined} onEnded={() => onEnded(sc.n)} />
        )}
        <span className="v-num">{sc.n}</span>
        {!active && (
          <>
            <span className={`v-kind ${kindClass}`}>{KIND_TEXT[sc.kind] || sc.kind}</span>
            <div className="v-foot">
              <span className="mono">{clock(sc.start)}</span>
              <span className="mono">{sc.duration.toFixed(2)} s</span>
            </div>
            {canPlay && (
              <mdui-button-icon variant="filled" className="v-play" onClick={() => play(sc.n)} aria-label={`Play scene ${sc.n}`}>
                <mdui-icon-play-arrow></mdui-icon-play-arrow>
              </mdui-button-icon>
            )}
          </>
        )}
      </mdui-card>

      <mdui-card variant="outlined" className={geo.wide ? 'dcard wide' : 'dcard'}>
        <div className="d-head">
          <span className="d-title">Scene {sc.n}</span>
          <span className="d-time mono">
            {clock(sc.start)} → {clock(sc.end)}
          </span>
          <span className="d-dur muted">{sc.duration.toFixed(2)} s</span>
          <span
            className={`d-kind ${kindClass}`}
            title={sc.kind === 'Start' ? 'First scene' : `Found by ${sc.found_by.join(' + ')}, confidence ${Math.round(sc.confidence * 100)}%`}
          >
            <i />
            {sc.label}
          </span>
          {sc.register && <span className="d-reg">{sc.register}</span>}
          <span className="spacer" />
          {active && (
            <mdui-button-icon onClick={stop} aria-label="Stop" title="Stop (Esc)">
              <mdui-icon-stop></mdui-icon-stop>
            </mdui-button-icon>
          )}
          <mdui-button-icon onClick={() => copy(sceneForAgent(p, sc), `Scene ${sc.n} copied for your AI`)} aria-label="Copy for AI" title="Copy this scene for an AI chat">
            <mdui-icon-content-copy></mdui-icon-content-copy>
          </mdui-button-icon>
        </div>

        <Captions words={words} cur={cur} active={active} onWord={(w) => play(sc.n, w.start)} />

        <div className="d-frames">
          <div className="d-label">
            Frames for the AI <span className="muted">· {sc.frames.length}</span>
          </div>
          <div className="d-strip" style={geo.wide ? { width: fit.perRow * (tw + 8) - 8 } : undefined}>
            {sc.frames.map((f) => (
              <button
                key={f.id}
                className="fthumb"
                style={{ height: th, width: tw }}
                onClick={() => onFrame(f.id)}
                title={`${f.id} at ${clock(f.t)}${f.sheet ? ` · on contact sheet ${f.sheet}` : ''} · click to enlarge`}
              >
                <img src={media(p, tw > 200 ? f.file : f.thumb)} alt={f.id} loading="lazy" decoding="async" draggable={false} />
                <span className="fthumb-cap mono">{tw >= 96 ? `${f.id} · ${clock(f.t, 1)}` : f.id}</span>
              </button>
            ))}
          </div>
        </div>

        <Description p={p} sc={sc} />
      </mdui-card>
    </div>
  );
});

// ------------------------------------------------------------------------------------------------ video
function ScenePlayer({
  p,
  sc,
  mode,
  onTime,
  onEnded,
}: {
  p: Project;
  sc: Scene;
  mode: 'play' | 'preview';
  onTime?: (t: number) => void;
  onEnded: () => void;
}) {
  const ref = useRef<HTMLVideoElement>(null);
  const [shown, setShown] = useState(false);
  const [waiting, setWaiting] = useState(true);
  const offset = sc.clip ? sc.start : 0;
  const src = sc.clip ? media(p, sc.clip) : `${p.base}__source__#t=${sc.start.toFixed(3)},${sc.end.toFixed(3)}`;
  const seek = usePlayer((s) => (s.seek && s.seek.n === sc.n ? s.seek : null));
  const timeCb = useRef(onTime);
  useLayoutEffect(() => {
    timeCb.current = onTime;
  });

  // Karaoke: follow the exact presented frame (requestVideoFrameCallback), not the 4 Hz timeupdate event.
  useEffect(() => {
    const v = ref.current;
    if (!v || mode !== 'play') return;
    let id = 0;
    let alive = true;
    const rvfc = 'requestVideoFrameCallback' in v;
    const tick = () => {
      if (!alive) return;
      timeCb.current?.(v.currentTime + offset);
      id = rvfc ? v.requestVideoFrameCallback(tick) : requestAnimationFrame(tick);
    };
    tick();
    const onSeek = () => timeCb.current?.(v.currentTime + offset);
    v.addEventListener('seeked', onSeek);
    return () => {
      alive = false;
      if (rvfc) v.cancelVideoFrameCallback(id);
      else cancelAnimationFrame(id);
      v.removeEventListener('seeked', onSeek);
    };
  }, [mode, offset]);

  useEffect(() => {
    const v = ref.current;
    if (!v || !seek) return;
    const go = () => {
      v.currentTime = Math.max(0, Math.min(seek.t - offset, (v.duration || 1e9) - 0.05));
      v.play().catch(() => {});
    };
    if (v.readyState >= 1) go();
    else v.addEventListener('loadedmetadata', go, { once: true });
  }, [seek, offset]);

  useEffect(() => {
    const v = ref.current;
    if (!v) return;
    v.muted = mode === 'preview';
    if (mode === 'play') {
      v.controls = true;
      v.loop = false;
      if (!usePlayer.getState().seek) v.currentTime = sc.clip ? 0 : sc.start; // a hover preview may have been mid-way: start the scene from its first frame
      v.play().catch(() => {});
    }
  }, [mode, sc.clip, sc.start]);

  return (
    <>
      <video
        ref={ref}
        className={`pv${shown ? ' shown' : ''}`}
        src={src}
        autoPlay
        muted={mode === 'preview'}
        loop={mode === 'preview'}
        playsInline
        preload="auto"
        disablePictureInPicture
        onPlaying={() => {
          setShown(true);
          setWaiting(false);
        }}
        onWaiting={() => setWaiting(true)}
        onEnded={() => mode === 'play' && onEnded()}
        onError={() => {
          if (mode === 'play') toast(`Scene ${sc.n} could not be played`, 'error');
          setWaiting(false);
        }}
      />
      {waiting && <Spinner size={36} className="pv-spin" />}
    </>
  );
}

// ------------------------------------------------------------------------------------------------ captions
const Captions = memo(function Captions({ words, cur, active, onWord }: { words: Word[]; cur: number; active: boolean; onWord: (w: Word) => void }) {
  const box = useRef<HTMLDivElement>(null);

  useEffect(() => {
    // keep the spoken word visible inside the captions box (never scrolls the page)
    const b = box.current;
    if (!b || cur < 0) return;
    const el = b.querySelector<HTMLElement>(`[data-i="${cur}"]`);
    if (!el) return;
    const top = el.offsetTop - b.offsetTop;
    if (top < b.scrollTop || top + el.offsetHeight > b.scrollTop + b.clientHeight) b.scrollTop = top - b.clientHeight / 3;
  }, [cur]);

  return (
    <div className="d-caps">
      <div className="d-label">
        Captions <span className="muted">· {words.length ? `${words.length} words` : 'no speech'}</span>
      </div>
      <div className={`d-words${active ? ' live' : ''}`} ref={box}>
        {words.length === 0 && <span className="muted nosp">Nothing is said in this scene.</span>}
        {words.map((w, i) => (
          <span
            key={i}
            data-i={i}
            className={i === cur ? 'w cur' : active && cur > i ? 'w past' : 'w'}
            onClick={() => onWord(w)}
            title={`${clock(w.start, 3)} – ${clock(w.end, 3)}`}
          >
            {w.w}
          </span>
        ))}
      </div>
    </div>
  );
});

// ------------------------------------------------------------------------------------------------ description
function Description({ p, sc }: { p: Project; sc: Scene }) {
  const [editing, setEditing] = useState(false);
  const [text, setText] = useState(sc.description);
  const [saving, setSaving] = useState(false);
  const field = useRef<HTMLElement & { focus: () => void }>(null);

  useEffect(() => {
    if (!editing) setText(sc.description);
  }, [sc.description, editing]);
  useEffect(() => {
    if (editing) requestAnimationFrame(() => field.current?.focus());
  }, [editing]);

  const save = async () => {
    setSaving(true);
    try {
      await saveScene(p.id, sc.n, { description: text.trim() });
      setEditing(false);
    } catch (e) {
      toast(`Not saved: ${(e as Error).message}`, 'error');
    } finally {
      setSaving(false);
    }
  };

  if (editing) {
    return (
      <div className="d-desc editing">
        <mdui-text-field
          ref={field}
          variant="outlined"
          label="What happens in this scene"
          value={text}
          rows={2}
          autosize
          max-rows={4}
          onInput={(e) => setText((e.currentTarget as HTMLInputElement).value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) save();
            if (e.key === 'Escape') {
              e.stopPropagation();
              setEditing(false);
            }
          }}
        ></mdui-text-field>
        <div className="d-desc-actions">
          <mdui-button variant="text" onClick={() => setEditing(false)}>
            Cancel
          </mdui-button>
          <mdui-button variant="tonal" onClick={save} disabled={saving}>
            {saving ? <Spinner slot="icon" size={16} /> : null}
            Save
          </mdui-button>
        </div>
      </div>
    );
  }
  return (
    <div className="d-desc" onDoubleClick={() => setEditing(true)}>
      <div className="d-label">
        Description
        <mdui-button-icon className="d-edit" onClick={() => setEditing(true)} aria-label="Edit description" title="Edit">
          <mdui-icon-edit></mdui-icon-edit>
        </mdui-button-icon>
      </div>
      {sc.description ? (
        <p className="d-text">{sc.description}</p>
      ) : (
        <p className="d-text muted">Not described yet. Your AI agent fills this in with the describe command, or write it here.</p>
      )}
    </div>
  );
}
