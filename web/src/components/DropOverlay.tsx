import { useEffect, useRef, useState } from 'react';
import { gsap } from '../anim';
import { uploadAndAnalyse } from '../store';

/** Drop video files anywhere on the window. */
export function DropOverlay() {
  const [over, setOver] = useState(false);
  const depth = useRef(0);
  const el = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const hasFiles = (e: DragEvent) => !!e.dataTransfer && Array.from(e.dataTransfer.types).includes('Files');
    const enter = (e: DragEvent) => {
      if (!hasFiles(e)) return;
      e.preventDefault();
      depth.current++;
      setOver(true);
    };
    const overFn = (e: DragEvent) => {
      if (!hasFiles(e)) return;
      e.preventDefault();
      e.dataTransfer!.dropEffect = 'copy';
    };
    const leave = (e: DragEvent) => {
      if (!hasFiles(e)) return;
      depth.current = Math.max(0, depth.current - 1);
      if (!depth.current) setOver(false);
    };
    const drop = (e: DragEvent) => {
      if (!hasFiles(e)) return;
      e.preventDefault();
      depth.current = 0;
      setOver(false);
      const files = Array.from(e.dataTransfer!.files);
      if (files.length) uploadAndAnalyse(files);
    };
    window.addEventListener('dragenter', enter);
    window.addEventListener('dragover', overFn);
    window.addEventListener('dragleave', leave);
    window.addEventListener('drop', drop);
    return () => {
      window.removeEventListener('dragenter', enter);
      window.removeEventListener('dragover', overFn);
      window.removeEventListener('dragleave', leave);
      window.removeEventListener('drop', drop);
    };
  }, []);

  useEffect(() => {
    if (!el.current) return;
    gsap.to(el.current, { autoAlpha: over ? 1 : 0, duration: over ? 0.18 : 0.14 });
    gsap.to(el.current.firstElementChild, { scale: over ? 1 : 0.94, duration: 0.3 });
  }, [over]);

  return (
    <div className="drop" ref={el} aria-hidden={!over}>
      <div className="drop-box">
        <mdui-icon-upload-file></mdui-icon-upload-file>
        <b>Drop to analyse</b>
        <span>The video is copied into SceneScope first. To keep results next to the original file, use “Choose videos”.</span>
      </div>
    </div>
  );
}
