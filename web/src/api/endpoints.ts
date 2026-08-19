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

export function loadPublicEndpoints(): Promise<PublicEndpoints> {
  if (!cached) {
    const url = new URL(`${import.meta.env.BASE_URL}config.json`, window.location.origin).toString();
    cached = fetch(url, { credentials: "omit" })
      // 非 2xx 也要走 catch：否则 502/503 会被解析成空表并**永久**缓存，
      // 后端恢复后本页面会话再也不会重取。
      .then((r) => {
        if (!r.ok) throw new Error(`config.json: HTTP ${r.status}`);
        return r.json();
      })
      .then((data) => {
        const services = data && typeof data === "object" ? data.services : null;
        if (!services || typeof services !== "object") return {};
        const out: PublicEndpoints = {};
        for (const [k, v] of Object.entries(services as Record<string, unknown>)) {
          if (typeof v === "string" && v.trim()) {
            out[k as ServiceName] = v.trim().replace(/\/$/, "");
          }
        }
        return out;
      })
      // 取不到就是「未配置」——调用方隐藏对应跳转入口，绝不猜地址。
      // 但别把一次瞬时失败（滚动重启/502）永久缓存成空表：清掉缓存让后续调用重试。
      .catch(() => {
        cached = null;
        return {};
      });
  }
  return cached;
}
