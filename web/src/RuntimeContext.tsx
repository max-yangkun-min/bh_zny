import { createContext, useContext, useEffect, useState } from "react";
import type { ReactNode } from "react";
import { buildApiUrl } from "./api/http";
import { loadPublicEndpoints } from "./api/endpoints";

export type RuntimeMode = "gitea" | "local";

interface RuntimeInfo {
  mode: RuntimeMode;
  auth_enabled: boolean;
  legacy_migration_enabled?: boolean;
  app_version?: string | null;
  auth_mock?: boolean;
  kb_supported_ext?: string[];
  skill_archive_days?: number;
}

interface RuntimeContextValue extends RuntimeInfo {
  loaded: boolean;
  isLocal: boolean;
  legacyMigrationEnabled: boolean;
  // blade-agent 站点地址（公开服务表 services.agent，空=隐藏编辑/对话/AI 辅助入口）。
  bladeAgentUrl: string;
  // blade-os 站点地址（公开服务表 services.os，空=隐藏「上传镜像」跳转）。
  bladeOsUrl: string;
  // 应用版本（后端 pyproject 版本），空=侧边栏不显示。
  appVersion: string;
  // mock 鉴权：登出时不跳外部 SSO（mock 没有真 casdoor，跳了会 404 跳死）。
  authMock: boolean;
  // 知识库可上传的扩展名（后端 SUPPORTED_EXT 直出）。空数组=后端没给，
  // 上传框就不设 accept（宁可让用户选中后由服务端明确报 415，也别在前端误挡合法文件）。
  kbSupportedExt: string[];
  // 删除进归档区保留几天，0 = 删除即真删（不能恢复）
  archiveDays: number;
}

// 默认按 gitea 假定——后端探测前先 render 一下没问题（loaded=false 阻塞看用的话也行）。
const DEFAULT: RuntimeContextValue = {
  mode: "gitea",
  auth_enabled: true,
  loaded: false,
  isLocal: false,
  legacyMigrationEnabled: false,
  bladeAgentUrl: "",
  bladeOsUrl: "",
  appVersion: "",
  authMock: false,
  kbSupportedExt: [],
  archiveDays: 0,
};

const RuntimeContext = createContext<RuntimeContextValue>(DEFAULT);

export function RuntimeProvider({ children }: { children: ReactNode }) {
  const [info, setInfo] = useState<RuntimeContextValue>(DEFAULT);

  useEffect(() => {
    // 两路并行：/api/runtime 是本服务的运行时开关，config.json 是跨服务地址表。
    Promise.all([
      fetch(buildApiUrl("/api/runtime"), { credentials: "include" })
        .then((r) => (r.ok ? r.json() : null))
        .catch(() => null),
      loadPublicEndpoints(),
    ])
      .then(([data, endpoints]: [RuntimeInfo | null, Awaited<ReturnType<typeof loadPublicEndpoints>>]) => {
        const addresses = {
          bladeAgentUrl: endpoints.agent ?? "",
          bladeOsUrl: endpoints.os ?? "",
        };
        if (!data) {
          setInfo({ ...DEFAULT, ...addresses, loaded: true });
          return;
        }
        setInfo({
          mode: data.mode,
          auth_enabled: data.auth_enabled,
          loaded: true,
          isLocal: data.mode === "local",
          legacyMigrationEnabled: Boolean(data.legacy_migration_enabled),
          ...addresses,
          appVersion: (data.app_version ?? "").trim(),
          authMock: Boolean(data.auth_mock),
          kbSupportedExt: Array.isArray(data.kb_supported_ext) ? data.kb_supported_ext : [],
          archiveDays: Number(data.skill_archive_days) || 0,
        });
      })
      .catch(() => setInfo({ ...DEFAULT, loaded: true }));
  }, []);

  // 阻塞 children 直到 /api/runtime 返回——避免在 isLocal=false 的默认值下
  // 短暂错显 Gitea-only 控件（如「新建 Skill」、安装按钮）。
  if (!info.loaded) {
    return (
      <div className="min-h-screen bg-gray-950 flex items-center justify-center text-gray-500 text-sm">
        加载中…
      </div>
    );
  }
  return <RuntimeContext.Provider value={info}>{children}</RuntimeContext.Provider>;
}

// eslint-disable-next-line react-refresh/only-export-components
export function useRuntime(): RuntimeContextValue {
  return useContext(RuntimeContext);
}
