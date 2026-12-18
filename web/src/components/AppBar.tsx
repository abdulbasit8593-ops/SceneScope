import { setTheme } from 'mdui/functions/setTheme.js';
import { useEffect } from 'react';
import { Spinner } from './Loading';
import { go, type Route } from '../hooks';
import { setLocal, useStore, type ThemeMode } from '../store';

const NEXT: Record<ThemeMode, ThemeMode> = { dark: 'light', light: 'auto', auto: 'dark' };
const LABEL: Record<ThemeMode, string> = { dark: 'Dark theme', light: 'Light theme', auto: 'Theme follows Windows' };

export function AppBar({ route }: { route: Route }) {
  const theme = useStore((s) => s.theme);
  const connected = useStore((s) => s.connected);
  const title = useStore((s) => (route.name === 'project' ? s.projects[route.id]?.source.name ?? 'Loading…' : 'SceneScope'));
  const running = useStore((s) => Object.values(s.jobs).filter((j) => j.status === 'running' || j.status === 'queued').length);

  useEffect(() => {
    setTheme(theme);
  }, [theme]);

  return (
    <mdui-top-app-bar scroll-behavior="elevate" className="appbar">
      {route.name === 'project' ? (
        <mdui-button-icon onClick={() => go('#/')} aria-label="Back to your videos">
          <mdui-icon-arrow-back></mdui-icon-arrow-back>
        </mdui-button-icon>
      ) : (
        <span className="logo" aria-hidden="true">
          <i />
          <i />
          <i />
        </span>
      )}
      <mdui-top-app-bar-title>
        <span className="appbar-title">{title}</span>
      </mdui-top-app-bar-title>
      {!connected && (
        <span className="conn">
          <Spinner size={18} />
          Connecting…
        </span>
      )}
      {route.name === 'project' && running > 0 && (
        <mdui-button variant="text" onClick={() => go('#/')}>
          <Spinner slot="icon" size={18} />
          {running === 1 ? '1 job running' : `${running} jobs running`}
        </mdui-button>
      )}
      <mdui-button-icon onClick={() => setLocal('theme', NEXT[theme])} aria-label={LABEL[theme]} title={LABEL[theme]}>
        {theme === 'dark' ? <mdui-icon-dark-mode></mdui-icon-dark-mode> : theme === 'light' ? <mdui-icon-light-mode></mdui-icon-light-mode> : <mdui-icon-brightness-auto></mdui-icon-brightness-auto>}
      </mdui-button-icon>
      <mdui-button-icon onClick={() => useStore.setState({ settingsOpen: true })} aria-label="Settings" title="Settings">
        <mdui-icon-settings></mdui-icon-settings>
      </mdui-button-icon>
    </mdui-top-app-bar>
  );
}
