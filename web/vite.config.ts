import tailwindcss from '@tailwindcss/vite'
import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

export default defineConfig({
  plugins: [react(), tailwindcss()],
  server: {
    proxy: {
      '/skills': 'http://localhost:4873',
      '/health': 'http://localhost:4873',
      '/mcp/endpoints': 'http://localhost:4873',
      '/mcp/logs': 'http://localhost:4873',
      '/tools': 'http://localhost:4873',
    },
  },
})
