import { defineConfig } from 'vitest/config';
import react from '@vitejs/plugin-react';

/**
 * WO-0004 workbench. The dev server proxies the frozen API to the local backend;
 * nothing here reaches the public internet at build or run time.
 */
export default defineConfig({
  plugins: [react()],
  server: {
    port: 5175,
    host: '127.0.0.1',
    proxy: {
      '/api': {
        target: 'http://127.0.0.1:8000',
        changeOrigin: false,
      },
    },
  },
  preview: { port: 4175, host: '127.0.0.1', strictPort: true },
  build: {
    target: 'es2022',
    assetsInlineLimit: 0,
    chunkSizeWarningLimit: 1200,
  },
  test: {
    globals: true,
    environment: 'happy-dom',
    include: ['tests/**/*.test.{ts,tsx}'],
    exclude: ['node_modules/**'],
  },
});
