import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

// 仅 dev proxy 使用,pnpm build 不读这段,所以不会进生产 bundle。
// 默认端口跟 blade_hub/.env 里 BLADE_HUB_PORT 和 config.py 默认值
// 保持一致(8010)。跨机器联调用 VITE_API_TARGET 整体覆盖(含 scheme/host)。
const apiTarget =
  process.env.VITE_API_TARGET ??
  `http://localhost:${process.env.BLADE_HUB_PORT ?? '8010'}`

export default defineConfig({
  plugins: [react()],
  build: {
    target: 'chrome103',
    cssTarget: 'chrome103',
  },
  server: {
    port: 6173,
    proxy: {
      // /api 与 /config.json 同去处：后端在哪，环境视图就从哪来。
      '/api': { target: apiTarget },
      '/config.json': { target: apiTarget },
    },
  },
})
