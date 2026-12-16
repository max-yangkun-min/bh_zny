import { useState } from "react";
import { Link } from "react-router-dom";
import { Plus, Search, Upload } from "lucide-react";
import PageHeader, { headerActionClass } from "../components/PageHeader";
import ZipUploadPanel from "../components/ZipUploadPanel";
import { useScopedQuery } from "../hooks/useScopedQuery";
import type { RegistryItem } from "../api/registryClient";
import type { RegistryKindUI } from "../registryKinds";

// 插件管理范围由当前用户的注册表响应决定，Hook 不显示内置管理操作。
export default function RegistryMarketListPage({ kind }: { kind: RegistryKindUI }) {
  const { data, loading, error, reload } = useScopedQuery(`registry:${kind.api.slug}`, kind.api.list);
  const canPromote = kind.api.slug === "plugins" && data?.can_manage_builtin === true;
  const [query, setQuery] = useState("");
  const [showUpload, setShowUpload] = useState(false);
  const [toggling, setToggling] = useState<string | null>(null);

  const q = query.trim().toLowerCase();
  const match = (p: RegistryItem) =>
    !q || [p.name, p.display_name, p.description, ...p.keywords].some((s) => s.toLowerCase().includes(q));

  async function toggle(item: RegistryItem) {
    if (!item.installed) {
      const text = kind.installConfirm({ ...item, editable: !item.builtin });
      if (text && !window.confirm(text)) return;
    }
    setToggling(item.name);
    try {
      await kind.api.setInstalled(item.name, !item.installed);
      reload();
    } finally {
      setToggling(null);
    }
  }

  async function promote(item: RegistryItem) {
    if (!window.confirm(`将 ${item.name} 设为内置？设为内置后已知用户默认已安装，对话里仍需手动开启。`)) return;
    setToggling(item.name);
    try {
      await kind.api.makeBuiltin(item.name);
      reload();
    } catch (err) {
      window.alert(err instanceof Error ? err.message : String(err));
    } finally {
      setToggling(null);
    }
  }

  async function demote(item: RegistryItem) {
    if (!window.confirm(`取消内置 ${item.name}？取消后不再作为内置插件，并去掉这份插件的默认安装记录。`)) return;
    setToggling(item.name);
    try {
      await kind.api.clearBuiltin(item.name);
      reload();
    } catch (err) {
      window.alert(err instanceof Error ? err.message : String(err));
    } finally {
      setToggling(null);
    }
  }

  const Icon = kind.icon;
  const Card = ({ p }: { p: RegistryItem }) => (
    <div className={`group relative flex flex-col overflow-hidden rounded-xl border border-gray-700 bg-gray-800 p-5 transition-all hover:-translate-y-0.5 hover:shadow-lg hover:shadow-black/30 ${kind.accent.hover}`}>
      <span className={`absolute inset-y-0 left-0 w-[3px] opacity-70 ${kind.accent.bar}`} />
      <Link to={`/${kind.api.slug}/${encodeURIComponent(p.name)}`} className="mb-3 flex items-center gap-3">
        <div className={`flex h-10 w-10 items-center justify-center rounded-lg ${kind.accent.tile}`}><Icon className="h-5 w-5" /></div>
        <div className="min-w-0">
          <h3 className="truncate font-semibold text-gray-50">{p.display_name || p.name}</h3>
          <p className="flex items-center gap-1.5 truncate text-xs text-gray-500">
            {p.builtin && <span className="shrink-0 rounded-full bg-emerald-500/10 px-1.5 py-px text-[10px] text-emerald-400">内置</span>}
            {!p.builtin && p.owner_name && <span className="shrink-0 text-[10px] text-amber-300">{p.owner_name}</span>}
            {p.name}{p.version ? ` · v${p.version}` : ""}
          </p>
        </div>
      </Link>
      <p className="line-clamp-3 flex-1 text-sm text-gray-400">{p.description || "(无描述)"}</p>
      <div className="mt-3 flex items-center gap-1.5">
        {p.keywords.slice(0, 3).map((k) => <span key={k} className="rounded-full bg-gray-700 px-2 py-0.5 text-xs text-gray-300">{k}</span>)}
        {canPromote && !p.builtin && (
          <button type="button" onClick={() => promote(p)} disabled={toggling === p.name}
            className="ml-auto rounded-lg border border-emerald-700 px-2 py-1 text-xs text-emerald-300 hover:border-emerald-400 disabled:opacity-50">
            {toggling === p.name ? "…" : "设为内置"}
          </button>
        )}
        {canPromote && p.builtin && (
          <button type="button" onClick={() => demote(p)} disabled={toggling === p.name}
            className="ml-auto rounded-lg border border-amber-700 px-2 py-1 text-xs text-amber-300 hover:border-amber-400 disabled:opacity-50">
            {toggling === p.name ? "…" : "取消内置"}
          </button>
        )}
        <button onClick={() => toggle(p)} disabled={toggling === p.name}
          className={`ml-auto rounded-lg px-3 py-1 text-xs font-medium transition-colors disabled:opacity-50 ${
            p.installed ? "border border-gray-600 text-gray-300 hover:border-red-500 hover:text-red-400" : `text-white ${kind.accent.button}`}`}>
          {toggling === p.name ? "…" : p.installed ? "已安装 · 卸载" : "安装"}
        </button>
      </div>
    </div>
  );

  const Group = ({ title, items }: { title: string; items: RegistryItem[] }) =>
    items.length === 0 ? null : (
      <section className="mb-8">
        <h2 className={`mb-3 text-sm font-semibold ${kind.accent.text}`}>{title} <span className="text-gray-600">{items.length}</span></h2>
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3">{items.map((p) => <Card key={`${p.owner_name || ""}-${p.builtin}-${p.name}`} p={p} />)}</div>
      </section>
    );

  return (
    <div>
      <PageHeader
        title={`${kind.label}`}
        subtitle={kind.subtitle}
        action={
          <div className="flex items-center gap-2">
            {kind.builderPath && (
              <Link to={kind.builderPath} className={`${headerActionClass} !text-white ${kind.accent.button}`}>
                <Plus className="h-4 w-4" />创建
              </Link>
            )}
            <button className={headerActionClass} onClick={() => setShowUpload((v) => !v)}><Upload className="h-4 w-4" />上传</button>
          </div>
        }
      />
      {showUpload && (
        <ZipUploadPanel label={kind.label} hint={kind.uploadHint}
          onUpload={async (name, file, overwrite) => {
            const item = await kind.api.upload(name, file, overwrite);
            return { id: item.name, message: `已发布 ${item.name}` };
          }}
          onDone={reload} />
      )}
      <div className="relative mb-6 max-w-md">
        <Search className="absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-gray-500" />
        <input value={query} onChange={(e) => setQuery(e.target.value)} placeholder={`搜索${kind.label}…`}
          className="w-full rounded-lg border border-gray-700 bg-gray-800 py-2 pl-10 pr-3 text-sm text-gray-100 placeholder-gray-500 focus:border-blue-500 focus:outline-none" />
      </div>
      {canPromote && (
        <p className="mb-4 text-sm text-gray-400">设为内置后，插件会为所有用户默认安装。使用时仍需在对话中开启。</p>
      )}
      {loading && !data && <p className="text-gray-400">加载中…</p>}
      {error && <p className="text-red-400">加载失败:{error}</p>}
      {data && (
        <>
          <Group title="我的" items={data.mine.filter(match)} />
          {canPromote && <Group title="其他" items={(data.others ?? []).filter(match)} />}
          <Group title="内置" items={data.builtin.filter(match)} />
          {data.mine.length === 0 && (
            <p className="text-sm text-gray-500">
              还没有自己的{kind.label}。{kind.builderPath ? "点右上角「创建」可视化搭一个,或" : "点右上角"}「上传」zip 发布。
            </p>
          )}
        </>
      )}
    </div>
  );
}
