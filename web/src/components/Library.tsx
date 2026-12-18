import { confirm } from 'mdui/functions/confirm.js';
import { memo, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { useShallow } from 'zustand/react/shallow';
import { api } from '../api';
import { stagger } from '../anim';
import { go } from '../hooks';
import { forgetProject, openNew, rerun, useStore } from '../store';
import type { Job, LibraryEntry } from '../types';
import { ago, duration, toast } from '../util';
import { JobCard, UploadCard } from './JobCard';
import { Loading } from './Loading';

const RECENT_S = 15 * 60;

function visibleJobs(order: string[], jobs: Record<string, Job>, dismissed: Record<string, true>): Job[] {
  const now = Date.now() / 1000;
  return order
    .map((id) => jobs[id])
    .filter((j) => j && !dismissed[j.id] && (j.status === 'running' || j.status === 'queued' || now - (j.finished ?? now) < RECENT_S))
    .reverse();
}

export function Library() {
  const library = useStore((s) => s.library);
  const jobs = useStore(useShallow((s) => visibleJobs(s.jobOrder, s.jobs, s.dismissed)));
  const uploads = useStore((s) => s.uploads);
  const [query, setQuery] = useState('');
  const grid = useRef<HTMLDivElement>(null);
  const animated = useRef(false);

  const items = useMemo(() => {
    const q = query.trim().toLowerCase();
    return (library || []).filter((p) => !q || p.name.toLowerCase().includes(q) || p.video.toLowerCase().includes(q));
  }, [library, query]);

  useLayoutEffect(() => {
    if (!animated.current && grid.current && items.length) {
      animated.current = true;
      stagger(grid.current.querySelectorAll('.pcard'));
    }
  }, [items.length]);

  if (library === null) return <Loading label="Loading your videos…" />;

  const empty = library.length === 0 && jobs.length === 0 && uploads.length === 0;

  return (
    <div className="page library">
      {empty ? (
        <EmptyState />
      ) : (
        <>
          <div className="lib-head">
            <div>
              <h1 className="headline">Your videos</h1>
              <p className="muted">Each video is analysed once on this PC. AI agents then read the results instead of the video.</p>
            </div>
            <mdui-button variant="filled" onClick={() => openNew()}>
              <mdui-icon-add slot="icon"></mdui-icon-add>
              Analyse a video
            </mdui-button>
          </div>

          {(jobs.length > 0 || uploads.length > 0) && (
            <section className="jobs">
              {uploads.map((u) => (
                <UploadCard key={u.id} u={u} />
              ))}
              {jobs.map((j) => (
                <JobCard key={j.id} job={j} />
              ))}
            </section>
          )}

          {library.length > 0 && (
            <>
              <div className="section-head">
                <h2 className="title">Analysed</h2>
                <span className="muted">{library.length}</span>
                <span className="spacer" />
                {library.length > 6 && (
                  <mdui-text-field
                    className="lib-search"
                    variant="outlined"
                    placeholder="Search"
                    clearable
                    value={query}
                    onInput={(e) => setQuery((e.currentTarget as HTMLInputElement).value)}
                  >
                    <mdui-icon-search slot="icon"></mdui-icon-search>
                  </mdui-text-field>
                )}
              </div>
              <div className="pgrid" ref={grid}>
                {items.map((p) => (
                  <ProjectCard key={p.id} p={p} />
                ))}
              </div>
            </>
          )}
        </>
      )}
    </div>
  );
}

const ProjectCard = memo(function ProjectCard({ p }: { p: LibraryEntry }) {
  const portrait = p.height > p.width;
  const thumb = p.poster ? `/media/${p.id}/${p.poster}?v=${encodeURIComponent(p.updated)}` : '';
  const big = p.poster ? `/media/${p.id}/${p.poster.replace(/^thumbs\//, 'frames/')}?v=${encodeURIComponent(p.updated)}` : '';

  const forget = async (e: React.MouseEvent) => {
    e.stopPropagation();
    try {
      await confirm({
        headline: 'Remove from the list?',
        description: 'Only the entry in SceneScope is removed. The analysis folder and your video stay on disk.',
        confirmText: 'Remove',
        cancelText: 'Cancel',
        closeOnOverlayClick: true,
        closeOnEsc: true,
      });
    } catch {
      return;
    }
    await forgetProject(p.id);
    toast(`${p.name} removed from the list`);
  };

  return (
    <mdui-card
      className={`pcard${p.exists ? '' : ' missing'}`}
      variant="filled"
      clickable={p.exists}
      onClick={() => p.exists && go(`#/p/${p.id}`)}
      title={p.video}
    >
      <div className={`pthumb${portrait ? ' portrait' : ''}`}>
        {thumb ? (
          <img src={portrait ? thumb : big} alt="" loading="lazy" decoding="async" />
        ) : (
          <mdui-icon-movie className="pthumb-icon"></mdui-icon-movie>
        )}
        <span className="pdur">{duration(p.duration)}</span>
        {p.status !== 'done' && <span className={`pstatus ${p.status}`}>{p.status === 'processing' ? 'In progress' : p.status === 'incomplete' ? 'Incomplete' : p.status}</span>}
      </div>
      <div className="pbody">
        <div className="pname">{p.name}</div>
        <div className="pmeta">
          {p.exists ? (
            <>
              {p.scenes} scenes · {p.words ? `${p.words} words` : 'no speech'}
            </>
          ) : (
            <span className="bad">Folder moved or deleted</span>
          )}
        </div>
        {p.exists && <div className="pmeta">Analysed {ago(p.updated)}</div>}
      </div>
      <div className="pmenu" onClick={(e) => e.stopPropagation()}>
        <mdui-dropdown placement="bottom-end">
          <mdui-button-icon slot="trigger" aria-label="More">
            <mdui-icon-more-vert></mdui-icon-more-vert>
          </mdui-button-icon>
          <mdui-menu>
            {p.exists && (
              <mdui-menu-item onClick={() => api.reveal(p.id).catch((e: Error) => toast(e.message, 'error'))}>
                <mdui-icon-folder-open slot="icon"></mdui-icon-folder-open>
                Open folder
              </mdui-menu-item>
            )}
            {p.exists && (
              <mdui-menu-item onClick={() => rerun(p.id, null, `${p.name}: full analysis`)}>
                <mdui-icon-refresh slot="icon"></mdui-icon-refresh>
                Analyse again
              </mdui-menu-item>
            )}
            <mdui-menu-item onClick={forget}>
              <mdui-icon-delete-outline slot="icon"></mdui-icon-delete-outline>
              Remove from list
            </mdui-menu-item>
          </mdui-menu>
        </mdui-dropdown>
      </div>
    </mdui-card>
  );
});

function EmptyState() {
  return (
    <div className="empty">
      <div className="empty-art" aria-hidden="true">
        <mdui-icon-video-library></mdui-icon-video-library>
      </div>
      <h1 className="headline">Analyse your first video</h1>
      <p className="muted">
        SceneScope finds every cut, picks the frames an AI needs, extracts the audio and writes every word with its exact time. Claude Code, Gemini or
        any agent then reads that package instead of the video.
      </p>
      <div className="empty-actions">
        <mdui-button variant="filled" onClick={() => openNew()}>
          <mdui-icon-folder-open slot="icon"></mdui-icon-folder-open>
          Choose videos
        </mdui-button>
      </div>
      <p className="muted small">or drop video files anywhere on this window</p>
    </div>
  );
}
