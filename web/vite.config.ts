import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'
import { legacyPolyfills } from './vite-plugins/legacy-polyfills'

// 仅 dev proxy 使用,pnpm build 不读这段,所以不会进生产 bundle。
// 默认端口跟 blade_hub/.env 里 BLADE_HUB_PORT 和 config.py 默认值
// 保持一致(8010)。跨机器联调用 VITE_API_TARGET 整体覆盖(含 scheme/host)。
const apiTarget =
  process.env.VITE_API_TARGET ??
  `http://localhost:${process.env.BLADE_HUB_PORT ?? '8010'}`

// 低版本浏览器构建：VITE_LEGACY_BROWSERS=1 pnpm build。
// 面向只能用旧内核的终端（实测 Chromium 90 / Firefox 78 ESR）：语法按这两个目标降级，
// 并注入 legacy-polyfills.js。默认构建不受影响，基线仍是 chrome103。见 docs/legacy-browser-build.md。
const legacyBrowsers = process.env.VITE_LEGACY_BROWSERS === '1'
const buildTargets = legacyBrowsers ? ['chrome90', 'firefox78'] : ['chrome103']

export default defineConfig({
  plugins: [react(), ...(legacyBrowsers ? [legacyPolyfills(buildTargets)] : [])],
  build: {
    target: buildTargets,
    cssTarget: buildTargets,
    sourcemap: false,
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
