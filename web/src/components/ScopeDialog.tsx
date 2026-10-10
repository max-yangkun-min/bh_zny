import { useEffect, useRef, useState } from "react";
import { Building2, Loader2, Users, X } from "lucide-react";
import {
  fetchShareTargets,
  fetchSkillScopes,
  grantSkillScope,
  revokeSkillScope,
  transferSkillOwner,
} from "../api/client";
import type { ShareTarget, SkillScope } from "../api/types";

interface Props {
  skillOrg: string;
  skillName: string;
  onClose: () => void;
  /** 转让成功后调：这个 skill 已经不归我管了，详情页要重取 */
  onTransferred?: () => void;
  /** 组织管理员代行：不是 owner，看不了、改不了分享范围，只有转让 */
  transferOnly?: boolean;
  /** 能不能转让（登记的 owner 或组织管理员）。没登记的老 skill 上只有 admin 位的人能分享但不能转让 */
  canTransfer?: boolean;
}

const keyOf = (t: ShareTarget) => `${t.scope_type}:${t.scope_id}`;

/**
 * 把公司名下的 skill 分享到 Team / 全公司。Team 与公司平级：只勾 Team A 就只有
 * Team A 看得到。能勾的是我的公司和我所在的 Team；以前分享过、现在我已不在的 Team
 * 也列出来（只能撤回）。仅 owner 能打开。
 */
export default function ScopeDialog({
  skillOrg, skillName, onClose, onTransferred, transferOnly = false, canTransfer = true,
}: Props) {
  const [targets, setTargets] = useState<ShareTarget[]>([]);
  const [scopes, setScopes] = useState<SkillScope[]>([]);
  const [loading, setLoading] = useState(true);
  // 「已分享到哪」有没有取到。没取到时不能画勾选框：全显示成未勾选是假的，点了是授权不是撤回
  const [scopesKnown, setScopesKnown] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const reqKey = useRef(0); // 防乱序：仅采纳最后一次请求的结果
  // 每次分享 / 撤回 / 转让 +1。加载出错时若期间有过操作，错误条归那次操作，加载的失败不去覆盖它
  const opSeq = useRef(0);
  const [newOwner, setNewOwner] = useState("");

  // keepError：操作失败后的重画不动错误条——刚才为什么失败比"列表刷新了"重要
  const load = async (keepError = false) => {
    const key = ++reqKey.current;
    const seq = opSeq.current;
    // 错误条在发请求前清，不在请求回来后清：弹窗刚打开列表还在加载时用户可能已经点了转让
    // 并失败，加载完成再清会把那条失败原因抹掉
    if (!keepError) setError(null);
    // 两个请求各算各的：能分享到哪取不到（比如暂时确认不了组织信息）时，
    // 已经分享出去的仍要列出来，owner 得能撤回
    const [t, s] = await Promise.allSettled([fetchShareTargets(), fetchSkillScopes(skillOrg, skillName)]);
    if (reqKey.current !== key) return;
    if (t.status === "fulfilled") setTargets(t.value);
    if (s.status === "fulfilled") setScopes(s.value);
    setScopesKnown(s.status === "fulfilled");
    const failed = [s, t].find((r) => r.status === "rejected") as PromiseRejectedResult | undefined;
    if (failed && !keepError && opSeq.current === seq) setError(failed.reason instanceof Error ? failed.reason.message : "加载失败");
    setLoading(false);
  };

  useEffect(() => {
    if (transferOnly) {
      setLoading(false);
      return;
    }
    void load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [skillOrg, skillName, transferOnly]);

  const shared = new Set(scopes.map(keyOf));
  const levelOf = new Map(scopes.map((s) => [keyOf(s), s.permission]));
  const offered = new Set(targets.map(keyOf));
  // 公司在前、Team 在后；分享过但我已不在的 Team 排最后
  const rows: (ShareTarget & { left: boolean })[] = [
    ...targets.map((t) => ({ ...t, left: false })),
    ...scopes.filter((s) => !offered.has(keyOf(s))).map((s) => ({ ...s, left: true })),
  ];

  // on：勾上 / 取消；permission：只改已分享范围的档位
  const toggle = async (row: ShareTarget, on: boolean, permission: "read" | "write" = "read") => {
    setBusy(keyOf(row));
    opSeq.current++;
    setError(null);
    let failed = false;
    try {
      if (on) await grantSkillScope(skillOrg, skillName, row, permission);
      else await revokeSkillScope(skillOrg, skillName, row);
    } catch (err) {
      failed = true;
      setError(err instanceof Error ? err.message : on ? "分享失败" : "撤回失败");
    }
    // 成败都以服务端为准重画。操作失败时保留它的原因；操作成功但刷新失败要报出来，
    // 否则列表停在旧状态而用户不知道
    await load(failed);
    setBusy(null);
  };

  const transfer = async () => {
    const to = newOwner.trim();
    const note = transferOnly ? "转让后由对方管理分享和删除。" : "转让后由对方管理分享和删除，你保留编辑权限。";
    if (!to || !window.confirm(`把这个 Skill 转让给「${to}」？${note}`)) return;
    setBusy("transfer");
    opSeq.current++;
    setError(null);
    try {
      await transferSkillOwner(skillOrg, skillName, to);
      onTransferred?.();
      onClose();
      return;
    } catch (err) {
      setError(err instanceof Error ? err.message : "转让失败");
    }
    setBusy(null);
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-4">
      <div
        role="dialog"
        aria-modal="true"
        aria-label="分享范围"
        className="bg-gray-900 border border-gray-700 rounded-xl w-full max-w-md max-h-[80vh] flex flex-col shadow-xl"
      >
        <div className="flex items-center justify-between px-5 py-4 border-b border-gray-800">
          <div className="min-w-0">
            <h2 className="text-lg font-semibold text-gray-50">{transferOnly ? "转让 owner" : "分享范围"}</h2>
            <p className="text-xs text-gray-500 truncate">
              {transferOnly ? "以组织管理员身份代行：把这个 Skill 交给公司里的另一个人" : "勾选的 Team 或公司里的人可以查看、安装；设为「可写」的还能修改、发新版本"}
            </p>
          </div>
          <button onClick={onClose} aria-label="关闭" className="p-1 text-gray-400 hover:text-gray-200 transition-colors">
            <X className="w-5 h-5" />
          </button>
        </div>

        {error && (
          <div role="alert" className="mx-5 mt-3 p-2 bg-red-500/10 border border-red-500/20 rounded-lg text-red-400 text-sm">
            {error}
          </div>
        )}

        {/* 第一次分享（还一个范围都没有）时醒目提示一次：分享出去就归公司了 */}
        {!transferOnly && scopesKnown && scopes.length === 0 && (
          <div className="mx-5 mt-3 p-2 bg-amber-500/10 border border-amber-500/20 rounded-lg text-amber-300 text-xs light:text-amber-700">
            分享后此 Skill 由公司管理，你离开公司后公司仍保留一份。
          </div>
        )}

        {!transferOnly && (
        <div className="flex-1 overflow-y-auto px-5 py-3">
          {loading ? (
            <div className="flex items-center gap-2 text-sm text-gray-400">
              <Loader2 className="w-4 h-4 animate-spin" /> 加载中...
            </div>
          ) : !scopesKnown ? (
            <button
              onClick={() => void load()}
              className="text-sm text-blue-400 hover:text-blue-300 underline underline-offset-2"
            >
              重新加载
            </button>
          ) : rows.length === 0 ? (
            !error && <p className="text-sm text-gray-500">暂时没有可以分享到的 Team 或公司。</p>
          ) : (
            <ul className="divide-y divide-gray-800">
              {rows.map((row) => {
                const k = keyOf(row);
                const on = shared.has(k);
                const Icon = row.scope_type === "org" ? Building2 : Users;
                return (
                  <li key={k}>
                    <label className="py-3 flex items-center gap-3 cursor-pointer">
                      <Icon className="w-4 h-4 shrink-0 text-gray-400" />
                      <span className="flex-1 min-w-0">
                        <span className="block text-sm text-gray-100 truncate">
                          {row.scope_type === "org" ? `全公司${row.name ? `（${row.name}）` : ""}` : (row.name ?? "我已不在的 Team")}
                        </span>
                        {row.left && <span className="block text-xs text-gray-500">你已不在这个 Team，只能撤回</span>}
                      </span>
                      {on && (
                        // 可写 = 对方能改、能发新版本；删除、改分享范围、转让仍只有 owner
                        <select
                          aria-label={`${row.scope_type === "org" ? "全公司" : (row.name ?? "Team")}的权限`}
                          value={levelOf.get(k) ?? "read"}
                          disabled={busy !== null || row.left}
                          title={row.left ? "你已不在这个 Team，只能撤回" : undefined}
                          onChange={(e) => void toggle(row, true, e.target.value as "read" | "write")}
                          className="bg-gray-800 border border-gray-700 rounded-md px-1.5 py-0.5 text-xs text-gray-200"
                        >
                          <option value="read">可读</option>
                          <option
                            value="write"
                            disabled={!row.writable && levelOf.get(k) !== "write"}
                            title={row.writable ? undefined : "统一登录服务还不支持可写分享，需升级后才能选"}
                          >
                            可写{!row.writable && levelOf.get(k) !== "write" ? "（暂不可用）" : ""}
                          </option>
                        </select>
                      )}
                      {/* 处理中也保留勾选框（禁用），转圈图标放旁边：换掉它会丢键盘焦点，
                          列表里勾选框的个数和顺序也跟着变 */}
                      {busy === k && <Loader2 className="w-4 h-4 animate-spin text-gray-400" aria-hidden />}
                      <input
                        type="checkbox"
                        checked={on}
                        disabled={busy !== null}
                        aria-busy={busy === k}
                        onChange={(e) => void toggle(row, e.target.checked)}
                        className="w-4 h-4 accent-blue-500"
                      />
                    </label>
                  </li>
                );
              })}
            </ul>
          )}
        </div>
        )}

        {!transferOnly && (
        <p className="px-5 py-3 border-t border-gray-800 text-xs text-gray-500">
          都不勾就不对 Team 和公司开放。Team 和全公司互不包含，可以同时勾（比如全公司可读、某个 Team 可写）。删除、改分享范围和转让只有 owner 能做。分享后此 Skill 由公司管理，你离开公司后公司仍保留一份。
        </p>
        )}

        {/* 转让：交给同公司的同事，分享范围不变 */}
        {canTransfer && (
        <form
          className="px-5 py-3 border-t border-gray-800 flex items-center gap-2"
          onSubmit={(e) => {
            e.preventDefault();
            void transfer();
          }}
        >
          <label htmlFor="scope-transfer-to" className="text-xs text-gray-400 shrink-0">
            转让给同事
          </label>
          <input
            id="scope-transfer-to"
            value={newOwner}
            onChange={(e) => setNewOwner(e.target.value)}
            placeholder="对方的用户名"
            disabled={busy !== null}
            className="flex-1 min-w-0 bg-gray-800 border border-gray-700 rounded-md px-2 py-1 text-sm text-gray-100 placeholder:text-gray-600"
          />
          <button
            type="submit"
            disabled={busy !== null || !newOwner.trim()}
            className="shrink-0 px-3 py-1 text-sm rounded-md bg-gray-800 hover:bg-gray-700 text-gray-200 border border-gray-700 disabled:opacity-50 disabled:cursor-not-allowed"
          >
            {busy === "transfer" ? <Loader2 className="w-4 h-4 animate-spin" aria-label="转让中" /> : "转让"}
          </button>
        </form>
        )}
      </div>
    </div>
  );
}
