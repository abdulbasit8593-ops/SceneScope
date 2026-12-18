import { memo, useEffect, useRef, useState } from 'react';
import { api } from '../api';
import { gsap } from '../anim';
import { go } from '../hooks';
import { cancelJob, dismissJob, serverNow, type Upload } from '../store';
import type { Job } from '../types';
import { copy } from '../util';
import { Spinner } from './Loading';

const STAGE: Record<string, string> = {
  probe: 'Read', decode: 'Decode', transnet: 'TransNetV2', omnishotcut: 'OmniShotCut', pyscenedetect: 'Jump cuts',
  merge: 'Merge', frames: 'AI frames', audio: 'Audio', transcribe: 'Parakeet', align: 'Word timing', sheets: 'Sheets',
  timeline: 'Timeline', clips: 'Clips', package: 'Brief',
};

function mmss(sec: number) {
  const s = Math.max(0, Math.round(sec));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`;
}

function useNow(active: boolean) {
  const [now, setNow] = useState(serverNow);
  useEffect(() => {
    if (!active) return;
    const t = setInterval(() => setNow(serverNow()), 1000);
    return () => clearInterval(t);
  }, [active]);
  return now;
}

export const JobCard = memo(function JobCard({ job }: { job: Job }) {
  const el = useRef<HTMLDivElement>(null);
  const [showLog, setShowLog] = useState(false);
  const active = job.status === 'running' || job.status === 'queued';
  const now = useNow(job.status === 'running');

  useEffect(() => {
    if (el.current) gsap.fromTo(el.current, { autoAlpha: 0, y: 10 }, { autoAlpha: 1, y: 0, clearProps: 'transform' });
  }, []);

  const elapsed = job.started ? (job.finished ?? now) - job.started : 0;
  const eta = job.status === 'running' && job.overall > 0.08 && elapsed > 8 ? (elapsed * (1 - job.overall)) / job.overall : null;
  const name = job.video ? job.video.split(/[\\/]/).pop() : job.title;
  const pctText = `${Math.round(job.overall * 100)}%`;
  const quiet = job.status === 'running' ? now - (job.updated ?? job.started ?? now) : 0; // seconds without progress
  const silent = job.status === 'running' && (job.heartbeat ? now - job.heartbeat > 30 : elapsed > 60); // worker not answering

  let icon;
  if (job.status === 'running') icon = <Spinner size={40} />;
  else if (job.status === 'queued') icon = <mdui-icon-hourglass-top className="job-icon muted"></mdui-icon-hourglass-top>;
  else if (job.status === 'done') icon = <mdui-icon-check-circle className="job-icon ok"></mdui-icon-check-circle>;
  else if (job.status === 'error') icon = <mdui-icon-error-outline className="job-icon bad"></mdui-icon-error-outline>;
  else icon = <mdui-icon-cancel className="job-icon muted"></mdui-icon-cancel>;

  return (
    <div ref={el} className={`job job-${job.status}`}>
      <div className="job-icon-box">{icon}</div>
      <div className="job-main">
        <div className="job-top">
          <div className="job-title" title={job.video || job.title}>
            {name}
            {job.total > 1 && <span className="muted"> · video {job.index + 1} of {job.total}</span>}
          </div>
          <div className="job-actions">
            {active && (
              <mdui-button variant="text" onClick={() => cancelJob(job.id)}>
                <mdui-icon-stop slot="icon"></mdui-icon-stop>
                Stop
              </mdui-button>
            )}
            {job.status === 'done' && job.projects.length > 0 && (
              <mdui-button variant="tonal" onClick={() => go(`#/p/${job.projects[job.projects.length - 1]}`)}>
                Open
              </mdui-button>
            )}
            {job.status !== 'queued' && (
              <mdui-button variant="text" onClick={() => setShowLog((v) => !v)}>
                {showLog ? 'Hide log' : 'Log'}
              </mdui-button>
            )}
            {!active && (
              <mdui-button-icon onClick={() => dismissJob(job.id)} aria-label="Dismiss" title="Dismiss">
                <mdui-icon-close></mdui-icon-close>
              </mdui-button-icon>
            )}
          </div>
        </div>
        <div className="job-status">
          {job.status === 'queued' && 'Waiting for the current job to finish'}
          {job.status === 'running' && (
            <>
              <b>{job.stage_label || 'Starting the analysis process'}</b>
              {job.msg && <span className="muted"> · {job.msg}</span>}
            </>
          )}
          {job.status === 'done' && (
            <>
              Finished in {mmss(elapsed)}
              {job.errors.length > 0 && <span className="warn"> · with {job.errors.length} problem(s)</span>}
            </>
          )}
          {job.status === 'error' && <span className="bad">{job.errors[job.errors.length - 1] || 'Failed'}</span>}
          {job.status === 'cancelled' && 'Stopped'}
          {job.status === 'running' && (
            <span className="job-time">
              {mmss(elapsed)}
              {eta !== null && <span className="muted"> · about {eta < 60 ? `${Math.max(5, Math.round(eta / 5) * 5)} s` : `${Math.round(eta / 60)} min`} left</span>}
              <b className="job-pct">{pctText}</b>
            </span>
          )}
        </div>
        {active && <mdui-linear-progress value={job.status === 'queued' ? undefined : job.overall} max={1} className="job-bar" />}
        {(silent || quiet > 90) && (
          <div className={`job-warn${silent ? ' bad' : ''}`}>
            <mdui-icon-warning-amber></mdui-icon-warning-amber>
            <span>
              {silent
                ? 'The analysis process is not answering. Open the log to see the last thing it did; Stop and start again if nothing changes.'
                : `No progress for ${mmss(quiet)} on "${job.stage_label || 'starting'}". Long steps can be quiet; the log shows what is happening.`}
            </span>
            {!showLog && (
              <mdui-button variant="text" onClick={() => setShowLog(true)}>
                Open log
              </mdui-button>
            )}
          </div>
        )}
        {job.status !== 'queued' && (
          <div className="stages">
            {job.plan.map((s) => {
              const done = job.done_stages[s];
              const cur = job.status === 'running' && job.stage === s && !done;
              return (
                <span key={s} className={`stage${done ? ' done' : ''}${cur ? ' cur' : ''}`} title={done ? `${done.msg} (${done.secs?.toFixed(1)} s)` : undefined}>
                  {done ? <mdui-icon-check></mdui-icon-check> : cur ? <i className="dot" /> : <i className="ring" />}
                  {STAGE[s] || s}
                  {done && done.secs != null && done.secs >= 1 && <em>{done.secs < 60 ? `${Math.round(done.secs)}s` : mmss(done.secs)}</em>}
                </span>
              );
            })}
          </div>
        )}
        {showLog && <JobLog job={job} />}
      </div>
    </div>
  );
});

/** What happened (events) plus the tail of the worker's own output, refreshed while the job runs. */
function JobLog({ job }: { job: Job }) {
  const [tail, setTail] = useState<{ path: string; log: string } | null>(null);
  const box = useRef<HTMLPreElement>(null);
  const running = job.status === 'running';

  useEffect(() => {
    let alive = true;
    let t: number | undefined;
    const load = async () => {
      try {
        const r = await api.jobLog(job.id);
        if (alive) setTail(r);
      } catch {
        /* older job without a log */
      }
      if (alive && running) t = window.setTimeout(load, 3000);
    };
    load();
    return () => {
      alive = false;
      window.clearTimeout(t);
    };
  }, [job.id, running]);

  useEffect(() => {
    const b = box.current;
    if (b && b.scrollHeight - b.scrollTop - b.clientHeight < 80) b.scrollTop = b.scrollHeight;
  }, [tail, job.logs.length]);

  const events = [
    ...job.errors.map((e) => `ERROR  ${e}`),
    ...job.logs.filter((l) => l.level !== 'debug').map((l) => `${new Date(l.t * 1000).toLocaleTimeString()}  ${l.level === 'info' ? '' : l.level.toUpperCase() + '  '}${l.msg}`),
  ].join('\n');
  const text = `${events}${tail?.log ? `\n\n--- output of the analysis process ---\n${tail.log}` : ''}`;

  return (
    <div className="log-wrap">
      <pre className="log" ref={box}>
        {text || 'Nothing logged yet.'}
      </pre>
      <div className="log-actions">
        {tail?.path && <span className="muted small mono log-path">{tail.path}</span>}
        <span className="spacer" />
        <mdui-button variant="text" onClick={() => copy(`SceneScope job ${job.id}\nstatus ${job.status}, stage ${job.stage || '-'}\n\n${text}`, 'Log copied')}>
          <mdui-icon-content-copy slot="icon"></mdui-icon-content-copy>
          Copy log
        </mdui-button>
      </div>
    </div>
  );
}

export function UploadCard({ u }: { u: Upload }) {
  return (
    <div className="job job-running">
      <div className="job-icon-box">
        <mdui-icon-upload-file className="job-icon muted"></mdui-icon-upload-file>
      </div>
      <div className="job-main">
        <div className="job-top">
          <div className="job-title">{u.name}</div>
        </div>
        <div className="job-status">
          Copying into SceneScope <b className="job-pct">{Math.round(u.frac * 100)}%</b>
        </div>
        <mdui-linear-progress value={u.frac} max={1} className="job-bar" />
      </div>
    </div>
  );
}
