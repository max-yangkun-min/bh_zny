import tailwindcss from '@tailwindcss/vite'
import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

// 仅 dev proxy 使用,pnpm build 不读这段,所以不会进生产 bundle。
// 默认端口跟 skill_registry/.env 里 SKILL_REGISTRY_PORT 和 config.py 默认值
// 保持一致(8010)。跨机器联调用 VITE_API_TARGET 整体覆盖(含 scheme/host)。
const apiTarget =
  process.env.VITE_API_TARGET ??
  `http://localhost:${process.env.SKILL_REGISTRY_PORT ?? '8010'}`

export default defineConfig({
  plugins: [react(), tailwindcss()],
  server: {
    port: 6173,
    proxy: {
      '/api': { target: apiTarget },
    },
  },
})
