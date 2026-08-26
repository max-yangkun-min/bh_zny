import type { FlowInput, FlowStep } from "./components/FlowChartView";
import type { RefOption } from "./components/RefEditor";

function toRef(step: FlowStep): RefOption {
  // end 节点不产出值,调用方都会先跳过它,这里收窄给 RefOption 的四类 kind
  return { id: step.id, label: step.description || step.id, kind: step.type as RefOption["kind"] };
}

/** 「开始」节点声明的输入:从第一步起就可引用。 */
function inputRefs(inputs: FlowInput[]): RefOption[] {
  return inputs
    .filter((p) => p.name.trim())
    .map((p) => ({ id: p.name, label: p.name, kind: "input" as const }));
}

/** References guaranteed to exist immediately before the selected step. */
export function refsBefore(steps: FlowStep[], id: string, inputs: FlowInput[] = []): RefOption[] {
  const available: RefOption[] = inputRefs(inputs);
  for (const step of steps) {
    if (step.id === id) return available;

    for (const branch of [
      ...(step.branches ?? []),
      step.then ?? [],
      step.else ?? [],
    ]) {
      const branchPrefix: RefOption[] = [];
      for (const inner of branch) {
        if (inner.id === id) return [...available, ...branchPrefix];
        if (inner.type !== "end") branchPrefix.push(toRef(inner));
      }
    }

    // Every parallel branch runs, so all branch outputs become available once
    // the parallel node completes. Choice branch outputs are conditional and
    // deliberately remain hidden; only the choice aggregate is guaranteed.
    if (step.type === "parallel") {
      for (const branch of step.branches ?? []) {
        for (const inner of branch) available.push(toRef(inner));
      }
    }
    if (step.type !== "end") available.push(toRef(step));
  }
  return available;
}

/** References guaranteed to be available to the final result template. */
export function allRefs(steps: FlowStep[], inputs: FlowInput[] = []): RefOption[] {
  const available: RefOption[] = inputRefs(inputs);
  for (const step of steps) {
    if (step.type === "parallel") {
      for (const branch of step.branches ?? []) {
        for (const inner of branch) available.push(toRef(inner));
      }
    }
    if (step.type !== "end") available.push(toRef(step));
  }
  return available;
}
