import { useState } from "react";
import { Link } from "react-router-dom";
import { Activity, Package, Zap } from "lucide-react";
import { useAuth } from "../AuthContext";
import { useInstallState } from "../InstallContext";
import { useRuntime } from "../RuntimeContext";
import type { SkillSummary } from "../api/types";
import WaterOverlay from "./WaterOverlay";
import WaveInstallButton from "./WaveInstallButton";
import SkillShareBadges from "./SkillShareBadges";

function callsLabel(n: number): string {
  return n >= 10000 ? `${(n / 10000).toFixed(1)} 万次调用` : `${n} 次调用`;
}

const UNINSTALLED_SKILL_HINT = "智能助手无法看到未安装的 Skill，请先手动安装。";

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
  showShareSources?: boolean;
}

/** ⚡ 固定流程 徽标的悬停说明——卡片与详情页共用同一句话 */
export const FLOW_HINT =
  "这个技能按固定流程执行：步骤事先编排好，运行中不会即兴发挥，也不会中途问你";

function AdminViewTag() {
  return (
    <span
      title="没有分享给你，你以组织管理员身份可以查看、转让或删除"
      className="shrink-0 relative z-10 text-xs text-gray-500"
    >
      管理员可见
    </span>
  );
}

export default function SkillCard({ skill, query = "", rank, listView, showShareSources = false }: Props) {
  const [org, ...nameParts] = skill.id.split("/");
  const name = nameParts.join("/");
  const skillPath = `/skills/${encodeURIComponent(org)}/${encodeURIComponent(name)}`;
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
  const hasFlow = Boolean(skill.has_flow);
  // 标题显示中文名（不露拼音 slug），副标题显示一句话简介（来自 repo.description
  // 次行）。后端已拆分：display_name=首行，description=简介。
  const displayName = skill.display_name?.trim() || skill.name;
  const subtitle = skill.description?.trim() || "";
  // 组织管理员靠 admin token 才看得到的（没分享给他）：装用他自己的 PAT 必失败，不亮安装
  const adminView = Boolean(skill.admin_view);
  const showAssistantInstallHint = !installed && !animating && !isLocal && !adminView;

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
        title={showAssistantInstallHint ? UNINSTALLED_SKILL_HINT : undefined}
      >
        <WaterOverlay active={animating} />
        <Link to={skillPath} className="flex items-center gap-4 flex-1 min-w-0 relative z-10">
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
        {showShareSources && <SkillShareBadges sources={skill.share_sources} />}
        {sharedBy && !showShareSources && (
          <span
            title={`由 ${sharedBy} 分享给我`}
            className="text-xs font-medium px-2 py-0.5 rounded-full shrink-0 relative z-10 bg-amber-500/15 text-amber-200 border border-amber-400/30 light:bg-amber-100 light:text-amber-700 light:border-amber-200"
          >
            分享
          </span>
        )}
        {hasFlow && (
          <span
            title={FLOW_HINT}
            className="flex items-center gap-1 text-xs font-medium px-2 py-0.5 rounded-full shrink-0 relative z-10 bg-violet-500/15 text-violet-200 border border-violet-400/30 light:bg-violet-100 light:text-violet-700 light:border-violet-200"
          >
            <Zap className="w-3 h-3" />
            固定流程
          </span>
        )}
        {/* org pill hoisted out of the title row so it aligns with the install
            button on the outer flex's vertical center. */}
        <span className={`text-xs font-medium px-2 py-0.5 rounded-full shrink-0 relative z-10 ${
          orgIsMine
            ? "bg-emerald-500/15 text-emerald-200 border border-emerald-400/30 light:bg-emerald-100 light:text-emerald-700 light:border-emerald-200"
            : "bg-blue-500/15 text-blue-200 border border-blue-400/30 light:bg-blue-100 light:text-blue-700 light:border-blue-200"
        }`}>
          {orgLabel}
        </span>
        {adminView && <AdminViewTag />}
        {user && !isLocal && !adminView && (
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
      className={`group relative overflow-hidden flex flex-col gap-3 rounded-2xl border p-[18px] shadow-sm transition-shadow hover:shadow-md ${
        installed
          ? "border-emerald-500/40 bg-emerald-500/[0.04] light:border-emerald-200 light:bg-emerald-50/40"
          : "border-gray-800 bg-gray-900 light:bg-white"
      }`}
      title={showAssistantInstallHint ? UNINSTALLED_SKILL_HINT : undefined}
    >
      <WaterOverlay active={animating} />
      <Link to={skillPath} className="block relative z-10">
        <div className="flex items-center gap-2.5 min-w-0">
          <span className="flex h-[38px] w-[38px] shrink-0 items-center justify-center rounded-[10px] bg-blue-500/10 light:bg-blue-50 text-blue-400 light:text-blue-600">
            <Package className="h-5 w-5" />
          </span>
          <div className="flex min-w-0 flex-1 flex-col gap-0.5">
            <div className="flex items-center gap-2 min-w-0">
              <h3 className="truncate text-sm font-semibold text-gray-50">
                <HighlightText text={displayName} query={query} />
              </h3>
              {sharedBy && !showShareSources && (
                <span
                  title={`由 ${sharedBy} 分享给我`}
                  className="shrink-0 rounded-full px-1.5 py-0.5 text-[10px] font-medium bg-amber-500/15 text-amber-200 light:bg-amber-100 light:text-amber-700"
                >
                  分享
                </span>
              )}
              {hasFlow && (
                <span
                  title={FLOW_HINT}
                  className="shrink-0 inline-flex items-center gap-0.5 rounded-full px-1.5 py-0.5 text-[10px] font-medium bg-violet-500/15 text-violet-200 light:bg-violet-100 light:text-violet-700"
                >
                  <Zap className="w-2.5 h-2.5" />
                  固定流程
                </span>
              )}
            </div>
            <span
              className={`truncate text-[11px] ${
                orgIsMine
                  ? "text-emerald-500 light:text-emerald-600"
                  : "text-gray-500"
              }`}
            >
              {orgLabel}
            </span>
          </div>
        </div>
        <p className="mt-3 line-clamp-2 text-xs leading-relaxed text-gray-400">
          <HighlightText text={subtitle} query={query} />
        </p>
      </Link>
      <div className="h-px w-full bg-gray-800" />
      <div className="relative z-10 flex items-center justify-between">
        <span className="flex items-center gap-1.5 text-xs text-gray-500">
          <Activity className="h-3.5 w-3.5" />
          {callsLabel(calls)}
        </span>
        {adminView ? (
          <AdminViewTag />
        ) : user && !isLocal ? (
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
      {showShareSources && !!skill.share_sources?.length && (
        <div className="relative z-10 -ml-[18px] -mb-[18px] pt-1">
          <SkillShareBadges sources={skill.share_sources} ribbon />
        </div>
      )}
    </div>
  );
}
