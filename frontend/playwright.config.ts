import { defineConfig } from '@playwright/test'

const baseURL = 'http://127.0.0.1:4176'

export default defineConfig({
  testDir: './tests',
  use: { baseURL, channel: process.env.PLAYWRIGHT_CHANNEL, viewport: { width: 1280, height: 800 } },
  webServer: {
    command: 'npm run dev -- --host 127.0.0.1 --port 4176 --strictPort',
    env: { VITE_USE_MOCK: 'false', VITE_MAPBOX_TOKEN: '' },
    url: baseURL,
  },
})
