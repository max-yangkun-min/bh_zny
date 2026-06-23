import { useState } from "react";
import { Link } from "react-router-dom";
import { Activity, Package } from "lucide-react";
import { useAuth } from "../AuthContext";
import { useInstallState } from "../InstallContext";
import { useRuntime } from "../RuntimeContext";
import type { SkillSummary } from "../api/types";
import WaterOverlay from "./WaterOverlay";
import WaveInstallButton from "./WaveInstallButton";

function callsLabel(n: number): string {
  return n >= 10000 ? `${(n / 10000).toFixed(1)} 万次调用` : `${n} 次调用`;
}

function HighlightText({ text, query }: { text: string; query: string }) {
  if (!query) return <>{text}</>;
  const parts = text.split(new RegExp(`(${query.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")})`, "gi"));
  return (
    <>
      {parts.map((part, i) =>
        part.toLowerCase() === query.toLowerCase() ? (
          <mark key={i} className="bg-yellow-300/40 text-gray-50 font-semibold rounded px-0.5">
            {part}
          </mark>
        ) : (
          <span key={i}>{part}</span>
        )
      )}
    </>
  );
}

interface Props {
  skill: SkillSummary;
  query?: string;
  rank?: number;
  listView?: boolean;
}

export default function SkillCard({ skill, query = "", rank, listView }: Props) {
  const [org, name] = skill.id.split("/");
  const { user } = useAuth();
  const { isInstalled, install, uninstall } = useInstallState();
  const { isLocal } = useRuntime();
  const preinstalled = skill.preinstalled ?? false;
  const uninstallDisabled = skill.uninstall_disabled ?? false;
  // Locked skills always render as 已安装. Logged-in users follow per-user
  // state (bootstrap auto-installs preinstalled skills on first /me/skills
  // hit). Anonymous users have no per-user state, so preinstalled is the
  // only "installed" signal we can show them.
  const installed =
    uninstallDisabled || (user ? isInstalled(skill.id) : preinstalled);
  const [animating, setAnimating] = useState(false);
  const orgLabel = skill.org_display_name || org;
  const orgIsMine = Boolean(skill.org_is_mine);
  const sharedBy = skill.shared_by?.trim() || "";
  // 标题显示中文名（不露拼音 slug），副标题显示一句话简介（来自 repo.description
  // 次行）。后端已拆分：display_name=首行，description=简介。
  const displayName = skill.display_name?.trim() || skill.name;
  const subtitle = skill.description?.trim() || "";

  async function handleInstall() {
    if (animating) return;
    setAnimating(true);
    try {
      // Play the rising-water animation across the whole card, then commit the
      // install so the transition from water-full to installed-style is seamless.
      await new Promise<void>((res) => setTimeout(res, 900));
      await install(skill.id);
    } finally {
      setAnimating(false);
    }
  }

  if (listView) {
    return (
      <div
        className={`relative overflow-hidden flex items-center gap-4 px-4 py-3 hover:bg-gray-800/50 transition-[background-color] duration-150 group ${installed ? "bg-emerald-500/5 border-l-2 border-emerald-500/40 light:border-emerald-600" : ""}`}
      >
        <WaterOverlay active={animating} />
        <Link to={`/skills/${org}/${name}`} className="flex items-center gap-4 flex-1 min-w-0 relative z-10">
          {rank != null && (
            <span className="text-lg font-bold text-gray-600 w-8 text-right shrink-0">{rank}</span>
          )}
          <div className="flex-1 min-w-0">
            <div className="flex items-center gap-2 min-w-0">
              <span className="text-gray-50 font-medium truncate flex-1 min-w-0">
                <HighlightText text={displayName} query={query} />
              </span>
            </div>
            <p className="text-sm text-gray-400 truncate mt-0.5">
              <HighlightText text={subtitle} query={query} />
            </p>
          </div>
        </Link>
        {sharedBy && (
          <span
            title={`由 ${sharedBy} 分享给我`}
            className="text-xs font-medium px-2 py-0.5 rounded-full shrink-0 relative z-10 bg-amber-500/15 text-amber-200 border border-amber-400/30 light:bg-amber-100 light:text-amber-700 light:border-amber-200"
          >
            分享
          </span>
        )}
        {/* org pill hoisted out of the title row so it aligns with the install
            button on the outer flex's vertical center. */}
        <span className={`text-xs font-medium px-2 py-0.5 rounded-full shrink-0 relative z-10 ${
          orgIsMine
            ? "bg-emerald-500/15 text-emerald-200 border border-emerald-400/30 light:bg-emerald-100 light:text-emerald-700 light:border-emerald-200"
            : "bg-indigo-500/15 text-indigo-200 border border-indigo-400/30 light:bg-indigo-100 light:text-indigo-700 light:border-indigo-200"
        }`}>
          {orgLabel}
        </span>
        {user && !isLocal && (
          <div className="shrink-0 relative z-10">
            <WaveInstallButton
              variant="compact"
              installed={installed}
              busy={animating}
              uninstallDisabled={uninstallDisabled}
              stopPropagation={false}
              onInstall={handleInstall}
              onUninstall={() => uninstall(skill.id)}
            />
          </div>
        )}
      </div>
    );
  }

  const calls = skill.call_count ?? 0;
  return (
    <div
      className={`relative overflow-hidden flex flex-col gap-3 rounded-2xl border p-[18px] shadow-sm transition-shadow hover:shadow-md ${
        installed
          ? "border-emerald-500/40 bg-emerald-500/[0.04] light:border-emerald-200 light:bg-emerald-50/40"
          : "border-gray-800 bg-gray-900 light:border-gray-200 light:bg-white"
      }`}
    >
      <WaterOverlay active={animating} />
      <Link to={`/skills/${org}/${name}`} className="block relative z-10">
        <div className="flex items-center gap-2.5 min-w-0">
          <span className="flex h-[38px] w-[38px] shrink-0 items-center justify-center rounded-[10px] bg-blue-500/10 light:bg-blue-50 text-blue-400 light:text-blue-600">
            <Package className="h-5 w-5" />
          </span>
          <div className="flex min-w-0 flex-1 flex-col gap-0.5">
            <div className="flex items-center gap-2 min-w-0">
              <h3 className="truncate text-sm font-semibold text-gray-50 light:text-gray-900">
                <HighlightText text={displayName} query={query} />
              </h3>
              {sharedBy && (
                <span
                  title={`由 ${sharedBy} 分享给我`}
                  className="shrink-0 rounded-full px-1.5 py-0.5 text-[10px] font-medium bg-amber-500/15 text-amber-200 light:bg-amber-100 light:text-amber-700"
                >
                  分享
                </span>
              )}
            </div>
            <span
              className={`truncate text-[11px] ${
                orgIsMine
                  ? "text-emerald-500 light:text-emerald-600"
                  : "text-gray-500 light:text-gray-400"
              }`}
            >
              {orgLabel}
            </span>
          </div>
        </div>
        <p className="mt-3 line-clamp-2 text-xs leading-relaxed text-gray-400 light:text-gray-500">
          <HighlightText text={subtitle} query={query} />
        </p>
      </Link>
      <div className="h-px w-full bg-gray-800 light:bg-gray-100" />
      <div className="relative z-10 flex items-center justify-between">
        <span className="flex items-center gap-1.5 text-xs text-gray-500 light:text-gray-500">
          <Activity className="h-3.5 w-3.5" />
          {callsLabel(calls)}
        </span>
        {user && !isLocal ? (
          <WaveInstallButton
            variant="compact"
            installed={installed}
            busy={animating}
            uninstallDisabled={uninstallDisabled}
            stopPropagation={false}
            onInstall={handleInstall}
            onUninstall={() => uninstall(skill.id)}
          />
        ) : !isLocal ? (
          <span className="text-xs text-gray-500">{installed ? "已安装" : "未安装"}</span>
        ) : null}
      </div>
    </div>
  );
}
