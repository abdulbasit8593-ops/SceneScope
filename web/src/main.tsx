import './mdui';
import '@fontsource-variable/roboto-flex/index.css';
import '@fontsource/roboto-mono/latin-400.css';
import '@fontsource/roboto-mono/latin-500.css';
import './styles.css';
import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import { setColorScheme } from 'mdui/functions/setColorScheme.js';
import { setTheme } from 'mdui/functions/setTheme.js';
import App from './App';
import { useStore } from './store';
import { gsap } from './anim';

setTheme(useStore.getState().theme);
document.documentElement.classList.remove('boot-light');
setColorScheme('#0b6e99'); // M3 dynamic colour from one seed: every token (primary, surfaces, outline…) derives from it

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <App />
  </StrictMode>,
);

const boot = document.getElementById('boot');
if (boot) gsap.to(boot, { autoAlpha: 0, duration: 0.25, delay: 0.05, onComplete: () => boot.remove() });
