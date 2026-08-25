// 公开服务表——浏览器侧的地址来源（线上部署方案 RFC v2.1 阶段一）。
//
// 自定位取表：从部署根目录取 config.json（import.meta.env.BASE_URL = vite base，
// 默认 "/"）。构建产物里不带任何环境地址，同一份 dist 在盒子/内网/线上都能用。
//
// 别用 document.baseURI：页面没有 <base>，深链刷新（如直接打开 /solutions/upload）
// 会把它解析成 /solutions/config.json，被 SPA fallback 返回 index.html，
// JSON 解析失败后整张表被吞成空——表现是「从首页进正常、刷新后入口全没了」。
// 自己的 API 不查表，继续走相对路径（见 buildApiUrl）。

export type ServiceName = "os" | "hub" | "agent" | "oauth" | "llmGateway" | "gitea" | "tile";

export type PublicEndpoints = Partial<Record<ServiceName, string>>;

let cached: Promise<PublicEndpoints> | null = null;

// 滚动重启期间 /config.json 可能短暂 502/503。调用方（RuntimeProvider）只在挂载时
// 取一次表，光清缓存没用——没人会再来取，入口就在整个 SPA 会话里一直隐藏。
// 所以重试在这里做完：三次、退避 0.5s/1.5s，覆盖一次容器重启的窗口。
const RETRY_DELAYS_MS = [500, 1500];

// 每次尝试的超时。没有它，一个「连得上但不返回」的 /config.json（半开连接、
// 后端卡死）会让 fetch 永远不 reject：重试循环推进不了，RuntimeProvider 卡在
// Promise.all 上，整个 SPA 停在加载页——比降级成空表严重得多。
const ATTEMPT_TIMEOUT_MS = 5000;

const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));

function parseTable(data: unknown): PublicEndpoints {
  const services = data && typeof data === "object" ? (data as { services?: unknown }).services : null;
  if (!services || typeof services !== "object") return {};
  const out: PublicEndpoints = {};
  for (const [k, v] of Object.entries(services as Record<string, unknown>)) {
    if (typeof v === "string" && v.trim()) {
      out[k as ServiceName] = v.trim().replace(/\/$/, "");
    }
  }
  return out;
}

async function fetchTable(url: string): Promise<PublicEndpoints> {
  // 用 AbortController + setTimeout 而不是 AbortSignal.timeout()：后者要 Chrome 103+，
  // 正好卡在本项目的构建目标线上（vite build.target = chrome103）。
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), ATTEMPT_TIMEOUT_MS);
  try {
    const r = await fetch(url, { credentials: "omit", signal: ctrl.signal });
    // 非 2xx 必须当失败：否则 502/503 会被当成「表是空的」缓存下来。
    if (!r.ok) throw new Error(`config.json: HTTP ${r.status}`);
    return parseTable(await r.json());
  } finally {
    clearTimeout(timer);
  }
}

export function loadPublicEndpoints(): Promise<PublicEndpoints> {
  if (!cached) {
    const url = new URL(`${import.meta.env.BASE_URL}config.json`, window.location.origin).toString();
    cached = (async () => {
      for (let attempt = 0; ; attempt++) {
        try {
          return await fetchTable(url);
        } catch {
          if (attempt >= RETRY_DELAYS_MS.length) break;
          await sleep(RETRY_DELAYS_MS[attempt]);
        }
      }
      // 重试完仍取不到就是「未配置」——调用方隐藏对应跳转入口，绝不猜地址。
      // 同时丢掉缓存，让后续（新页面/新组件）的调用还能再试一次。
      cached = null;
      return {};
    })();
  }
  return cached;
}
