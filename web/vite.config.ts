import tailwindcss from '@tailwindcss/vite'
import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

const apiTarget = 'http://localhost:8765'

export default defineConfig({
  plugins: [react(), tailwindcss()],
  server: {
    port: 6173,
    proxy: {
      '/api': { target: apiTarget },
    },
  },
})
