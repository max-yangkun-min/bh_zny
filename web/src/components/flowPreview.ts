import type { FlowStep } from "./FlowChartView";

/** id → 步骤名映射(预览用)。 */
export function stepLabels(steps: FlowStep[]): Record<string, string> {
  const out: Record<string, string> = {};
  const walk = (ss: FlowStep[]) =>
    ss.forEach((s) => {
      out[s.id] = s.description || s.id;
      s.branches?.forEach(walk);
      if (s.then) walk(s.then);
      if (s.else) walk(s.else);
    });
  walk(steps);
  return out;
}

/** 预览文本:{{id}} 占位符显示为 ⟨步骤名⟩,用户不见花括号(编辑态是引用胶囊)。 */
export function tokenPreview(text: string, labels: Record<string, string>): string {
  return text.replace(/\{\{([A-Za-z_][\w-]*)\}\}/g, (_, id: string) => `⟨${labels[id] || id}⟩`);
}
