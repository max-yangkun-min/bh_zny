import { useEffect, useRef, useState } from "react";
import { Loader2, Trash2, UserPlus, X } from "lucide-react";
import { listSkillShares, shareSkill, revokeSkillShare } from "../api/client";
import type { SkillShare } from "../api/types";

interface Props {
  skillOrg: string;
  skillName: string;
  /** false = 只能撤回存量分享（公司名下的 skill 不再新增点对点分享） */
  canAdd?: boolean;
  onClose: () => void;
}

/**
 * 点对点分享 skill 给指定用户。被分享方获 read 权，可在自己的列表里看到并安装、
 * 使用该 skill。按对方的用户名指定（须已登录过本系统）。仅对该 skill 有管理权
 * （owner）的用户能打开此弹窗——分享 = 加 Gitea 协作者，需 repo admin。
 */
export default function ShareDialog({ skillOrg, skillName, canAdd = true, onClose }: Props) {
  const [shares, setShares] = useState<SkillShare[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [username, setUsername] = useState("");
  const [busy, setBusy] = useState(false);
  const [revoking, setRevoking] = useState<string | null>(null);
  // 输入法组合中（拼音/中文候选未上屏）时不要把 Enter 当提交
  const composingRef = useRef(false);

  // 防乱序：仅采纳最后一次请求的结果
  const reqKey = useRef(0);

  const load = async () => {
    const key = ++reqKey.current;
    setLoading(true);
    try {
      const res = await listSkillShares(skillOrg, skillName);
      if (reqKey.current !== key) return;
      setShares(res.shares);
      setError(null);
    } catch (err) {
      if (reqKey.current !== key) return;
      setError(err instanceof Error ? err.message : "加载分享列表失败");
    } finally {
      if (reqKey.current === key) setLoading(false);
    }
  };

  useEffect(() => {
    void load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [skillOrg, skillName]);

  const handleShare = async () => {
    const name = username.trim();
    if (!name || busy) return;
    setBusy(true);
    setError(null);
    try {
      await shareSkill(skillOrg, skillName, name);
      setUsername("");
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "分享失败");
    } finally {
      setBusy(false);
    }
  };

  const handleRevoke = async (target: string) => {
    if (!window.confirm(`撤销对 ${target} 的分享？`)) return;
    setRevoking(target);
    setError(null);
    try {
      await revokeSkillShare(skillOrg, skillName, target);
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "撤销分享失败");
    } finally {
      setRevoking(null);
    }
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-4">
      <div className="bg-gray-900 border border-gray-700 rounded-xl w-full max-w-md max-h-[80vh] flex flex-col shadow-xl">
        {/* 顶部 */}
        <div className="flex items-center justify-between px-5 py-4 border-b border-gray-800">
          <div className="min-w-0">
            <h2 className="text-lg font-semibold text-gray-50">分享 Skill</h2>
            <p className="text-xs text-gray-500 font-mono truncate">
              {skillOrg}/{skillName}
            </p>
          </div>
          <button
            onClick={onClose}
            className="p-1 text-gray-400 hover:text-gray-200 transition-colors"
          >
            <X className="w-5 h-5" />
          </button>
        </div>

        {/* 分享输入 */}
        {canAdd ? (
        <div className="px-5 py-3 border-b border-gray-800 space-y-2">
          <div className="flex items-center gap-2">
            <input
              type="text"
              value={username}
              onChange={(e) => setUsername(e.target.value)}
              onCompositionStart={() => {
                composingRef.current = true;
              }}
              onCompositionEnd={() => {
                composingRef.current = false;
              }}
              onKeyDown={(e) => {
                if (e.key === "Enter" && !composingRef.current && !e.nativeEvent.isComposing) {
                  void handleShare();
                }
              }}
              placeholder="对方的用户名（须已登录过本系统）"
              className="flex-1 min-w-0 px-3 py-2 bg-gray-800 border border-gray-700 text-gray-100 text-sm rounded-lg focus:outline-none focus:ring-2 focus:ring-blue-500"
            />
            <button
              onClick={handleShare}
              disabled={busy || !username.trim()}
              className="flex items-center gap-1.5 px-3 py-2 text-sm text-white bg-blue-600 hover:bg-blue-500 rounded-lg transition-colors disabled:opacity-50 whitespace-nowrap"
            >
              {busy ? <Loader2 className="w-4 h-4 animate-spin" /> : <UserPlus className="w-4 h-4" />}
              分享
            </button>
          </div>
          <p className="text-xs text-gray-500">
            被分享的用户可在自己的列表里看到、安装并使用该 skill；可随时撤销。
          </p>
        </div>
        ) : (
          <p className="px-5 py-3 border-b border-gray-800 text-xs text-gray-500">
            公司的 Skill 不再按人分享。下面是以前按人分享过的，可以撤销。
          </p>
        )}

        {error && (
          <div className="mx-5 mt-3 p-2 bg-red-500/10 border border-red-500/20 rounded-lg text-red-400 text-sm">
            {error}
          </div>
        )}

        {/* 已分享列表 */}
        <div className="flex-1 overflow-y-auto px-5 py-3">
          {loading ? (
            <div className="flex items-center gap-2 text-sm text-gray-400">
              <Loader2 className="w-4 h-4 animate-spin" /> 加载中...
            </div>
          ) : shares.length === 0 ? (
            <p className="text-sm text-gray-500">还没有分享给任何人。</p>
          ) : (
            <ul className="divide-y divide-gray-800">
              {shares.map((s) => (
                <li key={s.username} className="py-3 flex items-center gap-3">
                  <div className="flex-1 min-w-0">
                    <span className="text-sm text-gray-100 truncate">{s.username}</span>
                  </div>
                  <button
                    onClick={() => handleRevoke(s.username)}
                    disabled={revoking === s.username}
                    title={`撤销对 ${s.username} 的分享`}
                    className="p-1.5 text-gray-400 hover:text-red-400 transition-colors disabled:opacity-50"
                  >
                    {revoking === s.username ? (
                      <Loader2 className="w-4 h-4 animate-spin" />
                    ) : (
                      <Trash2 className="w-4 h-4" />
                    )}
                  </button>
                </li>
              ))}
            </ul>
          )}
        </div>
      </div>
    </div>
  );
}
