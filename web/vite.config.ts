import tailwindcss from '@tailwindcss/vite'
import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'
import type { IncomingMessage } from 'http'

const apiTarget = 'http://localhost:8010'

// Only proxy API requests (Accept: application/json), not browser navigation
function bypassHtmlRequests(req: IncomingMessage) {
  const accept = req.headers.accept ?? ''
  if (accept.includes('text/html')) {
    return req.url // return the URL to skip proxy and serve index.html
  }
  return undefined // proxy the request
}

export default defineConfig({
  plugins: [react(), tailwindcss()],
  server: {
    port: 6173,
    proxy: {
      '/api/auth': apiTarget,
      '/resources': { target: apiTarget, bypass: bypassHtmlRequests },
      '/templates': { target: apiTarget, bypass: bypassHtmlRequests },
      '/skills': { target: apiTarget, bypass: bypassHtmlRequests },
      '/health': apiTarget,
    },
  },
})
