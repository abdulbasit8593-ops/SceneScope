import { create } from 'zustand';
import { api, uploadFile } from './api';
import type { Job, LibraryEntry, Project, Settings, SystemInfo } from './types';
import { storageGet, storageSet, toast } from './util';

export interface Upload { id: string; name: string; frac: number; error?: string }
export type ThemeMode = 'light' | 'dark' | 'auto';

interface State {
  connected: boolean;
  version: string;
  settings: Settings | null;
  system: SystemInfo | null;
  library: LibraryEntry[] | null;
  jobs: Record<string, Job>;
  jobOrder: string[];
  dismissed: Record<string, true>;
  projects: Record<string, Project>;
  projectErrors: Record<string, string>;
  uploads: Upload[];
  newOpen: boolean;
  newPaths: string[];
  settingsOpen: boolean;
  theme: ThemeMode;
  hoverPreview: boolean;
  compact: boolean;
}

export const useStore = create<State>(() => ({
  connected: false,
  version: '',
  settings: null,
  system: null,
  library: null,
  jobs: {},
  jobOrder: [],
  dismissed: {},
  projects: {},
  projectErrors: {},
  uploads: [],
  newOpen: false,
  newPaths: [],
  settingsOpen: false,
  theme: storageGet<ThemeMode>('ss.theme', 'dark'),
  hoverPreview: storageGet('ss.hoverPreview', true),
  compact: storageGet('ss.compact', false),
}));

const set = useStore.setState;
const get = useStore.getState;

// --------------------------------------------------------------------------------------------- jobs
/** Server clock minus this page's clock (the job times are the server's). */
let clockSkew = 0;
export const serverNow = () => Date.now() / 1000 + clockSkew;

function putJobs(list: Job[], replace = false) {
  const prev = get().jobs;
  set((s) => {
    const jobs = replace ? {} : { ...s.jobs };
    const order = replace ? [] : [...s.jobOrder];
    for (const j of list) {
      if (j.now) clockSkew = j.now - Date.now() / 1000;
      if (!jobs[j.id] && !order.includes(j.id)) order.push(j.id);
      const cur = s.jobs[j.id];
      // never let an older snapshot (a slow reply, a late event) replace newer news
      if (!cur || (j.rev ?? 0) >= (cur.rev ?? 0)) jobs[j.id] = j;
    }
    return { jobs, jobOrder: order };
  });
  // a step finished or a job ended: refresh what it changed, even if the live event stream missed it
  for (const j of list) {
    const before = prev[j.id];
    if (!before) continue;
    const ended = before.status !== j.status && j.status !== 'running';
    const stepDone = Object.keys(j.done_stages || {}).length !== Object.keys(before.done_stages || {}).length;
    if (ended || stepDone) {
      refreshLibrary(300);
      for (const pid of j.projects) refreshProject(pid);
    }
  }
}

/** Belt and braces: while anything runs, ask for the job list every 2 s (live events can be blocked by some
 *  antivirus web shields, and a page can miss events while asleep). */
let pollTimer: number | undefined;
function pollJobs() {
  window.clearTimeout(pollTimer);
  const busy = Object.values(get().jobs).some((j) => j.status === 'running' || j.status === 'queued');
  const delay = busy || !get().connected ? 2000 : 10000;
  pollTimer = window.setTimeout(async () => {
    try {
      putJobs(await api.jobs());
    } catch {
      /* server restarting */
    }
    pollJobs();
  }, delay);
}

export function dismissJob(id: string) {
  set((s) => ({ dismissed: { ...s.dismissed, [id]: true } }));
}

export async function cancelJob(id: string) {
  try {
    await api.cancel(id);
    toast('Stopping…');
  } catch (e) {
    toast(`Could not stop: ${(e as Error).message}`, 'error');
  }
}

// --------------------------------------------------------------------------------------------- library & projects
let libTimer: number | undefined;
export function refreshLibrary(delay = 120) {
  window.clearTimeout(libTimer);
  libTimer = window.setTimeout(async () => {
    try {
      set({ library: await api.library() });
    } catch {
      /* the event stream reconnect will try again */
    }
  }, delay);
}

const inflight = new Map<string, Promise<void>>();
export function loadProject(id: string, force = false): Promise<void> {
  if (!force && get().projects[id]) return Promise.resolve();
  const running = inflight.get(id);
  if (running) return running;
  const p = api
    .project(id)
    .then((proj) => {
      set((s) => {
        const projectErrors = { ...s.projectErrors };
        delete projectErrors[id];
        return { projects: { ...s.projects, [id]: proj }, projectErrors };
      });
    })
    .catch((e: Error) => set((s) => ({ projectErrors: { ...s.projectErrors, [id]: e.message } })))
    .finally(() => inflight.delete(id));
  inflight.set(id, p);
  return p;
}

const projTimers = new Map<string, number>();
function refreshProject(id: string) {
  if (!get().projects[id]) return;
  window.clearTimeout(projTimers.get(id));
  projTimers.set(id, window.setTimeout(() => loadProject(id, true), 250));
}

export async function forgetProject(id: string) {
  await api.forget(id);
  set((s) => {
    const projects = { ...s.projects };
    delete projects[id];
    return { projects, library: (s.library || []).filter((p) => p.id !== id) };
  });
}

export async function saveScene(id: string, n: number, patch: { description?: string; notes?: string }) {
  const res = await api.updateScene(id, n, patch);
  set((s) => {
    const p = s.projects[id];
    if (!p) return {};
    return { projects: { ...s.projects, [id]: { ...p, scenes: p.scenes.map((sc) => (sc.n === n ? { ...sc, ...res } : sc)) } } };
  });
}

export async function rerun(id: string, steps: string[] | null, label: string) {
  try {
    const job = await api.rerun(id, steps);
    putJobs([job]);
    toast(`${label} started`);
  } catch (e) {
    toast(`Could not start: ${(e as Error).message}`, 'error');
  }
}

// --------------------------------------------------------------------------------------------- settings
export async function saveSettings(patch: Partial<Settings>) {
  const prev = get().settings;
  if (prev) set({ settings: { ...prev, ...patch } });
  try {
    set({ settings: await api.saveSettings(patch) });
  } catch (e) {
    set({ settings: prev });
    toast(`Could not save settings: ${(e as Error).message}`, 'error');
  }
}

export function setLocal<K extends 'theme' | 'hoverPreview' | 'compact'>(key: K, value: State[K]) {
  set({ [key]: value } as Partial<State>);
  storageSet(`ss.${key}`, value);
}

// --------------------------------------------------------------------------------------------- starting work
export function openNew(paths: string[] = []) {
  set({ newOpen: true, newPaths: paths });
}

export async function startAnalysis(paths: string[], options: Partial<Settings>) {
  const jobs = await api.startJobs(paths, options);
  putJobs(jobs);
  if (location.hash.startsWith('#/p/')) location.hash = '#/';
  return jobs;
}

/** Files dropped onto the window: copy them into the app (a browser cannot see their real path), then analyse. */
export async function uploadAndAnalyse(files: File[]) {
  const videos = files.filter((f) => /^(video|audio)\//.test(f.type) || /\.(mp4|mov|mkv|webm|avi|m4v|mts|m2ts|wmv|flv|mpg|mpeg|ts)$/i.test(f.name));
  if (!videos.length) {
    toast('Those files are not videos.', 'error');
    return;
  }
  const paths: string[] = [];
  for (const f of videos) {
    const id = Math.random().toString(36).slice(2);
    set((s) => ({ uploads: [...s.uploads, { id, name: f.name, frac: 0 }] }));
    try {
      let last = 0;
      const path = await uploadFile(f, (frac) => {
        if (frac - last < 0.01 && frac < 1) return;
        last = frac;
        set((s) => ({ uploads: s.uploads.map((u) => (u.id === id ? { ...u, frac } : u)) }));
      });
      paths.push(path);
    } catch (e) {
      toast(`${f.name}: ${(e as Error).message}`, 'error');
    } finally {
      set((s) => ({ uploads: s.uploads.filter((u) => u.id !== id) }));
    }
  }
  if (paths.length) {
    try {
      await startAnalysis(paths, {});
    } catch (e) {
      toast((e as Error).message, 'error');
    }
  }
}

// --------------------------------------------------------------------------------------------- live events
let es: EventSource | null = null;
export async function init() {
  try {
    const st = await api.status();
    set({ settings: st.settings, system: st.system, version: st.version });
  } catch {
    /* server still starting; the event stream retries */
  }
  refreshLibrary(0);
  connect();
  pollJobs();
}

function connect() {
  es?.close();
  es = new EventSource('/api/events');
  es.onmessage = (m) => {
    let ev: { type: string; [k: string]: unknown };
    try {
      ev = JSON.parse(m.data);
    } catch {
      return;
    }
    switch (ev.type) {
      case 'hello':
        putJobs(ev.jobs as Job[], true);
        set({ connected: true });
        if (ev.system) set({ system: ev.system as SystemInfo });
        if (!get().settings) api.status().then((st) => set({ settings: st.settings, version: st.version })).catch(() => {});
        refreshLibrary(0);
        for (const id of Object.keys(get().projects)) refreshProject(id);
        break;
      case 'job':
        putJobs([ev.job as Job]);
        break;
      case 'library':
        refreshLibrary();
        break;
      case 'project':
        if (ev.id) refreshProject(ev.id as string);
        break;
      case 'system':
        set({ system: ev.system as SystemInfo });
        break;
    }
  };
  es.onerror = () => set({ connected: false });
}
