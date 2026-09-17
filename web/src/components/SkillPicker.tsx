import { useEffect, useRef, useState } from "react";
import { ChevronDown, Puzzle, Search, Sparkles } from "lucide-react";
import { fetchSkills } from "../api/client";
import { installedPluginSkills } from "../api/registryClient";
import { useScopedQuery } from "../hooks/useScopedQuery";

// 工作流步骤的「绑定技能」选择器:已装插件里的技能(值 plugin/skill)+ 技能商店里
// 已安装的技能(值 = 技能 id,即 org/slug)。可搜索;允许自由文本(按名引用是用户的事)。
// 商店技能必须存 org/slug:blade-agent 安装后按 <org>/<slug> 建目录并只认这个 id
// (或 SKILL.md 里的 name),裸 slug 运行时会报 "skill is not available"(#273)。

interface SkillOption {
  value: string;
  label: string;
  sub: string;
  plugin: boolean;
}

async function loadOptions(): Promise<SkillOption[]> {
  const [plugins, skills] = await Promise.allSettled([installedPluginSkills(), fetchSkills()]);
  const out: SkillOption[] = [];
  if (plugins.status === "fulfilled") {
    for (const s of plugins.value.skills) {
      out.push({ value: `${s.plugin}/${s.name}`, label: `${s.plugin} / ${s.name}`, sub: "插件", plugin: true });
    }
  }
  if (skills.status === "fulfilled") {
    for (const s of skills.value.skills) {
      if (!(s.is_installed || s.preinstalled)) continue;
      out.push({ value: s.id, label: s.display_name || s.name, sub: s.id.split("/")[0], plugin: false });
    }
  }
  if (plugins.status === "rejected" && skills.status === "rejected") throw new Error("技能列表加载失败");
  return out;
}

export default function SkillPicker({ value, onChange }: { value: string; onChange: (next: string) => void }) {
  const { data: options } = useScopedQuery("skill-picker", loadOptions);
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const rootRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return;
    const onDoc = (e: MouseEvent) => {
      if (!rootRef.current?.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener("mousedown", onDoc);
    return () => document.removeEventListener("mousedown", onDoc);
  }, [open]);

  const q = query.trim().toLowerCase();
  const filtered = (options ?? []).filter((o) => !q || o.value.toLowerCase().includes(q) || o.label.toLowerCase().includes(q));
  const current = options?.find((o) => o.value === value);

  function pick(v: string) {
    onChange(v);
    setOpen(false);
    setQuery("");
  }

  const itemCls = "flex w-full items-center gap-2 rounded-md px-2 py-1.5 text-left text-xs text-gray-200 hover:bg-gray-700";
  const group = (title: string, items: SkillOption[]) =>
    items.length > 0 && (
      <>
        <p className="px-2 py-1 text-[10px] tracking-wide text-gray-500">{title}</p>
        {items.map((o) => (
          <button key={o.value} type="button" onClick={() => pick(o.value)} className={itemCls} title={o.value}>
            {o.plugin ? <Puzzle className="h-3 w-3 shrink-0 text-teal-400" /> : <Sparkles className="h-3 w-3 shrink-0 text-gray-400" />}
            <span className="min-w-0 flex-1 truncate">{o.label}</span>
            {!o.plugin && <span className="max-w-[40%] shrink-0 truncate text-[10px] text-gray-500">{o.sub}</span>}
          </button>
        ))}
      </>
    );

  return (
    <div ref={rootRef} className="relative">
      <button type="button" onClick={() => setOpen((v) => !v)}
        className="flex w-full items-center gap-2 rounded-lg border border-gray-700 bg-gray-950 px-2.5 py-1.5 text-left text-xs hover:border-teal-500/60">
        {value ? (
          <span className="inline-flex items-center gap-1 rounded-full bg-teal-500/10 px-2 py-px text-[11px] text-teal-400">✦ {current?.label ?? value}</span>
        ) : (
          <span className="text-gray-500">绑定技能(可选)…</span>
        )}
        <ChevronDown className="ml-auto h-3.5 w-3.5 shrink-0 text-gray-500" />
      </button>
      {open && (
        <div className="absolute left-0 right-0 top-full z-20 mt-1 max-h-72 overflow-y-auto rounded-lg border border-gray-600 bg-gray-800 p-1.5 shadow-xl shadow-black/50">
          <div className="relative mb-1">
            <Search className="absolute left-2 top-1/2 h-3 w-3 -translate-y-1/2 text-gray-500" />
            <input autoFocus value={query} onChange={(e) => setQuery(e.target.value)} placeholder="搜索技能…"
              className="w-full rounded-md border border-gray-700 bg-gray-950 py-1 pl-6 pr-2 text-xs text-gray-100 placeholder-gray-600 focus:border-teal-500 focus:outline-none" />
          </div>
          {options === null && <p className="px-2 py-1 text-xs text-gray-500">加载中…</p>}
          {group("插件技能", filtered.filter((o) => o.plugin))}
          {group("我的技能", filtered.filter((o) => !o.plugin))}
          {q && !filtered.some((o) => o.value === query.trim()) && (
            <button type="button" onClick={() => pick(query.trim())} className={itemCls}>直接使用「{query.trim()}」</button>
          )}
          {value && <button type="button" onClick={() => pick("")} className={`${itemCls} text-gray-400`}>不绑定</button>}
        </div>
      )}
    </div>
  );
}
