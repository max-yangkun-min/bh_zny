import { useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import {
  Anchor, ArrowLeft, Bell, CircleCheck, FileText, MessageCircle, OctagonX, Play, Plus,
  Sparkles, Square, Trash2, Wrench,
} from "lucide-react";
import { hooksApi } from "../api/registryClient";

// Hook builder(时间轴式,按 design/resource-builders.pen):生命周期六阶段固定
// 纵排——时间轴就是编辑器。有命令的阶段点亮(琥珀),空阶段一点即加;右侧配方库
// 一键起步。提交经 JSON 创建端点落个人 namespace。

const EVENTS: { value: string; label: string; icon: typeof Bell; matcher?: boolean; deny?: boolean }[] = [
  { value: "ChatStart", label: "对话开始", icon: MessageCircle },
  { value: "SkillStart", label: "技能开始", icon: Play },
  { value: "PreToolUse", label: "工具调用前", icon: Wrench, matcher: true, deny: true },
  { value: "PostToolUse", label: "工具调用后", icon: Wrench, matcher: true },
  { value: "SkillEnd", label: "技能结束", icon: Square },
  { value: "Stop", label: "回合结束", icon: Bell },
];

interface Rule {
  event: string;
  matcher: string;
  command: string;
  timeout: number;
}

const RECIPES: { label: string; desc: string; icon: typeof Bell; rules: Rule[] }[] = [
  {
    label: "回合结束提示音",
    desc: "每轮回答结束播系统音(macOS runtime;Linux 沙盒静默跳过)",
    icon: Bell,
    rules: [{ event: "Stop", matcher: "", command: "afplay /System/Library/Sounds/Glass.aiff || true", timeout: 10 }],
  },
  {
    label: "拦截危险命令",
    desc: "Bash 执行前检查 rm -rf,命中即拒绝(exit 2)",
    icon: OctagonX,
    rules: [{
      event: "PreToolUse", matcher: "Bash", timeout: 10,
      command: `python3 -c 'import json,sys\ntry:\n    e=json.load(sys.stdin)\nexcept Exception:\n    sys.exit(0)\nc=(e.get("tool_input") or {}).get("command","")\nif "rm -rf" in c or "rm -fr" in c:\n    sys.stderr.write("危险命令已被拦截:禁止 rm -rf")\n    sys.exit(2)\nsys.exit(0)'`,
    }],
  },
  {
    label: "写 JSON 后自动校验",
    desc: "Write/Edit 落盘 .json 文件后跑语法校验,坏 JSON 立即报",
    icon: CircleCheck,
    rules: [{
      event: "PostToolUse", matcher: "Write|Edit", timeout: 15,
      command: `python3 -c 'import json,sys\ntry:\n    e=json.load(sys.stdin)\nexcept Exception:\n    sys.exit(0)\np=(e.get("tool_input") or {}).get("file_path","")\nif not p.endswith(".json"):\n    sys.exit(0)\ntry:\n    json.load(open(p))\nexcept FileNotFoundError:\n    sys.exit(0)\nexcept Exception as ex:\n    sys.stderr.write("JSON 校验未通过: %s" % ex)\n    sys.exit(2)'`,
    }],
  },
  {
    label: "工具调用留痕",
    desc: "每次工具调用后往工作区日志追一行(轻量审计)",
    icon: FileText,
    rules: [{ event: "PostToolUse", matcher: "", command: 'echo "$(date +%T) tool used" >> .hook-audit.log', timeout: 5 }],
  },
];

const inputCls =
  "rounded-lg border border-gray-700 bg-gray-950 px-2.5 py-1.5 text-xs text-gray-100 placeholder-gray-600 focus:border-amber-500 focus:outline-none";

export default function HookBuilderPage() {
  const navigate = useNavigate();
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [rules, setRules] = useState<Rule[]>([]);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);

  function update(i: number, patch: Partial<Rule>) {
    setRules((rs) => rs.map((r, ri) => (ri === i ? { ...r, ...patch } : r)));
  }

  async function onSubmit() {
    if (!name.trim()) return setMsg("请填写名称(ASCII)");
    if (rules.length === 0) return setMsg("至少给一个阶段加一条命令");
    if (rules.some((r) => !r.command.trim())) return setMsg("有命令为空");
    const hooks: Record<string, { matcher: string; hooks: { type: string; command: string; timeout: number }[] }[]> = {};
    for (const r of rules) {
      (hooks[r.event] ??= []).push({
        matcher: EVENTS.find((e) => e.value === r.event)?.matcher ? r.matcher : "",
        hooks: [{ type: "command", command: r.command, timeout: r.timeout }],
      });
    }
    const manifest = { name: name.trim(), version: "0.1.0", description: description.trim(), hooks };
    setBusy(true);
    setMsg(null);
    try {
      await hooksApi.create(name.trim(), { "hook.json": JSON.stringify(manifest, null, 2) + "\n" });
      navigate(`/hooks/${name.trim()}`);
    } catch (err) {
      setMsg(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div>
      {/* 顶栏 */}
      <div className="mb-5 flex items-center gap-3 rounded-xl border border-gray-700 bg-gray-800 px-4 py-3">
        <Link to="/hooks" className="text-gray-500 hover:text-gray-200" title="返回Hook市场">
          <ArrowLeft className="h-4 w-4" />
        </Link>
        <div className="flex h-9 w-9 items-center justify-center rounded-lg bg-amber-500/10">
          <Anchor className="h-[18px] w-[18px] text-amber-400" />
        </div>
        <div className="min-w-0 flex-1">
          <input className="w-56 bg-transparent font-semibold text-gray-100 placeholder-gray-600 focus:outline-none"
            value={name} onChange={(e) => setName(e.target.value)} placeholder="名称(如 my-guard)" />
          <input className="block w-full bg-transparent text-xs text-gray-400 placeholder-gray-600 focus:outline-none"
            value={description} onChange={(e) => setDescription(e.target.value)} placeholder="一句话描述" />
        </div>
        {msg && <span className="max-w-xs truncate text-xs text-red-400" title={msg}>{msg}</span>}
        <button onClick={onSubmit} disabled={busy}
          className="rounded-lg bg-amber-500 px-4 py-1.5 text-sm font-semibold text-[#221a0c] hover:bg-amber-400 disabled:opacity-40">
          {busy ? "发布中…" : "发布"}
        </button>
      </div>

      <div className="grid max-w-6xl grid-cols-1 gap-6 lg:grid-cols-[minmax(0,1fr)_290px]">
        {/* 生命周期时间轴 */}
        <div className="relative pl-9">
          <div className="absolute bottom-4 left-[13px] top-3 w-0.5 rounded bg-gradient-to-b from-gray-600 to-gray-800" />
          <div className="space-y-2.5">
            {EVENTS.map((ev) => {
              const evRules = rules
                .map((r, i) => [r, i] as const)
                .filter(([r]) => r.event === ev.value);
              const active = evRules.length > 0;
              const EvIcon = ev.icon;
              return (
                <div key={ev.value} className="relative">
                  <div className={`absolute -left-9 top-2 z-10 flex h-[26px] w-[26px] items-center justify-center rounded-full border-[1.5px] ${
                    active ? "border-amber-500 bg-amber-500/10 text-amber-400" : "border-gray-600 bg-gray-800 text-gray-600"
                  }`}>
                    <EvIcon className="h-3 w-3" />
                  </div>

                  {active ? (
                    <div className="rounded-xl border border-gray-600 bg-gray-800 p-3.5">
                      <div className="flex items-center gap-2.5">
                        <span className="text-sm font-semibold text-gray-100">{ev.label}</span>
                        <span className="font-mono text-[10px] text-gray-600">{ev.value}</span>
                        {ev.deny && (
                          <span className="inline-flex items-center gap-1 rounded-full bg-red-500/10 px-2 py-px text-[10px] text-red-400">
                            <OctagonX className="h-2.5 w-2.5" />
                            可拦截 · exit 2 拒绝
                          </span>
                        )}
                        <button onClick={() => setRules((rs) => [...rs, { event: ev.value, matcher: "", command: "", timeout: 60 }])}
                          className="ml-auto inline-flex items-center gap-1 text-[11px] text-gray-500 hover:text-amber-400">
                          <Plus className="h-3 w-3" />
                          再加一条
                        </button>
                      </div>
                      <div className="mt-2.5 space-y-2.5">
                        {evRules.map(([r, i]) => (
                          <div key={i} className="flex items-start gap-2.5">
                            {ev.matcher && (
                              <input className={`${inputCls} w-32 shrink-0`} value={r.matcher}
                                onChange={(e) => update(i, { matcher: e.target.value })}
                                placeholder="匹配工具(空=全部)" title="如 Bash 或 Write|Edit" />
                            )}
                            <textarea value={r.command} onChange={(e) => update(i, { command: e.target.value })}
                              spellCheck={false} placeholder="shell 命令(事件 JSON 从 stdin 进)"
                              className="min-h-[64px] min-w-0 flex-1 resize-y rounded-lg border border-gray-700 bg-[#0d1017] p-2.5 font-mono text-xs leading-relaxed text-emerald-300 focus:border-amber-500 focus:outline-none" />
                            <div className="flex shrink-0 flex-col items-end gap-1.5">
                              <label className="flex items-center gap-1 text-[10px] text-gray-500">
                                超时
                                <input type="number" min={1} max={300} className={`${inputCls} w-16 !py-1`} value={r.timeout}
                                  onChange={(e) => update(i, { timeout: Math.min(300, Math.max(1, Number(e.target.value) || 60)) })} />
                                秒
                              </label>
                              <button onClick={() => setRules((rs) => rs.filter((_, ri) => ri !== i))}
                                className="text-gray-600 hover:text-red-400" title="删除这条">
                                <Trash2 className="h-3.5 w-3.5" />
                              </button>
                            </div>
                          </div>
                        ))}
                      </div>
                    </div>
                  ) : (
                    <button
                      onClick={() => setRules((rs) => [...rs, { event: ev.value, matcher: "", command: "", timeout: 60 }])}
                      className="flex w-full items-center gap-2.5 rounded-xl border border-dashed border-gray-700 px-3.5 py-3 text-left text-sm text-gray-600 transition-colors hover:border-amber-500/60 hover:text-gray-400">
                      {ev.label}
                      <span className="font-mono text-[10px]">{ev.value}</span>
                      <span className="ml-auto text-[11px]">＋ 添加命令</span>
                    </button>
                  )}
                </div>
              );
            })}
          </div>
        </div>

        {/* 配方库 */}
        <aside className="h-fit lg:sticky lg:top-4">
          <h2 className="mb-2.5 flex items-center gap-1.5 text-sm font-semibold text-gray-100">
            <Sparkles className="h-4 w-4 text-amber-400" />
            配方库 · 一键起步
          </h2>
          <div className="space-y-2">
            {RECIPES.map((rec) => (
              <button key={rec.label}
                onClick={() => {
                  setRules(rec.rules.map((r) => ({ ...r })));
                  if (!description) setDescription(rec.desc.split("(")[0]);
                }}
                className="block w-full rounded-xl border border-gray-700 bg-gray-800 p-3.5 text-left transition-colors hover:border-amber-500/60 hover:bg-gray-800">
                <div className="flex items-center gap-2 text-sm font-medium text-gray-100">
                  <rec.icon className="h-3.5 w-3.5 text-amber-400" />
                  {rec.label}
                </div>
                <div className="mt-0.5 text-xs text-gray-500">{rec.desc}</div>
              </button>
            ))}
          </div>
        </aside>
      </div>
    </div>
  );
}
