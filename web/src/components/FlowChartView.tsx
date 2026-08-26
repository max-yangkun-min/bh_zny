import { useEffect, useState } from "react";
import { ArrowDown, Bot, GitFork, Split, Terminal } from "lucide-react";
import type { RegistryClient } from "../api/registryClient";
import { stepLabels, tokenPreview } from "./flowPreview";

// 结构化工作流(DSL)的流程图渲染:直接读 flow.json(源头),100% 保真——
// 明确不做「代码反推图」。纵向步骤流 + 并行组横排,纯 CSS,无图库依赖。

export interface FlowStep {
  id: string;
  type: "agent" | "command" | "parallel" | "choice" | "end";
  description?: string;
  prompt?: string;
  skill?: string;
  command?: string;
  branches?: FlowStep[][];
  then?: FlowStep[];
  else?: FlowStep[];
  else_stop?: boolean;
  else_output?: string;
  output?: string;
}

/** 「开始」节点声明的输入参数(flow.json 顶层 inputs)。 */
export interface FlowInput {
  name: string;
  description?: string;
  required?: boolean;
  default?: string;
}

export default function FlowChartView({ api, name }: { api: RegistryClient; name: string }) {
  const [steps, setSteps] = useState<FlowStep[] | null>(null);
  const [inputs, setInputs] = useState<FlowInput[]>([]);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let alive = true;
    api
      .readFile(name, "flow.json")
      .then((f) => {
        if (!alive) return;
        const data = JSON.parse(f.content);
        if (Array.isArray(data?.steps)) setSteps(data.steps as FlowStep[]);
        else setError("flow.json 缺少 steps");
        setInputs(Array.isArray(data?.inputs) ? (data.inputs as FlowInput[]) : []);
      })
      .catch((err) => alive && setError(err instanceof Error ? err.message : String(err)));
    return () => {
      alive = false;
    };
  }, [api, name]);

  if (error) return <p className="text-sm text-gray-500">流程图不可用:{error}</p>;
  if (!steps) return <p className="text-sm text-gray-500">加载流程图…</p>;
  return <FlowChartSteps steps={steps} inputs={inputs} />;
}

/** 纯渲染版:builder 实时预览等场景直接喂 steps。 */
export function FlowChartSteps({ steps, inputs }: { steps: FlowStep[]; inputs?: FlowInput[] }) {
  if (steps.length === 0) return <p className="text-sm text-gray-500">(还没有步骤)</p>;
  const labels = stepLabels(steps);
  return (
    <div className="flex flex-col items-center gap-1">
      {inputs && inputs.length > 0 && (
        <>
          <div className="w-full max-w-xl rounded-lg border border-emerald-500/40 bg-emerald-500/[0.04] px-4 py-2 text-center text-xs text-emerald-400/90">
            ▶ 开始 · 输入: {inputs.map((p) => p.name + (p.required ? "*" : "")).join("、")}
          </div>
          <ArrowDown className="h-4 w-4 text-gray-600" />
        </>
      )}
      {steps.map((step, i) => (
        <div key={step.id || i} className="flex w-full flex-col items-center gap-1">
          {i > 0 && <ArrowDown className="h-4 w-4 text-gray-600" />}
          <StepNode step={step} labels={labels} />
        </div>
      ))}
    </div>
  );
}

function StepNode({ step, labels }: { step: FlowStep; labels: Record<string, string> }) {
  if (step.type === "choice") {
    const isCmd = step.prompt == null;
    const cond = isCmd ? step.command : step.prompt;
    return (
      <div className="w-full rounded-xl border border-dashed border-emerald-500/40 bg-emerald-500/[0.03] p-3">
        <div className="mb-1.5 flex items-center justify-center gap-1.5 text-xs text-emerald-500">
          <Split className="h-3.5 w-3.5" />
          {step.description || "条件"} · {isCmd ? "命令判断(exit 0 = 是)" : "智能体判断(yes = 是)"}
        </div>
        {cond && (
          <p className={`mb-2 line-clamp-1 text-center text-xs ${isCmd ? "font-mono text-amber-500" : "text-gray-400"}`} title={cond}>
            {tokenPreview(cond, labels)}
          </p>
        )}
        <div className="flex flex-wrap justify-center gap-3">
          <ChoiceBranch label="是" steps={step.then ?? []} labels={labels} />
          {step.else_stop ? (
            <div className="flex min-w-[200px] flex-1 flex-col items-center gap-1">
              <span className="text-[10px] text-emerald-500/80">否</span>
              <span className="text-xs text-red-400/80" title={step.else_output || undefined}>
                ⏹ 结束流程{step.else_output ? `,输出:${tokenPreview(step.else_output, labels)}` : ""}
              </span>
            </div>
          ) : (
            <ChoiceBranch label="否" steps={step.else ?? []} labels={labels} />
          )}
        </div>
      </div>
    );
  }
  if (step.type === "parallel") {
    return (
      <div className="w-full rounded-xl border border-dashed border-blue-500/40 bg-blue-500/[0.03] p-3">
        <div className="mb-2 flex items-center justify-center gap-1.5 text-xs text-blue-400">
          <GitFork className="h-3.5 w-3.5" />
          {step.description || "并行"} · {step.branches?.length ?? 0} 分支
        </div>
        <div className="flex flex-wrap justify-center gap-3">
          {(step.branches ?? []).map((branch, bi) => (
            <div key={bi} className="flex min-w-[200px] flex-1 flex-col items-center gap-1">
              {branch.map((inner, ii) => (
                <div key={inner.id} className="flex w-full flex-col items-center gap-1">
                  {ii > 0 && <ArrowDown className="h-3.5 w-3.5 text-gray-600" />}
                  <StepCard step={inner} labels={labels} />
                </div>
              ))}
            </div>
          ))}
        </div>
      </div>
    );
  }
  return <StepCard step={step} labels={labels} />;
}

function ChoiceBranch({ label, steps, labels }: { label: string; steps: FlowStep[]; labels: Record<string, string> }) {
  return (
    <div className="flex min-w-[200px] flex-1 flex-col items-center gap-1">
      <span className="text-[10px] text-emerald-500/80">{label}</span>
      {steps.length === 0 && <span className="text-xs text-gray-600">(跳过)</span>}
      {steps.map((inner, ii) => (
        <div key={inner.id} className="flex w-full flex-col items-center gap-1">
          {ii > 0 && <ArrowDown className="h-3.5 w-3.5 text-gray-600" />}
          <StepCard step={inner} labels={labels} />
        </div>
      ))}
    </div>
  );
}

function StepCard({ step, labels }: { step: FlowStep; labels: Record<string, string> }) {
  if (step.type === "end") {
    return (
      <div className="w-full max-w-xl rounded-lg border border-red-500/40 bg-red-500/[0.04] px-4 py-2 text-center text-xs text-red-400/90">
        ⏹ {step.description || "结束流程"}
        {step.output ? ` · 输出:${tokenPreview(step.output, labels)}` : ""}
      </div>
    );
  }
  const isCmd = step.type === "command";
  const Icon = isCmd ? Terminal : Bot;
  const preview = isCmd ? step.command : step.prompt;
  return (
    <div className="w-full max-w-xl rounded-lg border border-gray-700 bg-gray-800 px-4 py-2.5">
      <div className="flex items-center gap-2">
        <Icon className={`h-4 w-4 shrink-0 ${isCmd ? "text-amber-400" : "text-blue-400"}`} />
        <span className="truncate text-sm font-medium text-gray-100">
          {step.description || step.id}
        </span>
        <span className="ml-auto shrink-0 rounded bg-gray-700 px-1.5 py-0.5 text-[10px] text-gray-400">
          {isCmd ? "命令" : "子智能体"}
        </span>
        {step.skill && (
          <span className="shrink-0 rounded bg-purple-500/15 px-1.5 py-0.5 text-[10px] text-purple-400">
            skill: {step.skill}
          </span>
        )}
      </div>
      {preview && (
        <p
          className={`mt-1 line-clamp-2 text-xs ${isCmd ? "font-mono text-amber-500" : "text-gray-400"}`}
          title={tokenPreview(preview, labels)}
        >
          {tokenPreview(preview, labels)}
        </p>
      )}
    </div>
  );
}
