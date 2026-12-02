import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

// Dev: the React app on :5173 talks to the FastAPI backend on :8000 through this proxy (same origin, so the
// Web Audio analyser can read the streamed speech). Prod: `npm run build` and FastAPI serves web/dist on :8000.
export default defineConfig({
  plugins: [react()],
  server: { port: 5173, proxy: { '/api': { target: 'http://127.0.0.1:8000', changeOrigin: true } } },
})
