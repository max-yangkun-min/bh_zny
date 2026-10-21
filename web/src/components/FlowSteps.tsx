import { Bot, GitBranch, Split, Square, Terminal } from "lucide-react";
import type { FlowOutlineStep } from "../api/types";

const KIND: Record<string, { icon: typeof Bot; label: string }> = {
  agent: { icon: Bot, label: "子智能体" },
  command: { icon: Terminal, label: "命令" },
  parallel: { icon: Split, label: "并行" },
  choice: { icon: GitBranch, label: "条件" },
  end: { icon: Square, label: "结束" },
};

/** flows/main.yaml 的只读步骤列表：顺序即执行顺序，并行/条件分支缩进展示。 */
export default function FlowSteps({ steps }: { steps: FlowOutlineStep[] }) {
  return (
    <ol className="space-y-2">
      {steps.map((step, index) => (
        <Step key={step.id} step={step} index={index + 1} />
      ))}
    </ol>
  );
}

function Step({ step, index }: { step: FlowOutlineStep; index?: number }) {
  const kind = KIND[step.type] ?? KIND.command;
  const Icon = kind.icon;
  return (
    <li className="rounded-lg border border-gray-800 bg-gray-950/40 px-3 py-2">
      <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-sm">
        {index !== undefined && <span className="w-5 shrink-0 text-right text-xs text-gray-500">{index}</span>}
        <Icon className="h-4 w-4 shrink-0 text-violet-400" aria-hidden />
        <span className="min-w-0 break-words text-gray-100">{step.title}</span>
        <span className="text-xs text-gray-500">{kind.label}</span>
        {step.skill && (
          <span className="rounded bg-gray-800 px-1.5 py-0.5 font-mono text-xs text-gray-300">{step.skill}</span>
        )}
      </div>
      {step.branches && (
        <div className="mt-2 space-y-2 pl-7">
          {step.branches.map((branch, i) => (
            <Branch key={i} label={`分支 ${i + 1}`} steps={branch} />
          ))}
        </div>
      )}
      {step.then && (
        <div className="mt-2 space-y-2 pl-7">
          <Branch label="满足时" steps={step.then} />
          {step.else && step.else.length > 0 && <Branch label="不满足时" steps={step.else} />}
          {step.else_stop && <p className="text-xs text-gray-500">不满足时：结束流程</p>}
        </div>
      )}
    </li>
  );
}

function Branch({ label, steps }: { label: string; steps: FlowOutlineStep[] }) {
  return (
    <div>
      <p className="mb-1 text-xs text-gray-500">{label}</p>
      <ul className="space-y-1.5">
        {steps.map((step) => (
          <Step key={step.id} step={step} />
        ))}
      </ul>
    </div>
  );
}
