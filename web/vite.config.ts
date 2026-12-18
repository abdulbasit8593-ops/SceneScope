import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

// Custom elements (mdui-*, m3-*) are web components, not React components.
export default defineConfig({
  plugins: [react()],
  base: './',
  build: {
    outDir: '../scenescope/static',
    emptyOutDir: true,
    target: 'es2022',
    chunkSizeWarningLimit: 900,
  },
  server: {
    port: 5173,
    proxy: { '/api': 'http://127.0.0.1:8765', '/media': 'http://127.0.0.1:8765' },
  },
});
