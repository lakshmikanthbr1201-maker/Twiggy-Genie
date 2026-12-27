import { defineConfig, loadEnv } from 'vite';
import tailwindcss from '@tailwindcss/vite';

export default defineConfig(({ command, mode }) => {
  if (command === 'build' && process.env.VERCEL_ENV === 'production' &&
      !loadEnv(mode, process.cwd(), 'VITE_').VITE_API_BASE_URL?.trim()) {
    throw new Error('Set VITE_API_BASE_URL to the production Render backend origin.');
  }
  return {
    plugins: [tailwindcss()],
    server: {
      proxy: { '/api': process.env.TWIGGY_API_ORIGIN || 'http://127.0.0.1:8000' },
    },
  };
});
