import { useRef } from 'react';
import { useEvent } from '../hooks';
import { saveSettings, setLocal, useStore, type ThemeMode } from '../store';
import type { Settings } from '../types';
import { copy } from '../util';
import { Spinner } from './Loading';
import { Segmented } from './Toggles';

function Row({ label, value, state }: { label: string; value: React.ReactNode; state?: 'ok' | 'warn' | 'bad' }) {
  return (
    <div className="sys-row">
      <span className="muted">{label}</span>
      <span className={state ? `sys-val ${state}` : 'sys-val'}>
        {state === 'ok' && <mdui-icon-check-circle></mdui-icon-check-circle>}
        {state === 'warn' && <mdui-icon-warning-amber></mdui-icon-warning-amber>}
        {state === 'bad' && <mdui-icon-error-outline></mdui-icon-error-outline>}
        {value}
      </span>
    </div>
  );
}

export function SettingsDialog() {
  const open = useStore((s) => s.settingsOpen);
  const s = useStore((st) => st.settings);
  const sys = useStore((st) => st.system);
  const theme = useStore((st) => st.theme);
  const hover = useStore((st) => st.hoverPreview);
  const version = useStore((st) => st.version);
  const dlg = useRef<HTMLElement>(null);
  const close = () => useStore.setState({ settingsOpen: false });
  useEvent(dlg, 'close', close, true);
  const set = (patch: Partial<Settings>) => saveSettings(patch);

  const providers = sys?.onnx_providers || [];
  const asrOn = providers.includes('CUDAExecutionProvider') ? 'CUDA' : providers.includes('DmlExecutionProvider') ? 'DirectML' : '';
  const gpuAsr = !!asrOn;

  return (
    <mdui-dialog ref={dlg} open={open} headline="Settings" close-on-esc close-on-overlay-click className="wide">
      <div className="settings">
        <h3 className="title-s">Appearance</h3>
        <div className="opt">
          <div className="opt-text">
            <b>Theme</b>
          </div>
          <Segmented
            value={theme}
            options={[
              ['dark', 'Dark'],
              ['light', 'Light'],
              ['auto', 'System'],
            ]}
            onChange={(v) => setLocal('theme', v as ThemeMode)}
          />
        </div>
        <div className="opt">
          <div className="opt-text">
            <b>Play scenes on hover</b>
            <span className="muted small">Muted preview when the pointer rests on a scene</span>
          </div>
          <mdui-switch checked={hover} onChange={(e) => setLocal('hoverPreview', (e.currentTarget as HTMLInputElement).checked)}></mdui-switch>
        </div>

        {s && (
          <>
            <h3 className="title-s">Analysis</h3>
            <div className="opt">
              <div className="opt-text">
                <b>Save results</b>
                <span className="muted small">Next to the video, or in SceneScope's own folder</span>
              </div>
              <Segmented
                value={s.output}
                options={[
                  ['next_to_video', 'Next to video'],
                  ['library', "SceneScope's folder"],
                ]}
                onChange={(v) => set({ output: v as Settings['output'] })}
              />
            </div>
            <div className="opt">
              <div className="opt-text">
                <b>Word timing model</b>
                <span className="muted small">
                  {(s.aligner || 'mms') === 'mms'
                    ? 'MMS: words land within about 0.025 s on average, in any of the 25 languages.'
                    : 'wav2vec2: about 0.030 s on average, English only.'}
                </span>
              </div>
              <Segmented
                value={s.aligner || 'mms'}
                options={[
                  ['mms', 'MMS · most accurate'],
                  ['w2v', 'wav2vec2 · English'],
                ]}
                onChange={(v) => set({ aligner: v as Settings['aligner'] })}
              />
            </div>
            <div className="opt">
              <div className="opt-text">
                <b>Frames per scene (most)</b>
                <span className="muted small">Static scenes always get one; moving scenes up to this many</span>
              </div>
              <Segmented
                value={String(s.max_frames_per_scene)}
                options={[
                  ['2', '2'],
                  ['3', '3'],
                  ['4', '4'],
                  ['6', '6'],
                ]}
                onChange={(v) => set({ max_frames_per_scene: Number(v) })}
              />
            </div>
            <div className="opt">
              <div className="opt-text">
                <b>Frame size</b>
                <span className="muted small">Long side of each saved frame, in pixels</span>
              </div>
              <Segmented
                value={String(s.frame_size)}
                options={[
                  ['512', '512'],
                  ['768', '768'],
                  ['1024', '1024'],
                ]}
                onChange={(v) => set({ frame_size: Number(v) })}
              />
            </div>
            <div className="opt">
              <div className="opt-text">
                <b>Detect jump cuts</b>
                <span className="muted small">Same shot, picture jumps (talking-head edits)</span>
              </div>
              <mdui-switch checked={s.jump_cuts} onChange={(e) => set({ jump_cuts: (e.currentTarget as HTMLInputElement).checked })}></mdui-switch>
            </div>
            <div className="opt">
              <div className="opt-text">
                <b>DaVinci Resolve timeline</b>
              </div>
              <mdui-switch checked={s.timeline} onChange={(e) => set({ timeline: (e.currentTarget as HTMLInputElement).checked })}></mdui-switch>
            </div>
          </>
        )}

        <h3 className="title-s">This PC</h3>
        {!sys ? (
          <div className="sys-wait">
            <Spinner size={22} /> Checking your GPU and tools…
          </div>
        ) : (
          <div className="sys">
            <Row label="GPU" value={sys.gpu ? `${sys.gpu}${sys.vram_gb ? ` · ${sys.vram_gb} GB` : ''}` : 'No NVIDIA GPU found'} state={sys.cuda ? 'ok' : 'warn'} />
            <Row label="PyTorch" value={sys.torch_error || `${sys.torch}${sys.cuda ? ' · CUDA' : ' · CPU only'}`} state={sys.torch_error ? 'bad' : sys.cuda ? 'ok' : 'warn'} />
            <Row
              label="Parakeet runs on"
              value={sys.onnxruntime_error || (gpuAsr ? `GPU (${asrOn})` : 'CPU (int8) - run setup.bat again to get the GPU build')}
              state={sys.onnxruntime_error ? 'bad' : gpuAsr ? 'ok' : 'warn'}
            />
            <Row label="ffmpeg" value={sys.ffmpeg || 'Not found - install with: winget install Gyan.FFmpeg'} state={sys.ffmpeg ? 'ok' : 'bad'} />
            <Row label="Preview encoder" value={sys.video_encoder === 'h264_nvenc' ? 'NVENC (GPU)' : sys.video_encoder || '-'} state={sys.video_encoder === 'h264_nvenc' ? 'ok' : undefined} />
            <Row label="Models downloaded" value={sys.models_downloaded?.length ? sys.models_downloaded.join(', ') : 'None yet (downloaded on first use)'} />
            {sys.disk_free_gb != null && <Row label="Free disk" value={`${sys.disk_free_gb} GB`} state={sys.disk_free_gb < 5 ? 'warn' : undefined} />}
            <Row label="App" value={`SceneScope ${version} · Python ${sys.python || '?'}`} />
            <div className="sys-actions">
              <mdui-button variant="text" onClick={() => copy(JSON.stringify(sys, null, 2), 'System report copied')}>
                <mdui-icon-content-copy slot="icon"></mdui-icon-content-copy>
                Copy system report
              </mdui-button>
            </div>
          </div>
        )}
      </div>
      <mdui-button slot="action" variant="tonal" onClick={close}>
        Done
      </mdui-button>
    </mdui-dialog>
  );
}
