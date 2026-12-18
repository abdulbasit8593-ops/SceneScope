import { create } from 'zustand';

/** Which scene is playing (with sound) and which is previewing on hover. Rows subscribe to a boolean, so only the
 *  two rows involved re-render when this changes. */
interface Player {
  active: number | null;
  preview: number | null;
  seek: { n: number; t: number } | null;
}

export const usePlayer = create<Player>(() => ({ active: null, preview: null, seek: null }));

export function play(n: number, t?: number) {
  usePlayer.setState({ active: n, preview: null, seek: t != null ? { n, t } : null });
}

export function stop() {
  usePlayer.setState({ active: null, seek: null });
}

export function setPreview(n: number | null) {
  if (usePlayer.getState().preview !== n) usePlayer.setState({ preview: n });
}
