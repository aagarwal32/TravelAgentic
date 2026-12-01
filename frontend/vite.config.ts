import tailwindcss from '@tailwindcss/vite'
import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

// https://vite.dev/config/
export default defineConfig({
  plugins: [react(), tailwindcss()],
  // Same-origin /api calls in dev, so the backend needs no CORS entry for Vite. The proxy
  // keeps the browser's Host (changeOrigin: false), which the sign-in routes' same-origin
  // check compares with Origin. API_TARGET points it at another backend (e.g. a test one).
  server: { proxy: { '/api': { target: process.env.API_TARGET ?? 'http://localhost:8000', changeOrigin: false } } },
})
