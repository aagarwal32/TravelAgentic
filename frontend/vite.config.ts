import tailwindcss from '@tailwindcss/vite'
import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

// https://vite.dev/config/
export default defineConfig({
  plugins: [react(), tailwindcss()],
  // Same-origin /api calls in dev, so the backend needs no CORS entry for Vite
  server: { proxy: { '/api': 'http://localhost:8000' } },
})
