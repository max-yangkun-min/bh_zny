import type { FlowStep } from "./components/FlowChartView";
import type { RefOption } from "./components/RefEditor";

function toRef(step: FlowStep): RefOption {
  return { id: step.id, label: step.description || step.id, kind: step.type };
}

/** References guaranteed to exist immediately before the selected step. */
export function refsBefore(steps: FlowStep[], id: string): RefOption[] {
  const available: RefOption[] = [];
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
        branchPrefix.push(toRef(inner));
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
    available.push(toRef(step));
  }
  return available;
}

/** References guaranteed to be available to the final result template. */
export function allRefs(steps: FlowStep[]): RefOption[] {
  const available: RefOption[] = [];
  for (const step of steps) {
    if (step.type === "parallel") {
      for (const branch of step.branches ?? []) {
        for (const inner of branch) available.push(toRef(inner));
      }
    }
    available.push(toRef(step));
  }
  return available;
}
