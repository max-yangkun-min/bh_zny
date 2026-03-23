import tailwindcss from '@tailwindcss/vite'
import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

export default defineConfig({
  plugins: [react(), tailwindcss()],
  server: {
    port: 6173,
    proxy: {
      '/skills': 'http://localhost:8010',
      '/health': 'http://localhost:8010',
    },
  },
})
