import type { FlowStep } from "./components/FlowChartView";

// 工作流草稿的不可变树操作:id 分配、按 id 增删改、分支内定位/移动。
// 纯函数,builder 页面只负责渲染与事件。

export type BranchKey = "then" | "else" | number;

export function walk(steps: FlowStep[], fn: (s: FlowStep) => void) {
  for (const s of steps) {
    fn(s);
    s.branches?.forEach((b) => walk(b, fn));
    if (s.then) walk(s.then, fn);
    if (s.else) walk(s.else, fn);
  }
}

export function nextId(steps: FlowStep[], taken?: Iterable<string>): string {
  // 步骤 id 与输入参数名共享命名空间(后端 _validate_inputs 拒绝重名):
  // 分配新 id 时必须把参数名也算进占用,否则输入叫 s1 时新步骤照样拿到 s1,保存必败
  const used = new Set<string>(taken ?? []);
  walk(steps, (s) => used.add(s.id));
  for (let i = 1; ; i++) {
    if (!used.has(`s${i}`)) return `s${i}`;
  }
}

export function newStep(type: FlowStep["type"], id: string): FlowStep {
  switch (type) {
    case "parallel":
      return { id, type, description: "并行", branches: [[], []] };
    case "choice":
      return { id, type, description: "条件", command: "", then: [], else: [] };
    case "command":
      return { id, type, description: "命令", command: "" };
    case "end":
      return { id, type, description: "结束" };
    default:
      return { id, type, description: "", prompt: "" };
  }
}

export function mapById(steps: FlowStep[], id: string, fn: (s: FlowStep) => FlowStep): FlowStep[] {
  return steps.map((s) => {
    if (s.id === id) return fn(s);
    const next: FlowStep = { ...s };
    if (s.branches) next.branches = s.branches.map((b) => mapById(b, id, fn));
    if (s.then) next.then = mapById(s.then, id, fn);
    if (s.else) next.else = mapById(s.else, id, fn);
    return next;
  });
}

export function removeById(steps: FlowStep[], id: string): FlowStep[] {
  return steps
    .filter((s) => s.id !== id)
    .map((s) => {
      const next: FlowStep = { ...s };
      if (s.branches) next.branches = s.branches.map((b) => removeById(b, id));
      if (s.then) next.then = removeById(s.then, id);
      if (s.else) next.else = removeById(s.else, id);
      return next;
    });
}

export function findById(steps: FlowStep[], id: string | null): FlowStep | null {
  if (!id) return null;
  let hit: FlowStep | null = null;
  walk(steps, (s) => {
    if (s.id === id) hit = s;
  });
  return hit;
}

/** end 位置不变量:end 必须是所在列表最后一步,任何节点不能落在 end 之后。返回违规提示或 null。 */
export function endPlacementError(list: FlowStep[], index: number, type: FlowStep["type"]): string | null {
  const endIdx = list.findIndex((s) => s.type === "end");
  if (endIdx !== -1 && index > endIdx) return "结束节点后面不能再放步骤";
  if (type === "end" && index < list.length) return "结束节点必须放在最后";
  return null;
}

function branchList(parent: FlowStep, key: BranchKey): FlowStep[] {
  if (key === "then") return parent.then ?? [];
  if (key === "else") return parent.else ?? [];
  return parent.branches?.[key] ?? [];
}

function withBranch(parent: FlowStep, key: BranchKey, list: FlowStep[]): FlowStep {
  if (key === "then" || key === "else") return { ...parent, [key]: list };
  return { ...parent, branches: (parent.branches ?? []).map((b, i) => (i === key ? list : b)) };
}

/** 在父步骤的某个分支 index 处插入(顶层用 parentId=null)。 */
export function insertAt(steps: FlowStep[], parentId: string | null, key: BranchKey, index: number, step: FlowStep): FlowStep[] {
  if (parentId === null) return [...steps.slice(0, index), step, ...steps.slice(index)];
  return mapById(steps, parentId, (p) => {
    const list = branchList(p, key);
    return withBranch(p, key, [...list.slice(0, index), step, ...list.slice(index)]);
  });
}

/** 把已有步骤移动到目标位置(先摘掉再插入;同列表内目标 index 按摘除前计算)。 */
export function moveTo(steps: FlowStep[], id: string, parentId: string | null, key: BranchKey, index: number): FlowStep[] {
  const step = findById(steps, id);
  if (!step) return steps;
  // parallel/choice 只能在顶层;end 不能进并行分支(分支函数里 return 退不出全流程)
  if (parentId !== null && (step.type === "parallel" || step.type === "choice")) return steps;
  // 数字 key 只有配上非 null parent 才是并行分支:顶层移动也传 key=0
  if (step.type === "end" && parentId !== null && typeof key === "number") return steps;
  const sourceList = parentId === null ? steps : branchList(findById(steps, parentId)!, key);
  const sourceIdx = sourceList.findIndex((s) => s.id === id);
  const target = sourceIdx !== -1 && sourceIdx < index ? index - 1 : index;
  const destList = sourceList.filter((s) => s.id !== id);
  if (endPlacementError(destList, target, step.type)) return steps;
  return insertAt(removeById(steps, id), parentId, key, target, step);
}
