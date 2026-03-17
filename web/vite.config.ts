import tailwindcss from '@tailwindcss/vite'
import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

export default defineConfig({
  plugins: [react(), tailwindcss()],
  server: {
    proxy: {
      '/skills': 'http://localhost:8765',
      '/health': 'http://localhost:8765',
      '/mcp': 'http://localhost:8765',
      '/tools': 'http://localhost:8765',
    },
  },
})
