import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

// Flask serves the built booth at /booth/ (see booth.py). In development Flask
// redirects /booth/ to this dev server, which runs on its own port so it can
// sit alongside the studio's dev server on 5173. API calls and uploaded images
// are proxied to Flask so the login session cookie is shared.
const FLASK_DEV_SERVER = 'http://localhost:5000'

// https://vite.dev/config/
export default defineConfig({
  base: '/booth/',
  plugins: [react()],
  // The segmentation worker is an ES module in dev; build it the same way.
  worker: {
    format: 'es',
  },
  server: {
    port: 5174,
    strictPort: true,
    proxy: {
      '/api': FLASK_DEV_SERVER,
      '/static': FLASK_DEV_SERVER,
    },
  },
})
