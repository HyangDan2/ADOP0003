import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

// The offline product serves `dist/` from the same origin as `/api/v2`.
// During development the prototype talks to the reference API on 127.0.0.1:8123.
export default defineConfig({
  plugins: [react()],
  base: '/',
  server: {
    port: 5176,
    strictPort: true,
    proxy: {
      '/api': 'http://127.0.0.1:8123',
    },
  },
  build: {
    outDir: 'dist',
    emptyOutDir: true,
    sourcemap: false,
  },
});
