import { resolve } from 'node:path'
import { build, type Plugin, type ResolvedConfig } from 'vite'

export const LEGACY_POLYFILLS_FILE = 'legacy-polyfills.js'

/**
 * 低版本浏览器构建用：把 legacy/polyfills.ts 单独打成 IIFE 放进产物根目录，并在 index.html 里
 * 用普通 <script> 引入。普通脚本在解析时同步执行，一定早于所有 deferred 的 module script。
 *
 * 不能让入口 import 它：Vite 会把同一份 index.html 里的 module script 合并成一个入口，
 * 入口静态依赖的 chunk 先于入口体执行，polyfill 赶不上这些 chunk 顶层的调用。
 */
export function legacyPolyfills(targets: string[]): Plugin {
  let config: ResolvedConfig
  return {
    name: 'legacy-polyfills',
    apply: 'build',
    configResolved(resolved) {
      config = resolved
    },
    transformIndexHtml() {
      return [{ tag: 'script', attrs: { src: `${config.base}${LEGACY_POLYFILLS_FILE}` }, injectTo: 'head-prepend' }]
    },
    async closeBundle() {
      await build({
        configFile: false,
        root: config.root,
        logLevel: 'warn',
        publicDir: false,
        build: {
          target: targets,
          outDir: config.build.outDir,
          emptyOutDir: false,
          minify: true,
          lib: {
            entry: resolve(config.root, 'legacy/polyfills.ts'),
            formats: ['iife'],
            name: '__bladeLegacyPolyfills',
            fileName: () => LEGACY_POLYFILLS_FILE,
          },
        },
      })
    },
  }
}
