import { useEffect, useLayoutEffect, useRef } from 'react';
import { enter } from './anim';
import { AppBar } from './components/AppBar';
import { DropOverlay } from './components/DropOverlay';
import { Library } from './components/Library';
import { NewAnalysis } from './components/NewAnalysis';
import { ProjectView } from './components/ProjectView';
import { SettingsDialog } from './components/SettingsDialog';
import { useRoute, useWindowEvent } from './hooks';
import { init } from './store';

let libraryScroll = 0;

export default function App() {
  const route = useRoute();
  const main = useRef<HTMLElement>(null);
  const pageKey = route.name === 'project' ? `p-${route.id}` : 'library';

  useEffect(() => {
    init();
  }, []);

  useWindowEvent(
    'scroll',
    () => {
      if (document.querySelector('main > .library')) libraryScroll = window.scrollY; // not while the page is being swapped
    },
    route.name === 'library',
  );

  // Page change: restore or reset the scroll position, then slide the new page in.
  useLayoutEffect(() => {
    window.scrollTo(0, route.name === 'library' ? libraryScroll : 0);
    enter(main.current);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [pageKey]);

  return (
    <>
      <AppBar route={route} />
      <main ref={main} key={pageKey}>
        {route.name === 'library' ? <Library /> : <ProjectView id={route.id} scene={route.scene} />}
      </main>
      <NewAnalysis />
      <SettingsDialog />
      <DropOverlay />
    </>
  );
}
