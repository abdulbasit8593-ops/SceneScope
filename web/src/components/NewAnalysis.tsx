import { useEffect, useRef, useState } from 'react';
import { api } from '../api';
import { useEvent } from '../hooks';
import { saveSettings, startAnalysis, useStore } from '../store';
import type { Settings } from '../types';
import { toast } from '../util';
import { Spinner } from './Loading';
import { Segmented } from './Toggles';

interface Picked { path: string; ok: boolean; size: number }

function size(b: number) {
  if (b > 1e9) return `${(b / 1e9).toFixed(2)} GB`;
  if (b > 1e6) return `${(b / 1e6).toFixed(0)} MB`;
  return `${Math.max(1, Math.round(b / 1e3))} KB`;
}

export function NewAnalysis() {
  const open = useStore((s) => s.newOpen);
  const initial = useStore((s) => s.newPaths);
  const settings = useStore((s) => s.settings);
  const [files, setFiles] = useState<Picked[]>([]);
  const [paste, setPaste] = useState('');
  const [picking, setPicking] = useState(false);
  const [busy, setBusy] = useState(false);
  const dlg = useRef<HTMLElement>(null);

  const close = () => useStore.setState({ newOpen: false });
  useEvent(dlg, 'close', close, true);

  const add = async (list: string[]) => {
    const clean = list.map((p) => p.trim().replace(/^"(.*)"$/, '$1')).filter(Boolean);
    if (!clean.length) return;
    try {
      const checked = await api.checkPaths(clean);
      const bad = checked.filter((c) => !c.ok);
      if (bad.length) toast(`Not found: ${bad.map((b) => b.path).join(', ')}`, 'error');
      setFiles((cur) => {
        const seen = new Set(cur.map((c) => c.path.toLowerCase()));
        return [...cur, ...checked.filter((c) => c.ok && !seen.has(c.path.toLowerCase()))];
      });
    } catch (e) {
      toast((e as Error).message, 'error');
    }
  };

  useEffect(() => {
    if (!open) return;
    setFiles([]);
    setPaste('');
    setBusy(false);
    if (initial.length) add(initial);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open]);

  const pick = async () => {
    setPicking(true);
    try {
      const { paths } = await api.pick();
      if (paths.length) await add(paths);
    } catch (e) {
      toast(`The file picker could not open (${(e as Error).message}). Paste the path instead.`, 'error');
    } finally {
      setPicking(false);
    }
  };

  const start = async () => {
    if (!files.length) return;
    setBusy(true);
    try {
      const jobs = await startAnalysis(files.map((f) => f.path), {});
      toast(jobs.length > 1 ? `${jobs.length} videos queued` : 'Analysis started');
      close();
    } catch (e) {
      toast((e as Error).message, 'error');
      setBusy(false);
    }
  };

  const s = settings;
  const set = (patch: Partial<Settings>) => saveSettings(patch);
  const total = files.reduce((a, f) => a + f.size, 0);

  return (
    <mdui-dialog ref={dlg} open={open} headline="Analyse videos" close-on-esc close-on-overlay-click className="wide">
      <div className="na">
        <div className="na-pick">
          <mdui-button variant="tonal" onClick={pick} disabled={picking}>
            {picking ? <Spinner slot="icon" size={18} /> : <mdui-icon-folder-open slot="icon"></mdui-icon-folder-open>}
            {picking ? 'Waiting for the file picker…' : 'Choose videos'}
          </mdui-button>
          <span className="muted small">Results are saved next to each video, in a folder named after it.</span>
        </div>

        <div className="na-paste">
          <mdui-text-field
            variant="outlined"
            label="…or paste paths (one per line)"
            value={paste}
            rows={2}
            onInput={(e) => setPaste((e.currentTarget as HTMLInputElement).value)}
            onKeyDown={(e) => {
              if (e.key === 'Enter' && !e.shiftKey && paste.trim()) {
                e.preventDefault();
                add(paste.split(/\r?\n/));
                setPaste('');
              }
            }}
          ></mdui-text-field>
          <mdui-button
            variant="text"
            disabled={!paste.trim()}
            onClick={() => {
              add(paste.split(/\r?\n/));
              setPaste('');
            }}
          >
            Add
          </mdui-button>
        </div>

        {files.length > 0 && (
          <div className="na-files">
            {files.map((f) => (
              <div className="na-file" key={f.path}>
                <mdui-icon-movie></mdui-icon-movie>
                <div className="na-file-name" title={f.path}>
                  <b>{f.path.split(/[\\/]/).pop()}</b>
                  <span className="muted small">{f.path}</span>
                </div>
                <span className="muted small">{size(f.size)}</span>
                <mdui-button-icon onClick={() => setFiles((cur) => cur.filter((c) => c.path !== f.path))} aria-label="Remove">
                  <mdui-icon-close></mdui-icon-close>
                </mdui-button-icon>
              </div>
            ))}
          </div>
        )}

        {s && (
          <div className="na-opts">
            <div className="opt">
              <div className="opt-text">
                <b>Transcribe speech</b>
                <span className="muted small">NVIDIA Parakeet on your GPU; every word gets its own timestamp</span>
              </div>
              <mdui-switch checked={s.transcribe} onChange={(e) => set({ transcribe: (e.currentTarget as HTMLInputElement).checked })}></mdui-switch>
            </div>
            {s.transcribe && (
              <>
                <div className="opt sub">
                  <div className="opt-text">
                    <b>Language</b>
                  </div>
                  <Segmented
                    value={s.language}
                    options={[
                      ['en', 'English'],
                      ['multi', '25 European languages'],
                    ]}
                    onChange={(v) => set({ language: v as Settings['language'] })}
                  />
                </div>
                <div className="opt sub">
                  <div className="opt-text">
                    <b>Exact word timing</b>
                    <span className="muted small">
                      Forced alignment: about 0.03 s instead of 0.07 s average error
                      {s.language === 'multi' && s.aligner === 'w2v' ? ' (wav2vec2 is English only: switch to MMS in Settings)' : ''}
                    </span>
                  </div>
                  <mdui-switch checked={s.precise_timing} onChange={(e) => set({ precise_timing: (e.currentTarget as HTMLInputElement).checked })}></mdui-switch>
                </div>
              </>
            )}
            <div className="opt">
              <div className="opt-text">
                <b>Audio files</b>
                <span className="muted small">Original is a bit-for-bit copy of the audio track</span>
              </div>
              <Segmented
                multiple
                value={s.audio_formats}
                options={[
                  ['original', 'Original'],
                  ['wav', 'WAV'],
                  ['mp3', 'MP3'],
                ]}
                onChange={(v) => set({ audio_formats: v as string[] })}
              />
            </div>
            <div className="opt">
              <div className="opt-text">
                <b>Preview clip per scene</b>
                <span className="muted small">Small MP4s for the scene cards (and for Gemini, which can watch video)</span>
              </div>
              <mdui-switch checked={s.clips} onChange={(e) => set({ clips: (e.currentTarget as HTMLInputElement).checked })}></mdui-switch>
            </div>
          </div>
        )}
      </div>
      <mdui-button slot="action" variant="text" onClick={close}>
        Cancel
      </mdui-button>
      <mdui-button slot="action" variant="filled" disabled={!files.length || busy} onClick={start}>
        {busy ? <Spinner slot="icon" size={18} /> : <mdui-icon-auto-awesome slot="icon"></mdui-icon-auto-awesome>}
        {files.length > 1 ? `Analyse ${files.length} videos` : 'Analyse'}
        {total > 0 && <span className="btn-sub">{size(total)}</span>}
      </mdui-button>
    </mdui-dialog>
  );
}
