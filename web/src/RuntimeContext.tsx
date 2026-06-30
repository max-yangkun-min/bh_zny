import { createContext, useContext, useEffect, useState } from "react";
import type { ReactNode } from "react";
import { buildApiUrl } from "./api/http";

export type RuntimeMode = "gitea" | "local";

interface RuntimeInfo {
  mode: RuntimeMode;
  auth_enabled: boolean;
  legacy_migration_enabled?: boolean;
  blade_agent_url?: string;
  app_version?: string | null;
  auth_mock?: boolean;
}

interface RuntimeContextValue extends RuntimeInfo {
  loaded: boolean;
  isLocal: boolean;
  legacyMigrationEnabled: boolean;
  // blade-agent 站点地址（运行时由后端 /api/runtime 下发，空=隐藏编辑/对话/AI 辅助入口）。
  bladeAgentUrl: string;
  // 应用版本（后端 pyproject 版本），空=侧边栏不显示。
  appVersion: string;
  // mock 鉴权：登出时不跳外部 SSO（mock 没有真 casdoor，跳了会 404 跳死）。
  authMock: boolean;
}

// 默认按 gitea 假定——后端探测前先 render 一下没问题（loaded=false 阻塞看用的话也行）。
const DEFAULT: RuntimeContextValue = {
  mode: "gitea",
  auth_enabled: true,
  loaded: false,
  isLocal: false,
  legacyMigrationEnabled: false,
  bladeAgentUrl: "",
  appVersion: "",
  authMock: false,
};

const RuntimeContext = createContext<RuntimeContextValue>(DEFAULT);

export function RuntimeProvider({ children }: { children: ReactNode }) {
  const [info, setInfo] = useState<RuntimeContextValue>(DEFAULT);

  useEffect(() => {
    fetch(buildApiUrl("/api/runtime"), { credentials: "include" })
      .then((r) => (r.ok ? r.json() : null))
      .then((data: RuntimeInfo | null) => {
        if (!data) {
          setInfo({ ...DEFAULT, loaded: true });
          return;
        }
        setInfo({
          mode: data.mode,
          auth_enabled: data.auth_enabled,
          loaded: true,
          isLocal: data.mode === "local",
          legacyMigrationEnabled: Boolean(data.legacy_migration_enabled),
          bladeAgentUrl: (data.blade_agent_url ?? "").trim(),
          appVersion: (data.app_version ?? "").trim(),
          authMock: Boolean(data.auth_mock),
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
