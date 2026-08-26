// ponytail: 这些 localStorage/sessionStorage key 故意保留旧 skill_registry_ 前缀——它们是
// 用户浏览器里的持久标识(token / 已装 skill / 隐藏 org),改名会让老用户登出或丢本地状态,
// 且 clearLegacyAuthStorage 靠旧名才清得到遗留数据。内部 key、用户不可见,无需跟随品牌改名。
export const AUTH_TOKEN_STORAGE_KEY = "skill_registry_auth_token";
export const AUTH_IDENTITY_STORAGE_KEY = "skill_registry_auth_identity";

type UnauthorizedHandler = () => void;

let unauthorizedHandler: UnauthorizedHandler | null = null;

export class ApiError extends Error {
  status: number;
  detail: unknown;

  constructor(message: string, status: number, detail: unknown) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.detail = detail;
  }
}

// 前端一律打同源 /api（FastAPI 同源托管 dist + 反代）。保留这层薄封装只为不动几十处
// 调用方；不再有构建期的 VITE_API_BASE_URL 烤死在 bundle 里。
export function buildApiUrl(path: string): string {
  return path;
}

// 用 BA 编辑器地址 + skillId 拼出深链。用 URL 构造而非字符串拼接，以正确处理
// base 带子路径/查询串的情况，并拒绝非 http(s) 协议。base 缺失或非法时返回 null，
// 调用方据此隐藏入口。
//
// base 由后端 /api/runtime 在运行时下发（见 RuntimeContext.bladeAgentUrl），不再走
// build 时的 env——那样会把 URL 烤死在镜像里、各 box 无法各配。
export function buildBaSkillEditUrl(skillId: string, base: string): string | null {
  base = String(base ?? "").replace(/\/$/, "");
  if (!base || !skillId) return null;
  let parsed: URL;
  try {
    parsed = new URL(base);
  } catch {
    return null;
  }
  if (parsed.protocol !== "http:" && parsed.protocol !== "https:") return null;
  const basePath = parsed.pathname.replace(/\/$/, "");
  const url = new URL(`${basePath}/studio/skill-editor`, parsed.origin);
  // 保留 base 自带的查询参数（如 ?tenant=acme），再叠加 skill_id——否则带租户/
  // 工作区选择器的编辑器地址会丢上下文，打开错误的编辑器实例。
  url.search = parsed.search;
  url.searchParams.set("skill_id", skillId);
  return url.toString();
}

// 「用智能助手问这个知识库」：打开 BA 首页并预选该知识库。
// 和 buildBaSkillEditUrl 同样用 URL + searchParams 构造：base 自带查询参数
// （如 ?tenant=acme）时，裸字符串拼接会拼出 `...?tenant=acme/?kb=7`，kb 被吞进
// tenant 的值里，租户上下文和知识库选择同时失效。
export function buildBaKbAskUrl(kbId: number | string, base: string): string | null {
  base = String(base ?? "").replace(/\/$/, "");
  if (!base || kbId === "" || kbId === null || kbId === undefined) return null;
  let parsed: URL;
  try {
    parsed = new URL(base);
  } catch {
    return null;
  }
  if (parsed.protocol !== "http:" && parsed.protocol !== "https:") return null;
  const basePath = parsed.pathname.replace(/\/$/, "");
  const url = new URL(`${basePath}/`, parsed.origin);
  url.search = parsed.search;
  url.searchParams.set("kb", String(kbId));
  return url.toString();
}

// 「新建 Skill」从零编辑：打开 BA 技能编辑器但不带 skill_id（= 新建一个空 skill）。
// base 缺失/非法返回 null，调用方据此隐藏「新建 Skill」入口（只留「上传 Skill」）。
export function buildBaSkillNewUrl(base: string): string | null {
  base = String(base ?? "").replace(/\/$/, "");
  if (!base) return null;
  let parsed: URL;
  try {
    parsed = new URL(base);
  } catch {
    return null;
  }
  if (parsed.protocol !== "http:" && parsed.protocol !== "https:") return null;
  const basePath = parsed.pathname.replace(/\/$/, "");
  const url = new URL(`${basePath}/studio/skill-editor`, parsed.origin);
  url.search = parsed.search; // 保留租户/工作区上下文，不带 skill_id = 新建
  return url.toString();
}

// 用 BA 站点地址 + 开场白拼资源 AI 辅助的嵌入聊天深链：{base}/chat?mode=embed&intent=...
// base = RuntimeContext.bladeAgentUrl（后端 /api/runtime 运行时下发，与编辑器同一个 BA
// 地址）。用 URL 构造补 /chat 并保留 base 自带的子路径/查询串（反代子路径不会 404），
// 拒绝非 http(s)。base 缺失/非法返回 null，调用方据此隐藏「AI 辅助」入口。
export function buildBaResourceChatUrl(intent: string, base: string): string | null {
  base = String(base ?? "").replace(/\/$/, "");
  if (!base) return null;
  let parsed: URL;
  try {
    parsed = new URL(base);
  } catch {
    return null;
  }
  if (parsed.protocol !== "http:" && parsed.protocol !== "https:") return null;
  const basePath = parsed.pathname.replace(/\/$/, "");
  const url = new URL(`${basePath}/chat`, parsed.origin);
  url.search = parsed.search; // 保留 base 自带的查询参数（如 ?tenant=）
  url.searchParams.set("mode", "embed");
  url.searchParams.set("intent", intent);
  return url.toString();
}

// AI 辅助入口是否可用（= 配了合法的 bladeAgentUrl）。详情页据此决定显不显示入口。
// 放这里而非 ResourceAIDrawer.tsx：那是组件文件，导出非组件会破坏 fast-refresh
// （react-refresh/only-export-components）。
export function aiAssistAvailable(base: string): boolean {
  return buildBaResourceChatUrl("probe", base) !== null;
}

export function clearLegacyAuthStorage(): void {
  if (typeof window === "undefined") {
    return;
  }
  window.localStorage.removeItem(AUTH_TOKEN_STORAGE_KEY);
  window.sessionStorage.removeItem(AUTH_IDENTITY_STORAGE_KEY);
}

export function registerUnauthorizedHandler(handler: UnauthorizedHandler | null): () => void {
  unauthorizedHandler = handler;
  return () => {
    if (unauthorizedHandler === handler) {
      unauthorizedHandler = null;
    }
  };
}

export function notifyUnauthorized(status: number): void {
  if (status === 401) {
    unauthorizedHandler?.();
  }
}

// SDK 0.4.4+：access JWT 过期时 POST 这里换新 access + refresh cookie。
// SDK BladeAuth.router 在 server 侧挂在 /api/auth 前缀下。
const REFRESH_PATH = "/api/auth/refresh";

// 多个并发 401 同时进来共享一次 refresh：第一个发起，其它都 await 同一份 promise，
// 避免一窝蜂打 /refresh。
let inflightRefresh: Promise<boolean> | null = null;

/** 尝试用 refresh cookie 换一对新 access + refresh cookie。返回是否成功。
 *  exported 给 client.ts 里直 fetch 的几处（upload / download / mutating）也能复用。 */
export async function tryRefreshAuth(): Promise<boolean> {
  if (inflightRefresh) {
    return inflightRefresh;
  }
  inflightRefresh = (async () => {
    try {
      const res = await fetch(buildApiUrl(REFRESH_PATH), {
        method: "POST",
        credentials: "include",
      });
      return res.ok;
    } catch {
      return false;
    } finally {
      inflightRefresh = null;
    }
  })();
  return inflightRefresh;
}

interface FetchJsonOptions {
  skipAuth?: boolean;
}

export function safeParseJson(value: string): unknown {
  try {
    return JSON.parse(value);
  } catch {
    return value;
  }
}

export function parseTags(value: string): string[] {
  return value
    .split(",")
    .map((tag) => tag.trim())
    .filter(Boolean);
}

async function performJsonFetch<T>(
  url: string,
  init: RequestInit | undefined,
  options: FetchJsonOptions | undefined,
  isRetry: boolean,
): Promise<T> {
  const headers = new Headers(init?.headers ?? {});

  const res = await fetch(buildApiUrl(url), {
    ...init,
    credentials: init?.credentials ?? "include",
    headers,
  });

  if (res.status === 401 && !isRetry && url !== REFRESH_PATH && !options?.skipAuth) {
    const refreshed = await tryRefreshAuth();
    if (refreshed) {
      return performJsonFetch<T>(url, init, options, true);
    }
  }

  if (!res.ok) {
    let message = `API error: ${res.status} ${res.statusText}`;
    let detail: unknown = null;
    try {
      const data = (await res.json()) as { detail?: unknown };
      detail = data.detail ?? data;
      if (typeof data.detail === "string") {
        message = data.detail;
      }
    } catch {
      // ignore
    }
    if (!options?.skipAuth) {
      notifyUnauthorized(res.status);
    }
    throw new ApiError(message, res.status, detail);
  }

  if (res.status === 204) {
    return undefined as T;
  }

  return res.json() as Promise<T>;
}

export async function fetchJSON<T>(
  url: string,
  init?: RequestInit,
  options?: FetchJsonOptions,
): Promise<T> {
  return performJsonFetch<T>(url, init, options, false);
}
