import { useLayoutEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { gsap } from '../anim';
import { useWindowEvent } from '../hooks';
import { CutCanvas, CutPanel, useCut, type CutTarget } from './CutOut';
import { Spinner } from './Loading';

export interface LightItem {
  src: string;
  title: string;
  sub?: string;
  cut?: CutTarget; // AI frames can be cut out; contact sheets cannot
}

export function Lightbox({
  items,
  start,
  onClose,
  onReveal,
}: {
  items: LightItem[];
  start: number;
  onClose: () => void;
  onReveal?: (file?: string) => void;
}) {
  const [index, setIndex] = useState(start);
  const [loaded, setLoaded] = useState(false);
  const [cutting, setCutting] = useState(false);
  const root = useRef<HTMLDivElement>(null);
  const img = useRef<HTMLImageElement>(null);
  const dir = useRef(0);
  const closing = useRef(false);
  const item = items[index];
  const cutOn = cutting && !!item?.cut;
  const cut = useCut(cutOn && item.cut ? item.cut : null);

  const close = () => {
    if (closing.current) return;
    closing.current = true;
    gsap.to(root.current, { autoAlpha: 0, duration: 0.18, ease: 'power2.in', onComplete: onClose });
  };
  const goTo = (i: number) => {
    const n = Math.max(0, Math.min(items.length - 1, i));
    if (n === index) return;
    dir.current = n > index ? 1 : -1;
    setLoaded(false);
    setIndex(n);
  };

  useLayoutEffect(() => {
    gsap.fromTo(root.current, { autoAlpha: 0 }, { autoAlpha: 1, duration: 0.22, ease: 'power2.out' });
    gsap.fromTo(img.current, { scale: 0.96 }, { scale: 1, duration: 0.32 });
    const prev = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    return () => {
      document.body.style.overflow = prev;
    };
  }, []);

  useLayoutEffect(() => {
    if (dir.current && img.current) gsap.fromTo(img.current, { x: 18 * dir.current, opacity: 0.35 }, { x: 0, opacity: 1, duration: 0.26 });
    for (const k of [index - 1, index + 1]) if (items[k]) new Image().src = items[k].src; // preload neighbours
  }, [index, items]);

  useWindowEvent('keydown', (e) => {
    const typing = (e.target as HTMLElement).closest?.('input, textarea, mdui-text-field');
    if (e.key === 'Escape') {
      if (cutOn) setCutting(false);
      else close();
    } else if (typing) return;
    else if (cutOn && (e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'z') cut.undo();
    else if (e.key === 'c' && item?.cut && !e.ctrlKey && !e.metaKey) setCutting((v) => !v);
    else if (e.key === 'ArrowRight' || e.key === 'ArrowDown') goTo(index + 1);
    else if (e.key === 'ArrowLeft' || e.key === 'ArrowUp') goTo(index - 1);
    else if (e.key === 'Home') goTo(0);
    else if (e.key === 'End') goTo(items.length - 1);
    else return;
    e.preventDefault();
  });

  if (!item) return null;
  const stop = (e: React.MouseEvent) => e.stopPropagation();

  return createPortal(
    <div className={`lb mdui-theme-dark${cutOn ? ' cutting' : ''}`} ref={root} onClick={cutOn ? undefined : close} role="dialog" aria-modal="true" aria-label={item.title}>
      <div className="lb-top" onClick={stop}>
        <span className="lb-count">
          {index + 1} / {items.length}
        </span>
        <span className="spacer" />
        {item.cut && !cutOn && (
          <mdui-button variant="tonal" onClick={() => setCutting(true)} title="Cut a character out of this frame (C)">
            <mdui-icon-content-cut slot="icon"></mdui-icon-content-cut>
            Cut out
          </mdui-button>
        )}
        <mdui-button-icon onClick={close} aria-label="Close">
          <mdui-icon-close></mdui-icon-close>
        </mdui-button-icon>
      </div>
      <div className="lb-stage">
        <mdui-button-icon className="lb-nav" variant="tonal" disabled={index === 0} onClick={(e) => (stop(e), goTo(index - 1))} aria-label="Previous">
          <mdui-icon-chevron-left></mdui-icon-chevron-left>
        </mdui-button-icon>
        <div className="lb-imgbox">
          {cutOn ? (
            <CutCanvas key={item.src} cut={cut} src={item.src} alt={item.title} />
          ) : (
            <>
              {!loaded && <Spinner size={44} className="lb-spin" />}
              <img ref={img} key={item.src} src={item.src} alt={item.title} className="lb-img" onLoad={() => setLoaded(true)} onClick={stop} decoding="async" />
            </>
          )}
        </div>
        <mdui-button-icon
          className="lb-nav"
          variant="tonal"
          disabled={index === items.length - 1}
          onClick={(e) => (stop(e), goTo(index + 1))}
          aria-label="Next"
        >
          <mdui-icon-chevron-right></mdui-icon-chevron-right>
        </mdui-button-icon>
        {cutOn && <CutPanel cut={cut} onClose={() => setCutting(false)} onReveal={(f) => onReveal?.(f)} />}
      </div>
      <div className="lb-cap" onClick={stop}>
        <b>{item.title}</b>
        {item.sub && <span>{item.sub}</span>}
      </div>
    </div>,
    document.body,
  );
}
