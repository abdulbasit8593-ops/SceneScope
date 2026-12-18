import type { CutResult, CutStatus, Job, LibraryEntry, Project, Settings, SystemInfo } from './types';

async function req<T>(method: string, url: string, body?: unknown): Promise<T> {
  const r = await fetch(url, {
    method,
    headers: body !== undefined ? { 'Content-Type': 'application/json' } : undefined,
    body: body !== undefined ? JSON.stringify(body) : undefined,
  });
  if (!r.ok) {
    let msg = `${r.status} ${r.statusText}`;
    try {
      const j = await r.json();
      if (j?.detail) msg = typeof j.detail === 'string' ? j.detail : JSON.stringify(j.detail);
    } catch {
      /* not JSON */
    }
    throw new Error(msg);
  }
  return (await r.json()) as T;
}

export const api = {
  status: () => req<{ app: string; version: string; settings: Settings; system: SystemInfo | null }>('GET', '/api/status'),
  system: () => req<SystemInfo>('GET', '/api/system'),
  saveSettings: (s: Partial<Settings>) => req<Settings>('PUT', '/api/settings', s),
  library: () => req<LibraryEntry[]>('GET', '/api/projects'),
  project: (id: string) => req<Project>('GET', `/api/projects/${id}`),
  forget: (id: string) => req<{ ok: boolean }>('DELETE', `/api/projects/${id}`),
  updateScene: (id: string, n: number, body: { description?: string; notes?: string }) =>
    req<{ description: string; notes: string }>('POST', `/api/projects/${id}/scenes/${n}`, body),
  reveal: (id: string, file?: string) => req<{ ok: boolean }>('POST', `/api/projects/${id}/reveal`, file ? { file } : {}),
  rerun: (id: string, steps: string[] | null, options: Partial<Settings> = {}) =>
    req<Job>('POST', `/api/projects/${id}/rerun`, { steps, options }),
  pick: () => req<{ paths: string[] }>('POST', '/api/pick'),
  checkPaths: (paths: string[]) => req<{ path: string; ok: boolean; size: number }[]>('POST', '/api/check-path', { paths }),
  startJobs: (videos: string[], options: Partial<Settings>) => req<Job[]>('POST', '/api/jobs', { videos, options }),
  jobs: () => req<Job[]>('GET', '/api/jobs'),
  cancel: (id: string) => req<{ ok: boolean }>('POST', `/api/jobs/${id}/cancel`),
  jobLog: (id: string) => req<{ path: string; log: string }>('GET', `/api/jobs/${id}/log`),
  cutout: (pid: string, body: Record<string, unknown>) => req<CutResult>('POST', `/api/projects/${pid}/cutout`, body),
  cutoutStatus: () => req<CutStatus>('GET', '/api/cutout/status'),
  cutoutSave: (pid: string, body: { token: string; bg: string; canvas: string }) =>
    req<{ path: string; file: string }>('POST', `/api/projects/${pid}/cutout/save`, body),
};

/** Upload a dropped file to the app (browsers never reveal a dropped file's real path). */
export function uploadFile(file: File, onProgress: (frac: number) => void): Promise<string> {
  return new Promise((resolve, reject) => {
    const x = new XMLHttpRequest();
    x.open('PUT', `/api/upload?name=${encodeURIComponent(file.name)}`);
    x.upload.onprogress = (e) => e.lengthComputable && onProgress(e.loaded / e.total);
    x.onload = () => (x.status < 300 ? resolve(JSON.parse(x.responseText).path) : reject(new Error(x.responseText || x.statusText)));
    x.onerror = () => reject(new Error('Upload failed'));
    x.send(file);
  });
}
