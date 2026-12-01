import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

export default defineConfig({
  plugins: [react()],
  server: {
    port: 3000,
    strictPort: true,
    proxy: {
      '/api': {
        target: 'http://127.0.0.1:8000',
        changeOrigin: true,
      },
      '/health': {
        target: 'http://127.0.0.1:8000',
        changeOrigin: true,
      },
      '/employees': {
        target: 'http://127.0.0.1:8000',
        changeOrigin: true,
      },
      '/corrections': {
        target: 'http://127.0.0.1:8000',
        changeOrigin: true,
      },
      '/submissions': {
        target: 'http://127.0.0.1:8000',
        changeOrigin: true,
      },
      '/exports': {
        target: 'http://127.0.0.1:8000',
        changeOrigin: true,
      },
      '/audit-events': {
        target: 'http://127.0.0.1:8000',
        changeOrigin: true,
      },
      '/auth': {
        target: 'http://127.0.0.1:8000',
        changeOrigin: true,
      },
    },
  },
});
