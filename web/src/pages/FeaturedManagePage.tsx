import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { ArrowLeft, Loader2, Plus, RefreshCw, Trash2, Upload, X } from "lucide-react";
import PageHeader from "../components/PageHeader";
import { useRuntime } from "../RuntimeContext";
import SkillChooser from "../components/SkillChooser";
import { useConfirm } from "../components/useConfirm";
import { usePrompt } from "../components/usePrompt";
import {
  curateSkill,
  deleteSkill,
  fetchAllSkills,
  fetchFeaturedManage,
  fetchFeaturedPools,
  recurateSkill,
  setPreinstalled,
} from "../api/client";
import type { FeaturedItem, FeaturedPool, SkillSummary } from "../api/types";

function localTime(iso: string | null): string {
  if (!iso) return "";
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? iso : d.toLocaleString("zh-CN", { hour12: false });
}

const CANCELED = Symbol("canceled"); // 用户在改名框里取消了收录

const skillLink = (id: string) => {
  const [org, name] = id.split("/", 2);
  return `/skills/${encodeURIComponent(org)}/${encodeURIComponent(name)}`;
};

/** 渠道精选的管理页：收录、重新收录、开关渠道预装、删除。渠道管理员管自己渠道的；
 *  平台管理员多一个渠道下拉，可以切到任意渠道（选中的渠道记在 ?pool= 里，刷新不丢）。接口再判一次。 */
export default function FeaturedManagePage() {
  const { archiveDays } = useRuntime();
  const [searchParams, setSearchParams] = useSearchParams();
  const wanted = searchParams.get("pool") ?? ""; // 空 = 自己所在的渠道
  const currentSelection = useRef(wanted);
  useLayoutEffect(() => { currentSelection.current = wanted; }, [wanted]);
  const [pools, setPools] = useState<FeaturedPool[]>([]);
  const [canSwitch, setCanSwitch] = useState(false);
  const [poolOrg, setPoolOrg] = useState("");
  const [ready, setReady] = useState(false); // 精选库已由 bo 投影：没有时收录、新建都做不了
  const [items, setItems] = useState<FeaturedItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null); // 正在操作的那一项（id），防重复点
  const [picking, setPicking] = useState(false);
  const [candidates, setCandidates] = useState<SkillSummary[] | null>(null);
  const { confirm, dialog: confirmDialog } = useConfirm();
  const { prompt, dialog: promptDialog } = usePrompt();

  // 只认最后一次加载：连着切两次渠道时，先发的请求晚回来不能盖掉后选的那个渠道——
  // 删除、预装开关都按 poolOrg 走，盖掉了就会操作到错的渠道上
  const loadSeq = useRef(0);
  const load = useCallback(async () => {
    // 操作完成时 run 可能仍持有旧 load；浏览器历史已切到别的渠道时，不能让它作废新请求。
    if (currentSelection.current !== wanted) return;
    const seq = ++loadSeq.current;
    setLoading(true);
    setError(null);
    try {
      const res = await fetchFeaturedManage(wanted || undefined);
      if (seq !== loadSeq.current) return;
      setPoolOrg(res.pool_org);
      setReady(res.ready);
      setItems(res.items);
    } catch (err) {
      if (seq !== loadSeq.current) return;
      // 换渠道失败时别留着上一个渠道的内容：按钮还亮着就会操作到错的渠道上
      setPoolOrg("");
      setReady(false);
      setItems([]);
      setError(err instanceof Error ? err.message : "加载失败");
    }
    setLoading(false);
  }, [wanted]);

  useEffect(() => {
    // 换了渠道：先把上一个渠道的内容清掉，新的回来之前页面上没有可点的东西
    setPoolOrg("");
    setReady(false);
    setItems([]);
    void load();
    const seqRef = loadSeq;
    return () => {
      seqRef.current++; // 离开页面 / 再换渠道：作废还没回来的加载
    };
  }, [load]);

  useEffect(() => {
    // 渠道下拉只给平台管理员；取不到就当没有下拉，不挡本渠道的管理
    fetchFeaturedPools()
      .then((res) => {
        setPools(res.pools);
        setCanSwitch(res.can_switch);
      })
      .catch(() => {
        setPools([]);
        setCanSwitch(false);
      });
  }, []);

  const current = pools.find((p) => p.pool_org.toLowerCase() === (wanted || poolOrg).toLowerCase());
  const isOther = !!current && !current.own; // 正在管别的渠道
  const poolLabel = isOther ? `「${current.display_name}」渠道` : "本渠道";

  const switchPool = (next: string) => {
    setPicking(false);
    const own = pools.find((p) => p.own);
    // 自己的渠道不写进地址：和渠道管理员看到的地址一致
    setSearchParams(own && next === own.pool_org ? {} : { pool: next }, { replace: true });
  };

  const openPicker = async () => {
    setPicking(true);
    setCandidates(null);
    try {
      // 收录的来源：我看得到的、还不在精选里的。按页签分别取——不分页签时后端先列精选、
      // 截到 1000 条，精选多了别的就被截掉了
      // 往别的渠道收录时，自己渠道的精选也是来源（我读得到）；往自己渠道收录时它们已经在里面了
      const [mine, shared, featured] = await Promise.all([
        fetchAllSkills("mine"),
        fetchAllSkills("shared"),
        isOther ? fetchAllSkills("featured") : Promise.resolve({ skills: [] as SkillSummary[] }),
      ]);
      const seen = new Set<string>();
      const target = poolOrg.toLowerCase();
      setCandidates(
        [...mine.skills, ...shared.skills, ...featured.skills].filter((s) => {
          // admin_view = 组织管理员借提权才看得到的（没分享给他）：收录只认他自己读得到的，选了必定 404
          const inTarget = s.id.split("/", 1)[0].toLowerCase() === target;
          if ((s.is_preset && !isOther) || inTarget || s.admin_view || seen.has(s.id)) return false;
          seen.add(s.id);
          return true;
        }),
      );
    } catch (err) {
      setPicking(false);
      setError(err instanceof Error ? err.message : "加载可收录的 skill 失败");
    }
  };

  const run = async (key: string, fn: () => Promise<unknown>) => {
    setBusy(key);
    setError(null);
    try {
      await fn();
      await load();
      return true;
    } catch (err) {
      if (err !== CANCELED) setError(err instanceof Error ? err.message : "操作失败");
      return false;
    } finally {
      setBusy(null);
    }
  };

  const curate = async (s: SkillSummary) => {
    const ok = await run(s.id, async () => {
      try {
        await curateSkill(s.id, undefined, poolOrg);
      } catch (err) {
        const msg = err instanceof Error ? err.message : "";
        if (!msg.includes("同名")) throw err;
        const name = await prompt({
          title: "精选里已有同名 skill",
          hint: "换一个在精选里用的名字（字母、数字、- _ .）",
          placeholder: `${s.name}-2`,
          confirmText: "收录",
        });
        if (!name?.trim()) throw CANCELED; // 取消了：不算出错，也不关挑选器
        await curateSkill(s.id, name.trim(), poolOrg);
      }
    });
    if (ok) setPicking(false);
  };

  const recurate = async (it: FeaturedItem) => {
    const go = await confirm({
      title: "重新收录",
      message: `照来源 ${it.source_id} 的最新内容覆盖「${it.display_name}」。精选里对内容的改动会被覆盖，展示名、分类、预装不变。`,
      confirmText: "重新收录",
    });
    if (go) await run(it.id, () => recurateSkill(it.name, poolOrg));
  };

  const remove = async (it: FeaturedItem) => {
    const go = await confirm({
      title: "删除精选",
      message: `从${poolLabel}精选里删除「${it.display_name}」（${it.name}）？来源 skill 不受影响；已经装上的用户之后也看不到它了。${
        archiveDays > 0 ? `删除后进入「已归档」，${archiveDays} 天内可以恢复。` : ""
      }`,
      confirmText: "删除",
      danger: true,
    });
    if (go) await run(it.id, () => deleteSkill(poolOrg, it.name));
  };

  return (
    <div>
      {confirmDialog}
      {promptDialog}
      <PageHeader
        title="精选管理"
        subtitle={`${poolLabel}的精选：收录看得到的 skill（复制一份，原件不动、不自动同步），设渠道预装`}
        action={
          <div className="flex items-center gap-3">
            {canSwitch && pools.length > 0 && (
              <label className="inline-flex items-center gap-2 text-sm text-gray-400">
                渠道
                <select
                  value={current?.pool_org ?? ""}
                  onChange={(e) => switchPool(e.target.value)}
                  disabled={!!busy}
                  aria-label="切换渠道"
                  className="rounded-lg border border-gray-700 bg-gray-900 px-2 py-1.5 text-sm text-gray-200"
                >
                  {!current && <option value="">{wanted}</option>}
                  {pools.map((p) => (
                    <option key={p.pool_org} value={p.pool_org}>
                      {p.display_name}
                      {p.own ? "（我所在的）" : ""}
                      {p.ready ? "" : "（未建好）"}
                    </option>
                  ))}
                </select>
              </label>
            )}
            <Link to="/skills" className="inline-flex items-center gap-1.5 text-sm text-gray-400 hover:text-gray-200">
              <ArrowLeft className="w-4 h-4" /> 返回列表
            </Link>
            {ready && (
              <Link
                to={`/upload?org=${encodeURIComponent(poolOrg)}`}
                className="inline-flex items-center gap-1.5 px-3 py-1.5 text-sm rounded-lg bg-gray-800 hover:bg-gray-700 text-gray-200 border border-gray-700"
              >
                <Upload className="w-4 h-4" /> 在精选里新建
              </Link>
            )}
            {ready && (
              <button
                onClick={() => void openPicker()}
                className="inline-flex items-center gap-1.5 px-3 py-1.5 text-sm rounded-lg bg-blue-600 hover:bg-blue-500 text-white"
              >
                <Plus className="w-4 h-4" /> 收录
              </button>
            )}
          </div>
        }
      />

      {error && (
        <div role="alert" className="mb-4 p-3 bg-red-500/10 border border-red-500/20 rounded-lg text-red-400 text-sm">
          {error}
        </div>
      )}

      {picking && (
        <div className="mb-6 rounded-xl border border-gray-700 bg-gray-900 p-4">
          <div className="mb-3 flex items-center justify-between">
            <h2 className="text-sm font-medium text-gray-200">收录一个 skill 到{poolLabel}精选</h2>
            <button onClick={() => setPicking(false)} aria-label="关闭" className="text-gray-500 hover:text-gray-300">
              <X className="w-4 h-4" />
            </button>
          </div>
          <SkillChooser
            skills={candidates ?? []}
            loading={candidates === null}
            busyId={busy}
            actionText="收录"
            onPick={(s) => void curate(s)}
            empty="没有可收录的 skill（只能收录你自己看得到、还不在精选里的）"
          />
        </div>
      )}

      <div className="overflow-x-auto rounded-xl border border-gray-700">
        <table className="w-full text-sm">
          <thead className="bg-gray-800/60 text-left text-xs text-gray-400">
            <tr>
              <th className="px-4 py-2 font-medium">Skill</th>
              <th className="px-4 py-2 font-medium">来源</th>
              <th className="px-4 py-2 font-medium">收录人</th>
              <th className="px-4 py-2 font-medium">收录 / 更新时间</th>
              <th className="px-4 py-2 font-medium">渠道预装</th>
              <th className="px-4 py-2 font-medium text-right">操作</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-gray-800">
            {items.map((it) => (
              <tr key={it.id} className="text-gray-200">
                <td className="px-4 py-2">
                  <Link to={skillLink(it.id)} className="hover:text-blue-300">
                    {it.display_name}
                  </Link>
                  <div className="text-xs text-gray-500">{it.name}</div>
                </td>
                <td className="px-4 py-2 text-gray-400">
                  {it.source_id ? (
                    <Link to={skillLink(it.source_id)} className="hover:text-blue-300">
                      收录自 {it.source_id}
                    </Link>
                  ) : (
                    "直接新建"
                  )}
                </td>
                <td className="px-4 py-2 whitespace-nowrap">{it.curated_by ?? "—"}</td>
                <td className="px-4 py-2 whitespace-nowrap text-gray-400">
                  {localTime(it.curated_at)}
                  {it.recurated_at && <div className="text-xs">重新收录 {localTime(it.recurated_at)}</div>}
                </td>
                <td className="px-4 py-2">
                  <label className="inline-flex items-center gap-2 cursor-pointer">
                    <input
                      type="checkbox"
                      checked={it.preinstalled}
                      disabled={!!busy || it.locked}
                      title={it.locked ? "锁定（禁止卸载）的 skill 必须保持预装" : undefined}
                      onChange={(e) => void run(it.id, () => setPreinstalled(poolOrg, it.name, e.target.checked))}
                      aria-label={`${it.display_name} 渠道预装`}
                    />
                    <span className="text-xs text-gray-400">{it.preinstalled ? "预装" : "不预装"}</span>
                  </label>
                </td>
                <td className="px-4 py-2 text-right whitespace-nowrap">
                  {busy === it.id && <Loader2 className="inline w-4 h-4 animate-spin text-gray-400 mr-2" />}
                  {it.can_recurate && (
                    <button
                      onClick={() => void recurate(it)}
                      disabled={!!busy}
                      className="inline-flex items-center gap-1 px-2 py-1 text-xs rounded-lg text-gray-300 hover:bg-gray-800 disabled:opacity-50"
                    >
                      <RefreshCw className="w-3.5 h-3.5" /> 重新收录
                    </button>
                  )}
                  <button
                    onClick={() => void remove(it)}
                    disabled={!!busy}
                    className="inline-flex items-center gap-1 px-2 py-1 text-xs rounded-lg text-red-400 hover:bg-red-500/10 disabled:opacity-50"
                  >
                    <Trash2 className="w-3.5 h-3.5" /> 删除
                  </button>
                </td>
              </tr>
            ))}
            {!loading && !error && items.length === 0 && (
              <tr>
                <td colSpan={6} className="px-4 py-8 text-center text-gray-500">
                  {ready ? `${poolLabel}精选还是空的` : `${poolLabel}的精选库还没有建好（用户登录后由统一登录服务建出），请稍后再来`}
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>
      {loading && (
        <div className="mt-4 inline-flex items-center gap-2 text-sm text-gray-400">
          <Loader2 className="w-4 h-4 animate-spin" /> 加载中...
        </div>
      )}
    </div>
  );
}
