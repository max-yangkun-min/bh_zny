import { useEffect, useMemo, useRef, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { ArrowDown, ArrowLeft, Bot, GitFork, GripVertical, Play, Split, Square, Terminal, Trash2, Workflow } from "lucide-react";
import type { FlowInput, FlowStep } from "../components/FlowChartView";
import { stepLabels, tokenPreview } from "../components/flowPreview";
import RefEditor from "../components/RefEditor";
import CommandEditor, { type CommandExample } from "../components/CommandEditor";
import SkillPicker from "../components/SkillPicker";
import { workflowsApi } from "../api/registryClient";
import { allRefs, refsBefore } from "../flowRefs";
import { useAuth } from "../AuthContext";
import { endPlacementError, findById, insertAt, mapById, moveTo, newStep, nextId, walk, type BranchKey } from "../flowDraft";

// 工作流可视化 builder(画布中心式,design/resource-builders.pen):
// 左=节点库(拖入画布或分支列) 中=流程画布(节点即卡片,拖拽排序,点选) 右=属性检查器。
// 提示词/命令/最终输出全部用引用胶囊,用户不见 {{}};绑定技能走 SkillPicker。
// 产出 flow.json;后端分发时编译 main.py。

const PALETTE: { type: FlowStep["type"]; label: string; icon: typeof Bot; hint: string }[] = [
  { type: "agent", label: "子智能体", icon: Bot, hint: "AI 执行一步" },
  { type: "command", label: "命令", icon: Terminal, hint: "确定性 shell,不耗 AI" },
  { type: "parallel", label: "并行组", icon: GitFork, hint: "分支同时跑" },
  { type: "choice", label: "条件", icon: Split, hint: "是/否走不同分支" },
  { type: "end", label: "结束", icon: Square, hint: "流程到此结束(可放条件分支里)" },
];

const CMD_EXAMPLES: CommandExample[] = [
  { label: "取当前时间", build: () => "date '+%Y-%m-%d %H:%M'" },
  { label: "请求接口", build: () => "curl -s 'https://wttr.in/beijing?format=3'" },
  { label: "统计上一步字数", needsRef: true, build: (r) => `printf '%s' "{{${r}}}" | wc -c` },
  { label: "把上一步写进文件", needsRef: true, build: (r) => `printf '%s' "{{${r}}}" > 结果.md && echo saved` },
];

const COND_EXAMPLES: CommandExample[] = [
  { label: "文件已生成", build: () => "test -f 结果.md" },
  { label: "上一步包含关键词", needsRef: true, build: (r) => `printf '%s' "{{${r}}}" | grep -q 关键词` },
  { label: "上一步长度>20", needsRef: true, build: (r) => `test $(printf '%s' "{{${r}}}" | wc -c) -gt 20` },
  { label: "服务健康", build: () => "curl -sf http://localhost:8010/api/health" },
  { label: "今天是工作日", build: () => "test $(date +%u) -le 5" },
];

const inputCls =
  "rounded-lg border border-gray-700 bg-gray-950 px-3 py-2 text-sm text-gray-100 placeholder-gray-500 focus:border-violet-500 focus:outline-none";

/** 拖拽载荷:节点库拖出 newtype,画布节点拖出 move:<id>。 */
type DropTarget = { parentId: string | null; key: BranchKey; index: number };

export default function WorkflowBuilderPage() {
  const { name: routeName } = useParams();
  const editing = !!routeName;
  const navigate = useNavigate();
  const { user } = useAuth();
  const userScope = user?.id ?? "anonymous";

  const [name, setName] = useState(routeName ?? "");
  const [description, setDescription] = useState("");
  const [steps, setSteps] = useState<FlowStep[]>([]);
  const [inputs, setInputs] = useState<FlowInput[]>([]);
  const [result, setResult] = useState("");
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);
  // loaded 记「账号:路由」复合键:账号切换的第一帧 effect 还没跑,单记路由名
  // 会让 ready 维持 true,把上一个账号的私有 flow 连同可用的保存按钮一起画出去
  const scopeKey = `${userScope}:${routeName ?? "__new__"}`;
  const [loaded, setLoaded] = useState<string | null>(editing ? null : scopeKey);
  const [dragging, setDragging] = useState(false);
  const gen = useRef(0);

  // 载入(编辑态):路由或账号切换时作废上一次并清空草稿,晚到的响应不落地。
  // 账号必须进依赖:静默刷新换了人,继续展示上一个账号的私有 flow,保存还会
  // 用旧内容覆盖新账号的同名工作流。
  useEffect(() => {
    const myGen = ++gen.current;
    setName(routeName ?? "");
    setDescription("");
    setSteps([]);
    setInputs([]);
    setResult("");
    setSelectedId(null);
    setMsg(null);
    setLoaded(routeName ? null : scopeKey);
    if (!routeName) return;
    Promise.all([workflowsApi.readFile(routeName, "flow.json"), workflowsApi.detail(routeName)])
      .then(([flow, detail]) => {
        if (myGen !== gen.current) return;
        const f = JSON.parse(flow.content);
        setSteps(Array.isArray(f?.steps) ? f.steps : []);
        setInputs(Array.isArray(f?.inputs) ? f.inputs : []);
        setResult(typeof f?.result === "string" ? f.result : "");
        setDescription(detail.description);
        setLoaded(scopeKey);
      })
      .catch((err) => myGen === gen.current && setMsg(err instanceof Error ? err.message : String(err)));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [routeName, userScope]);

  const labels = useMemo(() => stepLabels(steps), [steps]);
  const selected = findById(steps, selectedId);
  const ready = loaded === scopeKey;

  function updateSel(patch: Partial<FlowStep>) {
    if (!selectedId) return;
    setSteps((ss) => mapById(ss, selectedId, (s) => ({ ...s, ...patch })));
  }
  function addNew(type: FlowStep["type"], target: DropTarget) {
    if (target.parentId !== null && (type === "parallel" || type === "choice")) {
      setMsg("并行组/条件只能放在顶层");
      return;
    }
    // 数字 key 只有配上非 null parent 才是并行分支:顶层 DropGap 也传 key=0
    if (type === "end" && target.parentId !== null && typeof target.key === "number") {
      setMsg("结束节点不能放进并行分支");
      return;
    }
    {
      const parent = findById(steps, target.parentId);
      const list = target.parentId === null
        ? steps
        : (target.key === "then" ? parent?.then : target.key === "else" ? parent?.else : parent?.branches?.[target.key as number]) ?? [];
      const err = endPlacementError(list, target.index, type);
      if (err) {
        setMsg(err);
        return;
      }
    }
    const step = newStep(type, nextId(steps, inputs.map((p) => p.name.trim()).filter(Boolean)));
    setSteps((ss) => insertAt(ss, target.parentId, target.key, target.index, step));
    setSelectedId(step.id);
  }
  function onDrop(e: React.DragEvent, target: DropTarget) {
    e.preventDefault();
    e.stopPropagation();
    setDragging(false);
    const newType = e.dataTransfer.getData("newtype") as FlowStep["type"] | "";
    const moveId = e.dataTransfer.getData("move");
    if (newType) addNew(newType, target);
    else if (moveId) setSteps((ss) => moveTo(ss, moveId, target.parentId, target.key, target.index));
  }
  // 参数名与步骤 id 共享命名空间:重复名在检查器里标红,分配新步骤 id 时也要避开
  const stepIds = useMemo(() => {
    const ids = new Set<string>();
    walk(steps, (s) => ids.add(s.id));
    return ids;
  }, [steps]);
  /** 输入过程中只更新名字本身。 */
  function renameInput(index: number, next: string) {
    setInputs((cur) => cur.map((it, i) => (i === index ? { ...it, name: next } : it)));
  }
  /** 失焦时才把 {{old}}→{{new}} 重写引用:逐键重写会在「清空再输入」的中间
   * 非法态丢掉旧名,新名落定后引用还挂在 {{old}} 上变孤儿。 */
  function commitRename(oldName: string, next: string) {
    const from = oldName.trim();
    const newName = next.trim();
    const legal = /^[a-z][a-z0-9_]{0,31}$/;
    if (!from || from === newName || !legal.test(from) || !legal.test(newName)) return;
    const rewrite = (s: string | undefined) => s?.split(`{{${from}}}`).join(`{{${newName}}}`);
    const mapStep = (s: FlowStep): FlowStep => ({
      ...s,
      prompt: rewrite(s.prompt),
      command: rewrite(s.command),
      output: rewrite(s.output),
      else_output: rewrite(s.else_output),
      branches: s.branches?.map((b) => b.map(mapStep)),
      then: s.then?.map(mapStep),
      else: s.else?.map(mapStep),
    });
    setSteps((ss) => ss.map(mapStep));
    setResult((r) => r.split(`{{${oldName}}}`).join(`{{${newName}}}`));
  }
  function deleteStep(id: string) {
    setSteps((ss) => mapById(ss, id, (s) => s).filter((s) => s.id !== id).map((s) => {
      const next = { ...s };
      if (s.branches) next.branches = s.branches.map((b) => b.filter((x) => x.id !== id));
      if (s.then) next.then = s.then.filter((x) => x.id !== id);
      if (s.else) next.else = s.else.filter((x) => x.id !== id);
      return next;
    }));
    if (selectedId === id) setSelectedId(null);
  }

  async function onSave() {
    if (!editing && !name.trim()) return setMsg("请填写名称(小写字母/数字/-/_)");
    if (steps.length === 0) return setMsg("至少要有一个步骤");
    const cleanInputs = inputs.map((p) => ({ ...p, name: p.name.trim() })).filter((p) => p.name);
    const flowJson = JSON.stringify(
      { version: 1, ...(cleanInputs.length ? { inputs: cleanInputs } : {}), steps, ...(result.trim() ? { result } : {}) },
      null,
      2,
    ) + "\n";
    setBusy(true);
    setMsg(null);
    try {
      if (editing) {
        await workflowsApi.writeFile(routeName!, "flow.json", flowJson);
        navigate(`/workflows/${routeName}`);
      } else {
        const manifest = { name: name.trim(), version: "0.1.0", description: description.trim(), kind: "dsl" };
        await workflowsApi.create(name.trim(), {
          "workflow.json": JSON.stringify(manifest, null, 2) + "\n",
          "flow.json": flowJson,
        });
        navigate(`/workflows/${name.trim()}`);
      }
    } catch (err) {
      setMsg(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  }

  if (!ready) return <p className={msg ? "text-red-400" : "text-gray-400"}>{msg ? `加载失败:${msg}` : "加载中…"}</p>;

  const dnd = { dragging, onDrop, onDragState: setDragging };

  return (
    <div>
      <div className="mb-4 flex items-center gap-3 rounded-xl border border-gray-700 bg-gray-800 px-4 py-3">
        <Link to={editing ? `/workflows/${routeName}` : "/workflows"} className="text-gray-500 hover:text-gray-200" title="返回">
          <ArrowLeft className="h-4 w-4" />
        </Link>
        <div className="flex h-9 w-9 items-center justify-center rounded-lg bg-violet-500/10">
          <Workflow className="h-[18px] w-[18px] text-violet-400" />
        </div>
        <div className="min-w-0 flex-1">
          {editing ? (
            <p className="truncate font-semibold text-gray-100">{routeName}</p>
          ) : (
            <input className="w-56 bg-transparent font-semibold text-gray-100 placeholder-gray-600 focus:outline-none"
              value={name} onChange={(e) => setName(e.target.value)} placeholder="名称(如 my-flow)" />
          )}
          <input className="block w-full bg-transparent text-xs text-gray-400 placeholder-gray-600 focus:outline-none"
            value={description} onChange={(e) => setDescription(e.target.value)} placeholder="一句话描述" disabled={editing} />
        </div>
        <span className="rounded-full bg-violet-500/10 px-2.5 py-0.5 text-[11px] text-violet-400">结构化工作流</span>
        {msg && <span className="max-w-xs truncate text-xs text-red-400" title={msg}>{msg}</span>}
        <button onClick={onSave} disabled={busy}
          className="rounded-lg bg-violet-600 px-4 py-1.5 text-sm font-medium text-white hover:bg-violet-500 disabled:opacity-40">
          {busy ? "保存中…" : editing ? "保存" : "发布"}
        </button>
      </div>

      <div className="grid grid-cols-1 gap-4 lg:grid-cols-[190px_minmax(0,1fr)_300px]">
        <aside className="h-fit rounded-xl border border-gray-700 bg-gray-800 p-3.5 lg:sticky lg:top-4">
          <p className="mb-2.5 text-[10px] tracking-[0.12em] text-gray-500">节点库 · 拖入画布</p>
          <div className="space-y-2">
            {PALETTE.map(({ type, label, icon: Icon }) => (
              <div key={type} draggable
                onDragStart={(e) => { e.dataTransfer.setData("newtype", type); e.dataTransfer.effectAllowed = "copy"; setDragging(true); }}
                onDragEnd={() => setDragging(false)}
                onClick={() => addNew(type, { parentId: null, key: 0, index: steps.length })}
                className="flex cursor-grab items-center gap-2 rounded-lg border border-dashed border-gray-600 px-2.5 py-2 text-sm text-gray-300 transition-colors hover:border-violet-500 hover:bg-violet-500/5"
                title="拖到画布或分支里,或点击追加到末尾">
                <Icon className="h-4 w-4 text-gray-400" />
                {label}
              </div>
            ))}
          </div>
          <p className="mt-2.5 whitespace-pre-line text-[11px] leading-relaxed text-gray-600">
            {PALETTE.map((p) => `${p.label}:${p.hint}`).join("\n")}
          </p>
        </aside>

        <div>
          <div
            className={`builder-canvas rounded-xl border p-5 transition-colors ${dragging ? "border-violet-500/60" : "border-gray-700"}`}
            onDragOver={(e) => e.preventDefault()}
            onDrop={(e) => onDrop(e, { parentId: null, key: 0, index: steps.length })}>
            {steps.length === 0 && <p className="py-10 text-center text-sm text-gray-600">从左侧拖一个节点进来(或点一下),开始编排</p>}
            <div className="mx-auto flex max-w-xl flex-col">
              <div
                onClick={(e) => { e.stopPropagation(); setSelectedId("__start__"); }}
                className={`flex cursor-pointer items-center gap-2 rounded-xl border bg-gray-800 px-4 py-2.5 transition-colors ${
                  selectedId === "__start__" ? "border-emerald-500 shadow-[0_0_0_3px_rgba(16,185,129,0.15)]" : "border-gray-700 hover:border-gray-600"}`}>
                <Play className="h-4 w-4 shrink-0 text-emerald-400" />
                <span className="text-sm font-semibold text-gray-100">开始</span>
                <span className="min-w-0 flex-1 truncate text-xs text-gray-500">
                  {inputs.length ? inputs.map((p) => p.name + (p.required ? "*" : "")).join(" · ") : "点击声明输入参数(可选)"}
                </span>
                <span className="shrink-0 rounded-full bg-emerald-500/10 px-2 py-px text-[10px] text-emerald-400">入口</span>
              </div>
              {steps.length > 0 && <ArrowDown className="mx-auto my-0.5 h-4 w-4 text-gray-600" />}
              <DropGap target={{ parentId: null, key: 0, index: 0 }} {...dnd} />
              {steps.map((step, i) => (
                <div key={step.id} className="flex flex-col">
                  {i > 0 && <ArrowDown className="mx-auto my-0.5 h-4 w-4 text-gray-600" />}
                  <NodeCard step={step} labels={labels} selectedId={selectedId} onSelect={setSelectedId}
                    onDelete={deleteStep} {...dnd} />
                  <DropGap target={{ parentId: null, key: 0, index: i + 1 }} {...dnd} />
                </div>
              ))}
            </div>
          </div>

          <section className="mt-4 rounded-xl border border-gray-700 bg-gray-800 p-4">
            <p className="mb-1.5 text-xs text-gray-400">最终输出(可选,留空 = 最后一步的输出)</p>
            <RefEditor value={result} onChange={setResult} refs={allRefs(steps, inputs)}
              placeholder="拼最终结果,插入各步骤的输出引用…" minHeightCls="min-h-[56px]" />
          </section>
        </div>

        <aside className="h-fit rounded-xl border border-gray-700 bg-gray-800 p-4 lg:sticky lg:top-4">
          {selectedId === "__start__" ? (
            <StartInspector inputs={inputs} onChange={setInputs} onRename={renameInput} onCommitRename={commitRename} stepIds={stepIds} />
          ) : !selected ? (
            <p className="py-8 text-center text-xs leading-relaxed text-gray-600">点选画布中的节点,在这里编辑<br />提示词 · 绑定技能 · 条件</p>
          ) : (
            <Inspector step={selected} steps={steps} flowInputs={inputs} onPatch={updateSel} onDelete={() => deleteStep(selected.id)}
              onBranches={(n) => {
                const bs = selected.branches ?? [];
                updateSel({ branches: n > bs.length ? [...bs, []] : bs.slice(0, Math.max(2, n)) });
              }} />
          )}
        </aside>
      </div>
    </div>
  );
}

interface Dnd {
  dragging: boolean;
  onDrop: (e: React.DragEvent, target: DropTarget) => void;
  onDragState: (on: boolean) => void;
}

function DropGap({ target, dragging, onDrop, compact = false }: Dnd & { target: DropTarget; compact?: boolean }) {
  const [hot, setHot] = useState(false);
  return (
    <div
      onDragOver={(e) => { e.preventDefault(); e.stopPropagation(); setHot(true); }}
      onDragLeave={() => setHot(false)}
      onDrop={(e) => { setHot(false); onDrop(e, target); }}
      className={`rounded transition-all ${compact ? "mx-2" : "mx-8"} ${
        hot ? "my-1 h-7 border border-dashed border-violet-500 bg-violet-500/10"
          : dragging ? "my-1 h-5 border border-dashed border-violet-500/40 bg-violet-500/5" : "h-1.5"
      }`}
    />
  );
}

const TYPE_META = {
  agent: { icon: Bot, cls: "text-violet-400", tag: "子智能体", tagCls: "bg-violet-500/10 text-violet-400" },
  command: { icon: Terminal, cls: "text-amber-400", tag: "命令", tagCls: "bg-amber-500/10 text-amber-400" },
  parallel: { icon: GitFork, cls: "text-violet-400", tag: "并行", tagCls: "bg-violet-500/10 text-violet-400" },
  choice: { icon: Split, cls: "text-emerald-400", tag: "条件", tagCls: "bg-emerald-500/10 text-emerald-400" },
  end: { icon: Square, cls: "text-red-400", tag: "结束", tagCls: "bg-red-500/10 text-red-400" },
} as const;

function dragHandlers(id: string, onDragState: (on: boolean) => void) {
  return {
    draggable: true,
    onDragStart: (e: React.DragEvent) => {
      e.stopPropagation();
      e.dataTransfer.setData("move", id);
      e.dataTransfer.effectAllowed = "move";
      onDragState(true);
    },
    onDragEnd: () => onDragState(false),
  };
}

function NodeCard({
  step, labels, selectedId, onSelect, onDelete, dragging, onDrop, onDragState,
}: Dnd & {
  step: FlowStep;
  labels: Record<string, string>;
  selectedId: string | null;
  onSelect: (id: string) => void;
  onDelete: (id: string) => void;
}) {
  const meta = TYPE_META[step.type];
  const Icon = meta.icon;
  const sel = selectedId === step.id;
  const preview = step.type === "command" ? step.command : step.type === "agent" ? step.prompt : null;
  const col = (label: string, key: BranchKey, list: FlowStep[]) => (
    <BranchCol key={String(key)} label={label} parentId={step.id} branchKey={key} steps={list}
      selectedId={selectedId} onSelect={onSelect} onDelete={onDelete}
      dragging={dragging} onDrop={onDrop} onDragState={onDragState} />
  );
  return (
    <div {...dragHandlers(step.id, onDragState)}
      onClick={(e) => { e.stopPropagation(); onSelect(step.id); }}
      className={`group flex cursor-pointer rounded-xl border bg-gray-800 transition-colors ${
        sel ? "border-violet-500 shadow-[0_0_0_3px_rgba(139,124,246,0.15)]" : "border-gray-700 hover:border-gray-600"}`}>
      <div className="flex w-6 cursor-grab items-center justify-center rounded-l-xl border-r border-gray-700 text-gray-600" title="拖动排序">
        <GripVertical className="h-3.5 w-3.5" />
      </div>
      <div className="min-w-0 flex-1 p-3">
        <div className="flex items-center gap-2">
          <Icon className={`h-4 w-4 shrink-0 ${meta.cls}`} />
          <span className="truncate text-sm font-semibold text-gray-100">{step.description || step.id}</span>
          <span className={`shrink-0 rounded-full px-2 py-px text-[10px] ${meta.tagCls}`}>{meta.tag}</span>
          {step.type === "agent" && step.skill && (
            <span className="shrink-0 truncate rounded-full bg-teal-500/10 px-2 py-px text-[10px] text-teal-400">✦ {step.skill}</span>
          )}
          <button onClick={(e) => { e.stopPropagation(); onDelete(step.id); }} title="删除此步骤"
            className={`ml-auto shrink-0 text-gray-600 transition-opacity hover:text-red-400 ${sel ? "" : "opacity-0 group-hover:opacity-100"}`}>
            <Trash2 className="h-3.5 w-3.5" />
          </button>
        </div>
        {preview && (
          <p className={`mt-1 line-clamp-2 text-xs ${step.type === "command" ? "font-mono text-emerald-400/80" : "text-gray-400"}`}>
            {tokenPreview(preview, labels)}
          </p>
        )}
        {step.type === "parallel" && (
          <div className="mt-2 rounded-lg border border-dashed border-violet-500/40 bg-violet-500/[0.04] p-2.5">
            <div className="flex gap-2.5">{(step.branches ?? []).map((b, bi) => col(`分支 ${bi + 1}`, bi, b))}</div>
          </div>
        )}
        {step.type === "choice" && (
          <div className="mt-2 rounded-lg border border-dashed border-emerald-500/40 bg-emerald-500/[0.04] p-2.5">
            <p className="mb-1.5 truncate text-center text-[11px] text-emerald-400">
              {step.prompt == null
                ? <span className="font-mono">{step.command ? tokenPreview(step.command, labels) : "(条件命令未填)"}</span>
                : (step.prompt || "(判断问题未填)")}
              <span className="text-emerald-500/70"> · {step.prompt == null ? "exit 0 = 是" : "答 yes = 是"}</span>
            </p>
            <div className="flex gap-2.5">
              {col("是", "then", step.then ?? [])}
              {step.else_stop ? (
                <div className="min-w-0 flex-1">
                  <p className="mb-1 text-center text-[10px] text-gray-500">否</p>
                  <p className="text-center text-[11px] text-red-400/80">⏹ 结束流程</p>
                </div>
              ) : col("否(空=跳过)", "else", step.else ?? [])}
            </div>
          </div>
        )}
      </div>
    </div>
  );
}

function BranchCol({
  label, parentId, branchKey, steps, selectedId, onSelect, onDelete, dragging, onDrop, onDragState,
}: Dnd & {
  label: string;
  parentId: string;
  branchKey: BranchKey;
  steps: FlowStep[];
  selectedId: string | null;
  onSelect: (id: string) => void;
  onDelete: (id: string) => void;
}) {
  const dnd = { dragging, onDrop, onDragState };
  return (
    <div className="min-w-0 flex-1"
      onDragOver={(e) => e.preventDefault()}
      onDrop={(e) => onDrop(e, { parentId, key: branchKey, index: steps.length })}>
      <p className="mb-1 text-center text-[10px] text-gray-500">{label}</p>
      <DropGap target={{ parentId, key: branchKey, index: 0 }} compact {...dnd} />
      {steps.map((s, i) => {
        const m = TYPE_META[s.type];
        const MIcon = m.icon;
        return (
          <div key={s.id}>
            <div {...dragHandlers(s.id, onDragState)}
              onClick={(e) => { e.stopPropagation(); onSelect(s.id); }}
              className={`group/mini flex cursor-pointer items-center gap-1.5 rounded-md border bg-gray-800 px-2 py-1.5 text-xs ${
                selectedId === s.id ? "border-violet-500" : "border-gray-700 hover:border-gray-600"}`}>
              <GripVertical className="h-3 w-3 shrink-0 cursor-grab text-gray-600" />
              <MIcon className={`h-3 w-3 shrink-0 ${m.cls}`} />
              <span className="min-w-0 flex-1 truncate text-gray-200">{s.description || s.id}</span>
              <button onClick={(e) => { e.stopPropagation(); onDelete(s.id); }} title="删除"
                className="shrink-0 text-gray-600 opacity-0 transition-opacity hover:text-red-400 group-hover/mini:opacity-100">
                <Trash2 className="h-3 w-3" />
              </button>
            </div>
            <DropGap target={{ parentId, key: branchKey, index: i + 1 }} compact {...dnd} />
          </div>
        );
      })}
      {steps.length === 0 && <p className="py-1 text-center text-[10px] text-gray-600">从节点库拖子智能体/命令进来</p>}
    </div>
  );
}

function StartInspector({
  inputs, onChange, onRename, onCommitRename, stepIds,
}: {
  inputs: FlowInput[];
  onChange: (next: FlowInput[]) => void;
  onRename: (index: number, next: string) => void;
  onCommitRename: (oldName: string, next: string) => void;
  stepIds: Set<string>;
}) {
  const patch = (i: number, p: Partial<FlowInput>) =>
    onChange(inputs.map((it, idx) => (idx === i ? { ...it, ...p } : it)));
  // 同时只会有一个名字输入框在编辑:失焦重写引用时要用它获得焦点时的名字
  const focusName = useRef("");
  // 合法性之外还查撞名:与步骤 id、与其他参数重名都会被后端拒,前端先标红
  const nameOk = (v: string, index: number) => {
    const t = v.trim();
    if (!t) return true;
    if (!/^[a-z][a-z0-9_]{0,31}$/.test(t)) return false;
    if (stepIds.has(t)) return false;
    return !inputs.some((other, j) => j !== index && other.name.trim() === t);
  };
  return (
    <div className="space-y-4">
      <div className="flex items-center gap-2">
        <Play className="h-4 w-4 text-emerald-400" />
        <span className="text-sm font-semibold text-gray-100">开始 · 输入参数</span>
      </div>
      <p className="text-[11px] leading-relaxed text-gray-500">
        声明这个工作流的输入。智能体调用时按名称填写,缺必填会被提示补齐;步骤提示词/命令里直接引用参数取值。
      </p>
      {inputs.map((p, i) => (
        <div key={i} className="space-y-1.5 rounded-lg border border-gray-700 p-2.5">
          <div className="flex items-center gap-2">
            <input
              className={`${inputCls} !py-1 w-32 font-mono !text-xs ${nameOk(p.name, i) ? "" : "!border-red-500/70"}`}
              value={p.name} onChange={(e) => onRename(i, e.target.value)}
              onFocus={() => { focusName.current = p.name; }}
              onBlur={() => onCommitRename(focusName.current, p.name)}
              placeholder="参数名(如 topic)" title="小写字母开头,字母/数字/下划线,≤32;不能与步骤或其他参数重名" />
            <label className="flex cursor-pointer items-center gap-1 text-[11px] text-gray-400">
              <input type="checkbox" checked={!!p.required}
                onChange={(e) => patch(i, { required: e.target.checked || undefined })} /> 必填
            </label>
            <button onClick={() => onChange(inputs.filter((_, idx) => idx !== i))}
              className="ml-auto text-gray-600 hover:text-red-400" title="删除参数"><Trash2 className="h-3.5 w-3.5" /></button>
          </div>
          <input className={`${inputCls} !py-1 w-full !text-xs`} value={p.description ?? ""}
            onChange={(e) => patch(i, { description: e.target.value || undefined })} placeholder="说明(给调用方看)" />
          <input className={`${inputCls} !py-1 w-full !text-xs`} value={p.default ?? ""}
            onChange={(e) => patch(i, { default: e.target.value || undefined })} placeholder="默认值(可选;有默认即不算缺)" />
        </div>
      ))}
      {inputs.length < 16 && (
        <button onClick={() => onChange([...inputs, { name: "" }])}
          className="w-full rounded-lg border border-dashed border-gray-600 py-1.5 text-xs text-gray-400 transition-colors hover:border-emerald-500 hover:text-emerald-400">
          ＋ 添加参数
        </button>
      )}
    </div>
  );
}

function Inspector({
  step, steps, flowInputs, onPatch, onDelete, onBranches,
}: {
  step: FlowStep;
  steps: FlowStep[];
  flowInputs: FlowInput[];
  onPatch: (patch: Partial<FlowStep>) => void;
  onDelete: () => void;
  onBranches: (n: number) => void;
}) {
  const meta = TYPE_META[step.type];
  const Icon = meta.icon;
  const refs = refsBefore(steps, step.id, flowInputs);
  return (
    <div className="space-y-4">
      <div className="flex items-center gap-2">
        <Icon className={`h-4 w-4 ${meta.cls}`} />
        <input className="min-w-0 flex-1 bg-transparent text-sm font-semibold text-gray-100 placeholder-gray-600 focus:outline-none"
          value={step.description ?? ""} onChange={(e) => onPatch({ description: e.target.value })} placeholder={`${meta.tag}名称`} />
        <button onClick={onDelete} className="text-gray-600 hover:text-red-400" title="删除此步骤"><Trash2 className="h-4 w-4" /></button>
      </div>

      {step.type === "agent" && (
        <>
          <div>
            <p className="mb-1.5 text-[11px] text-gray-500">提示词</p>
            <RefEditor value={step.prompt ?? ""} onChange={(v) => onPatch({ prompt: v })} refs={refs}
              placeholder="这一步让子智能体做什么?写明「只返回 XXX」" />
          </div>
          <div>
            <p className="mb-1.5 text-[11px] text-gray-500">绑定技能(可选)· 从已安装技能中选</p>
            <SkillPicker value={step.skill ?? ""} onChange={(v) => onPatch({ skill: v || undefined })} />
          </div>
        </>
      )}

      {step.type === "command" && (
        <div>
          <p className="mb-1.5 text-[11px] text-gray-500">shell 命令(沙盒执行,不经 LLM)</p>
          <CommandEditor value={step.command ?? ""} onChange={(v) => onPatch({ command: v })} refs={refs}
            examples={CMD_EXAMPLES} minHeightCls="min-h-[80px]" />
          <p className="mt-1 text-[10px] leading-relaxed text-gray-600">
            stdout 即输出,可被后续步骤引用。引用的值原样传入(经环境变量),不会被 shell 再解析。
          </p>
        </div>
      )}

      {step.type === "parallel" && (
        <div>
          <p className="mb-1.5 text-[11px] text-gray-500">分支数(2~8;分支内容在画布上拖入)</p>
          <div className="flex items-center gap-2">
            <button onClick={() => onBranches((step.branches ?? []).length - 1)} disabled={(step.branches ?? []).length <= 2}
              className={`${inputCls} !py-1 disabled:opacity-30`}>−</button>
            <span className="text-sm text-gray-200">{(step.branches ?? []).length}</span>
            <button onClick={() => onBranches((step.branches ?? []).length + 1)} disabled={(step.branches ?? []).length >= 8}
              className={`${inputCls} !py-1 disabled:opacity-30`}>＋</button>
          </div>
          <p className="mt-1 text-[10px] text-gray-600">任一分支失败,整个工作流报错终止。</p>
        </div>
      )}

      {step.type === "choice" && (
        <>
          <div className="flex gap-1.5 text-[11px]">
            {(["command", "prompt"] as const).map((mode) => {
              const active = mode === "command" ? step.prompt == null : step.prompt != null;
              return (
                <button key={mode}
                  onClick={() => onPatch(mode === "command" ? { command: step.command ?? "", prompt: undefined } : { prompt: step.prompt ?? "", command: undefined })}
                  className={`rounded-lg border px-2 py-1 transition-colors ${active ? "border-emerald-500 text-emerald-400" : "border-gray-700 text-gray-500 hover:border-gray-500"}`}>
                  {mode === "command" ? "命令判断" : "智能体判断"}
                </button>
              );
            })}
          </div>
          {step.prompt == null ? (
            <div>
              <p className="mb-1.5 text-[11px] text-gray-500">判断命令(exit 0 = 走「是」)</p>
              <CommandEditor value={step.command ?? ""} onChange={(v) => onPatch({ command: v })} refs={refs}
                examples={COND_EXAMPLES} minHeightCls="min-h-[56px]" placeholder="命令成功 = 走「是」;点下方例子一键带入" />
            </div>
          ) : (
            <div>
              <p className="mb-1.5 text-[11px] text-gray-500">问智能体一个是非题(答 yes = 走「是」)</p>
              <RefEditor value={step.prompt ?? ""} onChange={(v) => onPatch({ prompt: v })} refs={refs}
                placeholder="如:上一步的结论靠谱吗?" minHeightCls="min-h-[56px]" />
            </div>
          )}
          <label className="flex cursor-pointer items-center gap-2 text-xs text-gray-300">
            <input type="checkbox" checked={!!step.else_stop}
              onChange={(e) => onPatch(e.target.checked ? { else_stop: true, else: undefined } : { else_stop: undefined, else_output: undefined, else: [] })} />
            否 → 结束整个流程
          </label>
          {step.else_stop && (
            <div>
              <p className="mb-1.5 text-[11px] text-gray-500">终止时的输出(可选)</p>
              <RefEditor value={step.else_output ?? ""} onChange={(v) => onPatch({ else_output: v || undefined })}
                refs={refs} placeholder="如:条件不满足,流程结束" minHeightCls="min-h-[44px]" />
            </div>
          )}
        </>
      )}

      {step.type === "end" && (
        <div>
          <p className="mb-1.5 text-[11px] text-gray-500">结束时的输出(可选;默认取上一步结果)</p>
          <RefEditor value={step.output ?? ""} onChange={(v) => onPatch({ output: v || undefined })}
            refs={refs} placeholder="如:任务提前结束" minHeightCls="min-h-[44px]" />
          <p className="mt-1 text-[10px] leading-relaxed text-gray-600">
            流程执行到这里立即结束;放在条件分支里即「该分支跑完就停」。不能放进并行分支,且必须是所在列的最后一步。
          </p>
        </div>
      )}

      <p className="border-t border-gray-700 pt-2 font-mono text-[10px] text-gray-600">id: {step.id}</p>
    </div>
  );
}
