# 低版本浏览器构建

默认构建的基线是 `chrome103`。部分终端只能使用更旧的内核（实测过 Chromium 90、Firefox 78 ESR），默认产物在这些内核上解析失败、整页黑屏（#280）。为这类环境提供一个 opt-in 的构建：

```bash
cd web
VITE_LEGACY_BROWSERS=1 pnpm build      # 或 npm run build
```

与默认构建的差别只有两处，都由 `web/vite.config.ts` 里的 `VITE_LEGACY_BROWSERS` 控制：

1. **语法目标**：`build.target` / `cssTarget` 从 `chrome103` 降到 `['chrome90', 'firefox78']`，esbuild 把 class static block、私有字段、`??=` 等降级。
2. **运行时 API**：产物多一个 `assets/legacy-polyfills-<hash>.js`（内容哈希命名，避免固定文件名被静态服务缓存），`index.html` 里用普通 `<script>` 在所有 module script 之前引入。内容见 `web/legacy/polyfills.ts`：`Array.prototype.at`、`Object.hasOwn`、`structuredClone`、`findLast`、`toSorted`、`AggregateError`、`Promise.any/withResolvers`、`Intl.Segmenter`、`crypto.randomUUID`（Chrome 92+ 且只在安全上下文暴露，内网 http 部署拿不到）、`WeakRef`/`FinalizationRegistry`（强引用顶替）。

## 镜像里自带，部署时一个变量切换

Dockerfile 会同时构建两份前端打进同一个镜像：`/app/web/dist`（默认）和 `/app/web/dist-legacy`（低版本）。不另出镜像 tag。部署时给容器加环境变量：

```
BLADE_HUB_WEB_DIST_DIR=/app/web/dist-legacy
```

不设就是默认前端。blade-service-deployer 里对应 `.env` 的 `WEB_LEGACY_BROWSERS=1`。

## 为什么 polyfill 不由入口 import

Vite 会把 `index.html` 里的 module script 合并成一个入口，入口静态依赖的 chunk 先于入口体执行。polyfill 如果是入口里的一条 `import`，赶不上这些 chunk 顶层的调用。普通 `<script>` 在 HTML 解析时同步执行，一定早于所有 deferred 的 module script。

## 不保证的部分

- 这是「能用」而不是「一致」：老内核上没有的 CSS 能力不会被补齐。BH 用 Tailwind 3，目前没有发现布局问题。
- 低于 Chromium 90 / Firefox 78 的内核没有验证过。
- 默认构建不受影响。镜像里两份前端都有，部署时用 `BLADE_HUB_WEB_DIST_DIR` 切换即可，不需要手工构建替换；上面的构建命令只在本地调试或用旧镜像时才用得上。

## 维护

新增依赖或新写的代码用到了更高版本才有的 API 时，默认构建不会有任何提示。需要继续支持这类终端时，在 `web/legacy/polyfills.ts` 补上对应条目，并用旧内核过一遍首屏。
