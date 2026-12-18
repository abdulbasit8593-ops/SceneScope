import { useEffect, useLayoutEffect, useRef, useState, type RefObject } from 'react';

export type Route = { name: 'library' } | { name: 'project'; id: string; scene?: number };

function parse(hash: string): Route {
  const m = hash.match(/^#\/p\/([\w-]+)(?:\/(\d+))?/);
  if (m) return { name: 'project', id: m[1], scene: m[2] ? Number(m[2]) : undefined };
  return { name: 'library' };
}

export function useRoute(): Route {
  const [route, setRoute] = useState<Route>(() => parse(location.hash));
  useEffect(() => {
    const on = () => setRoute(parse(location.hash));
    window.addEventListener('hashchange', on);
    return () => window.removeEventListener('hashchange', on);
  }, []);
  return route;
}

export function go(hash: string) {
  if (location.hash !== hash) location.hash = hash;
}

/** Listen to a (custom) DOM event on an element, always calling the latest handler. */
export function useEvent<E extends Event = Event>(
  ref: RefObject<HTMLElement | null>,
  type: string,
  handler: (e: E) => void,
  onlySelf = false,
) {
  const h = useRef(handler);
  useLayoutEffect(() => {
    h.current = handler;
  });
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const fn = (e: Event) => {
      if (onlySelf && e.target !== el) return; // events from components inside (menus, tooltips) bubble up
      h.current(e as E);
    };
    el.addEventListener(type, fn);
    return () => el.removeEventListener(type, fn);
  }, [ref, type, onlySelf]);
}

export function useWindowEvent<K extends keyof WindowEventMap>(type: K, handler: (e: WindowEventMap[K]) => void, enabled = true) {
  const h = useRef(handler);
  useLayoutEffect(() => {
    h.current = handler;
  });
  useEffect(() => {
    if (!enabled) return;
    const fn = (e: WindowEventMap[K]) => h.current(e);
    window.addEventListener(type, fn);
    return () => window.removeEventListener(type, fn);
  }, [type, enabled]);
}

/** Width of an element, updated on resize (one ResizeObserver, rAF-batched). */
export function useWidth(ref: RefObject<HTMLElement | null>): number {
  const [w, setW] = useState(0);
  useLayoutEffect(() => {
    const el = ref.current;
    if (!el) return;
    setW(el.clientWidth);
    let raf = 0;
    const ro = new ResizeObserver(() => {
      cancelAnimationFrame(raf);
      raf = requestAnimationFrame(() => setW(el.clientWidth));
    });
    ro.observe(el);
    return () => {
      cancelAnimationFrame(raf);
      ro.disconnect();
    };
  }, [ref]);
  return w;
}

export function useDebounced<T>(value: T, ms: number): T {
  const [v, setV] = useState(value);
  useEffect(() => {
    const t = setTimeout(() => setV(value), ms);
    return () => clearTimeout(t);
  }, [value, ms]);
  return v;
}
