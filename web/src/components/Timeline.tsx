import { memo, useMemo, useRef, useState } from 'react';
import type { Project, Scene } from '../types';
import { clock, KIND_CLASS, media } from '../util';

function sceneAt(scenes: Scene[], t: number): Scene {
  let lo = 0;
  let hi = scenes.length - 1;
  while (lo < hi) {
    const mid = (lo + hi + 1) >> 1;
    if (scenes[mid].start <= t) lo = mid;
    else hi = mid - 1;
  }
  return scenes[lo];
}

/** The whole video as one bar: a segment per scene, the part on screen, the scene playing. Hover shows the scene. */
export const Timeline = memo(function Timeline({
  p,
  view,
  activeN,
  onJump,
}: {
  p: Project;
  view: [number, number] | null;
  activeN: number | null;
  onJump: (n: number) => void;
}) {
  const box = useRef<HTMLDivElement>(null);
  const [hover, setHover] = useState<{ x: number; w: number; sc: Scene } | null>(null);
  const dur = p.source.duration || 1;

  const segs = useMemo(
    () =>
      p.scenes.map((sc, i) => (
        <i key={sc.n} className={`tseg ${KIND_CLASS[sc.kind] || ''}${i % 2 ? ' odd' : ''}`} style={{ flexGrow: Math.max(sc.duration, 0.001) }} />
      )),
    [p.scenes],
  );

  const at = (e: React.MouseEvent) => {
    const r = box.current!.getBoundingClientRect();
    const x = Math.min(Math.max(e.clientX - r.left, 0), r.width);
    return { x, w: r.width, sc: sceneAt(p.scenes, (x / r.width) * dur) };
  };

  const active = activeN ? p.scenes[activeN - 1] : null;
  const pct = (t: number) => `${(Math.min(Math.max(t / dur, 0), 1) * 100).toFixed(3)}%`;

  return (
    <div
      className="tl"
      ref={box}
      onMouseMove={(e) => {
        const h = at(e);
        if (!hover || h.sc.n !== hover.sc.n || Math.abs(h.x - hover.x) > 2) setHover(h);
      }}
      onMouseLeave={() => setHover(null)}
      onClick={(e) => onJump(at(e).sc.n)}
      role="slider"
      aria-label="Video timeline"
      aria-valuemin={0}
      aria-valuemax={Math.round(dur)}
      aria-valuenow={view ? Math.round(view[0]) : 0}
    >
      <div className="tl-segs">{segs}</div>
      {view && <div className="tl-view" style={{ left: pct(view[0]), width: pct(view[1] - view[0]) }} />}
      {active && <div className="tl-active" style={{ left: pct(active.start), width: pct(active.duration) }} />}
      {hover && (
        <div className="tl-tip" style={{ left: Math.min(Math.max(hover.x, 90), hover.w - 90) }}>
          {hover.sc.poster_thumb && <img src={media(p, hover.sc.poster_thumb)} alt="" />}
          <div className="tl-tip-text">
            <b>
              Scene {hover.sc.n} <span className="mono">{clock(hover.sc.start, 1)}</span>
            </b>
            <span>{hover.sc.text ? hover.sc.text : <i>no speech</i>}</span>
          </div>
        </div>
      )}
    </div>
  );
});
