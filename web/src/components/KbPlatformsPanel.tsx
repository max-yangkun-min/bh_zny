import { useEffect, useState } from "react";
import { CheckCircle2, CirclePlus, Loader2, Pencil, RefreshCw, Trash2, XCircle } from "lucide-react";
import {
  adminCreateKbPlatform,
  adminDeleteKbPlatform,
  adminListKbEngines,
  adminListKbPlatforms,
  adminProbeKbPlatform,
  adminUpdateKbPlatform,
  type KbEngine,
  type KbPlatform,
} from "../api/kbClient";
import { useConfirm } from "./useConfirm";

const field = "w-full rounded-lg border border-gray-700 bg-gray-800 px-3 py-2 text-sm text-gray-200 focus:outline-none focus:ring-2 focus:ring-blue-500";

/** 各引擎的配置项（key 类字段落库加密、回显成 ***）。加引擎时在这里补一行。 */
const ENGINE_FIELDS: Record<string, { key: string; label: string; hint?: string; secret?: boolean; required?: boolean }[]> = {
  weknora: [
    { key: "base_url", label: "地址", hint: "例如 http://weknora.internal:8080，Blade 自己拼 /api/v1", required: true },
    { key: "api_key", label: "API Key", hint: "WeKnora 里生成：full_access，或 manage_kbs + ingest + retrieve 且知识库白名单留空", secret: true, required: true },
    { key: "embedding_model_id", label: "Embedding 模型 ID", hint: "建库必填；留空时探测会用 key 去 /models 取第一个 Embedding 模型（受限 key 拿不到就要在这里填）" },
    { key: "summary_model_id", label: "对话模型 ID", hint: "建库时带上的 LLM；留空取平台默认的对话模型。不带的话 WeKnora 界面会把库当「尚未初始化」，点进去只弹设置" },
  ],
};
const GENERIC_FIELDS = [
  { key: "base_url", label: "地址", required: true },
  { key: "api_key", label: "API Key", secret: true, required: true },
];

interface FormState {
  id?: number;
  engine: string;
  name: string;
  config: Record<string, string>;
}

/** 管理员：外部知识库平台的登记 / 探测 / 编辑 / 删除。用户建库时只能从探测通过的平台里选。 */
export default function KbPlatformsPanel() {
  const [rows, setRows] = useState<KbPlatform[]>([]);
  const [engines, setEngines] = useState<KbEngine[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [form, setForm] = useState<FormState | null>(null);
  const [saving, setSaving] = useState(false);
  const [probing, setProbing] = useState<number | null>(null);
  const { confirm, dialog: confirmDialog } = useConfirm();

  const load = async () => {
    setLoading(true);
    setError(null);
    try {
      const [p, e] = await Promise.all([adminListKbPlatforms(), adminListKbEngines()]);
      setRows(p);
      setEngines(e);
    } catch (err) {
      setError(err instanceof Error ? err.message : "加载平台失败");
    } finally {
      setLoading(false);
    }
  };
  useEffect(() => {
    void load();
  }, []);

  const fieldsFor = (engine: string) => ENGINE_FIELDS[engine] ?? GENERIC_FIELDS;

  const openCreate = () => {
    const engine = engines[0]?.name ?? "";
    setForm({ engine, name: "", config: {} });
  };
  const openEdit = (p: KbPlatform) => {
    const config: Record<string, string> = {};
    for (const f of fieldsFor(p.engine)) config[f.key] = String(p.config[f.key] ?? "");
    setForm({ id: p.id, engine: p.engine, name: p.name, config });
  };

  const save = async () => {
    if (!form || saving) return;
    setSaving(true);
    setError(null);
    try {
      // 只传改过的字段：另一个管理员刚改过的值不会被这个表单里的缓存盖回去。
      // 密钥回显是 ***，没动就不传（后端 *** 也是保留）；非密钥字段清空要传空串，PATCH 才能把旧值抹掉
      const before = form.id ? rows.find((r) => r.id === form.id) : undefined;
      const config: Record<string, string> = {};
      for (const f of fieldsFor(form.engine)) {
        const v = (form.config[f.key] ?? "").trim();
        const prev = before ? String(before.config[f.key] ?? "") : undefined;
        if (before && prev === v) continue;
        if (v || !f.secret) config[f.key] = v;
      }
      if (form.id) {
        const name = before && before.name === form.name.trim() ? undefined : form.name.trim();
        await adminUpdateKbPlatform(form.id, { name, ...(Object.keys(config).length ? { config } : {}) });
      }
      else await adminCreateKbPlatform({ engine: form.engine, name: form.name.trim(), config });
      setForm(null);
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "保存失败");
    } finally {
      setSaving(false);
    }
  };

  const probe = async (id: number) => {
    setProbing(id);
    setError(null);
    try {
      const p = await adminProbeKbPlatform(id);
      setRows((rs) => rs.map((r) => (r.id === id ? p : r)));
    } catch (err) {
      setError(err instanceof Error ? err.message : "探测失败");
    } finally {
      setProbing(null);
    }
  };

  const remove = async (p: KbPlatform) => {
    if (!(await confirm({ title: `删除平台「${p.name}」`, message: "只删 Blade 里的登记，不动平台上的数据。有知识库引用时不能删。", confirmText: "删除", danger: true }))) return;
    setError(null);
    try {
      await adminDeleteKbPlatform(p.id);
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "删除失败");
    }
  };

  const canSave = !!form && form.name.trim().length > 0 && fieldsFor(form.engine).every((f) => !f.required || (form.config[f.key] ?? "").trim().length > 0);

  return (
    <div className="space-y-4">
      {confirmDialog}
      <div className="flex items-center justify-between">
        <p className="text-sm text-gray-500">登记外部知识库平台并探测通过后，用户新建知识库时可以选择把文档放到该平台。密钥只存在 Blade Hub，智能助手不直接访问平台。</p>
        <button type="button" onClick={openCreate} disabled={engines.length === 0} className="flex shrink-0 items-center gap-1.5 rounded-lg bg-sky-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-sky-500 disabled:opacity-50">
          <CirclePlus className="h-4 w-4" /> 登记平台
        </button>
      </div>

      {error && <div className="rounded-lg border border-red-500/20 bg-red-500/10 p-2 text-sm text-red-400">{error}</div>}

      {form && (
        <div className="space-y-3 rounded-2xl border border-gray-700 bg-gray-900 p-4">
          <h3 className="text-sm font-semibold text-gray-100">{form.id ? "编辑平台" : "登记平台"}</h3>
          <div className="grid gap-3 md:grid-cols-2">
            <div>
              <label className="mb-1 block text-xs text-gray-400">引擎</label>
              <select value={form.engine} disabled={!!form.id} onChange={(e) => setForm({ ...form, engine: e.target.value, config: {} })} className={field}>
                {engines.map((e) => (
                  <option key={e.name} value={e.name}>{e.name}{e.min_version ? `（≥ ${e.min_version}）` : ""}</option>
                ))}
              </select>
            </div>
            <div>
              <label className="mb-1 block text-xs text-gray-400">名称</label>
              <input type="text" value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} placeholder="例如：公司 WeKnora" maxLength={100} className={field} />
            </div>
            {fieldsFor(form.engine).map((f) => (
              <div key={f.key} className={f.key === "base_url" ? "md:col-span-2" : ""}>
                <label className="mb-1 block text-xs text-gray-400">{f.label}{f.required ? "" : "（可选）"}</label>
                <input
                  type={f.secret ? "password" : "text"}
                  value={form.config[f.key] ?? ""}
                  onChange={(e) => setForm({ ...form, config: { ...form.config, [f.key]: e.target.value } })}
                  placeholder={f.secret && form.id ? "不改就留着 ***" : ""}
                  autoComplete="off"
                  className={field}
                />
                {f.hint && <p className="mt-1 text-xs text-gray-500">{f.hint}</p>}
              </div>
            ))}
          </div>
          {form.id && rows.find((r) => r.id === form.id)?.kb_count ? (
            <p className="text-xs text-amber-300">已有知识库建在这个平台上：地址和密钥不能再改（改了远端库就找不回来了），只能改名称等。</p>
          ) : null}
          <div className="flex justify-end gap-2">
            <button type="button" onClick={() => setForm(null)} disabled={saving} className="rounded-lg bg-gray-800 px-3 py-1.5 text-xs text-gray-300 hover:bg-gray-700 disabled:opacity-50">取消</button>
            <button type="button" onClick={() => void save()} disabled={saving || !canSave} className="flex items-center gap-1.5 rounded-lg bg-blue-600 px-3 py-1.5 text-xs text-white hover:bg-blue-500 disabled:opacity-50">
              {saving && <Loader2 className="h-3.5 w-3.5 animate-spin" />} 保存
            </button>
          </div>
        </div>
      )}

      {loading && <div className="h-24 animate-pulse rounded-2xl border border-gray-800 bg-gray-900" />}
      {!loading && rows.length === 0 && !form && (
        <div className="rounded-3xl border border-dashed border-gray-800 bg-gray-900/70 px-6 py-12 text-center text-sm text-gray-500">
          {engines.length === 0 ? "当前版本没有可用的外部引擎" : "还没有登记任何外部平台"}
        </div>
      )}
      {rows.length > 0 && (
        <div className="overflow-x-auto rounded-2xl border border-gray-800">
          <table className="w-full text-left text-sm">
            <thead className="bg-gray-900 text-xs uppercase tracking-wide text-gray-500">
              <tr>
                <th className="px-4 py-2">名称</th>
                <th className="px-4 py-2">引擎</th>
                <th className="px-4 py-2">地址</th>
                <th className="px-4 py-2">探测</th>
                <th className="px-4 py-2">库数</th>
                <th className="px-4 py-2" />
              </tr>
            </thead>
            <tbody className="divide-y divide-gray-800">
              {rows.map((p) => (
                <tr key={p.id} className="bg-gray-950/40">
                  <td className="px-4 py-2 font-medium text-gray-100">{p.name}</td>
                  <td className="px-4 py-2 text-gray-400">{p.engine}{p.probe_version ? ` ${p.probe_version}` : ""}</td>
                  <td className="max-w-xs truncate px-4 py-2 text-gray-400" title={String(p.config.base_url ?? "")}>{String(p.config.base_url ?? "")}</td>
                  <td className="px-4 py-2">
                    {p.probe_ok ? (
                      <span className="inline-flex items-center gap-1 text-xs text-emerald-300" title={p.probed_at ?? undefined}><CheckCircle2 className="h-3.5 w-3.5" /> 通过</span>
                    ) : p.probe_error ? (
                      <span className="inline-flex items-center gap-1 text-xs text-red-300" title={p.probe_error}><XCircle className="h-3.5 w-3.5" /> {p.probe_error.length > 40 ? `${p.probe_error.slice(0, 40)}…` : p.probe_error}</span>
                    ) : (
                      <span className="text-xs text-gray-500">未探测</span>
                    )}
                  </td>
                  <td className="px-4 py-2 text-gray-400">{p.kb_count}</td>
                  <td className="px-4 py-2">
                    <div className="flex justify-end gap-1">
                      <button type="button" title="探测：建临时库、传一段文本、检索、删库，全链路跑一遍" disabled={probing !== null} onClick={() => void probe(p.id)} className="rounded p-1 text-gray-400 hover:bg-gray-800 hover:text-sky-300 disabled:opacity-50">
                        {probing === p.id ? <Loader2 className="h-4 w-4 animate-spin" /> : <RefreshCw className="h-4 w-4" />}
                      </button>
                      <button type="button" title="编辑" onClick={() => openEdit(p)} className="rounded p-1 text-gray-400 hover:bg-gray-800 hover:text-gray-100"><Pencil className="h-4 w-4" /></button>
                      <button type="button" title={p.kb_count ? "有知识库引用，不能删" : "删除"} disabled={p.kb_count > 0} onClick={() => void remove(p)} className="rounded p-1 text-gray-400 hover:bg-gray-800 hover:text-red-400 disabled:opacity-40"><Trash2 className="h-4 w-4" /></button>
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
