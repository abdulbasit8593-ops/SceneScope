import { snackbar } from 'mdui/functions/snackbar.js';
import type { Project, Scene, Word } from './types';

export function clock(sec: number, digits = 2): string {
  const s = Math.max(0, Math.round(sec * 10 ** digits) / 10 ** digits);
  const m = Math.floor(s / 60);
  const r = s - m * 60;
  const w = digits ? digits + 3 : 2;
  return `${m}:${r.toFixed(digits).padStart(w, '0')}`;
}

export function duration(sec: number): string {
  if (sec < 60) return `${sec.toFixed(1)} s`;
  const m = Math.floor(sec / 60);
  return `${m} min ${Math.round(sec - m * 60)} s`;
}

export function ago(iso: string | undefined): string {
  if (!iso) return '';
  const t = new Date(iso).getTime();
  const d = (Date.now() - t) / 1000;
  if (d < 60) return 'just now';
  if (d < 3600) return `${Math.floor(d / 60)} min ago`;
  if (d < 86400) return `${Math.floor(d / 3600)} h ago`;
  return new Date(iso).toLocaleDateString();
}

export function media(p: Pick<Project, 'base' | 'updated'>, path: string | null | undefined): string {
  if (!path) return '';
  return `${p.base}${path.split('/').map(encodeURIComponent).join('/')}?v=${encodeURIComponent(p.updated)}`;
}

export function joinPath(folder: string, rel: string): string {
  const sep = folder.includes('\\') ? '\\' : '/';
  return folder.replace(/[\\/]+$/, '') + sep + rel.split('/').join(sep);
}

export function toast(message: string, kind: 'info' | 'error' = 'info') {
  snackbar({ message, placement: 'bottom', autoCloseDelay: kind === 'error' ? 7000 : 3200, closeable: kind === 'error' });
}

export async function copy(text: string, what = 'Copied') {
  try {
    await navigator.clipboard.writeText(text);
  } catch {
    const ta = document.createElement('textarea');
    ta.value = text;
    document.body.appendChild(ta);
    ta.select();
    document.execCommand('copy');
    ta.remove();
  }
  toast(what);
}

export const KIND_CLASS: Record<string, string> = { Start: 'k-start', Cut: 'k-cut', 'Jump cut': 'k-jump', Transition: 'k-trans' };

export function sceneWords(p: Project, sc: Scene): Word[] {
  return sc.words.map((i) => p.words[i]).filter(Boolean);
}

/** Index of the word being spoken at time t (seconds, absolute), or -1. */
export function wordAt(words: Word[], t: number): number {
  let lo = 0;
  let hi = words.length - 1;
  let best = -1;
  while (lo <= hi) {
    const mid = (lo + hi) >> 1;
    if (words[mid].start <= t) {
      best = mid;
      lo = mid + 1;
    } else hi = mid - 1;
  }
  if (best >= 0 && t > words[best].end + 0.25) return -1;
  return best;
}

export function agentPrompt(p: Project): string {
  return [
    `Analyze this reference video using its SceneScope package (everything is already extracted on my PC):`,
    `${joinPath(p.folder, 'AGENT_BRIEF.md')}`,
    `Read AGENT_BRIEF.md first, then the contact sheets in sheets/ in order. Only open single frames in frames/ when a tile is too small.`,
    `Do not extract frames, detect cuts or transcribe again.`,
  ].join('\n');
}

export function sceneForAgent(p: Project, sc: Scene): string {
  const lines = [
    `Scene ${sc.n} of ${p.source.name}: ${clock(sc.start)}-${clock(sc.end)} (${sc.duration.toFixed(2)} s), starts with ${sc.label.toLowerCase()}`,
    sc.text ? `Says: "${sc.text}"` : 'No speech.',
    `Frames: ${sc.frames.map((f) => joinPath(p.folder, f.file)).join(' | ')}`,
  ];
  if (sc.description) lines.push(`Description: ${sc.description}`);
  return lines.join('\n');
}

export function prefersReducedMotion(): boolean {
  return typeof matchMedia !== 'undefined' && matchMedia('(prefers-reduced-motion: reduce)').matches;
}

export function storageGet<T>(key: string, fallback: T): T {
  try {
    const v = localStorage.getItem(key);
    return v ? (JSON.parse(v) as T) : fallback;
  } catch {
    return fallback;
  }
}

export function storageSet(key: string, value: unknown) {
  try {
    localStorage.setItem(key, JSON.stringify(value));
  } catch {
    /* private mode or blocked storage: preferences just won't persist */
  }
}
