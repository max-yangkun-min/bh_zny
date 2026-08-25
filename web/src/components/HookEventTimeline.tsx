import { MessageSquare, OctagonX, Play, Square, Wrench, Zap } from "lucide-react";

// Hook 事件轴:按 agent 生命周期顺序分段展示各事件下的命令(matcher + command +
// timeout),PreToolUse 打「拦截型」红标。数据来自后端 detail.extras.rules(已清洗)。

interface HookRule {
  matcher: string;
  commands: { command: string; timeout?: number | null }[];
}

const EVENT_META: Record<string, { label: string; icon: typeof Zap; deny?: boolean }> = {
  ChatStart: { label: "对话开始", icon: MessageSquare },
  SkillStart: { label: "技能开始", icon: Play },
  PreToolUse: { label: "工具调用前", icon: Wrench, deny: true },
  PostToolUse: { label: "工具调用后", icon: Wrench },
  SkillEnd: { label: "技能结束", icon: Square },
  Stop: { label: "回合结束", icon: Square },
};
const EVENT_ORDER = ["ChatStart", "SkillStart", "PreToolUse", "PostToolUse", "SkillEnd", "Stop"];

export default function HookEventTimeline({ rules }: { rules: Record<string, HookRule[]> }) {
  const events = EVENT_ORDER.filter((e) => rules[e]?.length);
  if (events.length === 0) return <p className="text-sm text-gray-500">(无命令)</p>;
  return (
    <div className="relative ml-2 border-l border-gray-700 pl-5">
      {events.map((event) => {
        const meta = EVENT_META[event] ?? { label: event, icon: Zap };
        const Icon = meta.icon;
        return (
          <div key={event} className="relative pb-5 last:pb-0">
            <div className="absolute -left-[27px] flex h-4 w-4 items-center justify-center rounded-full border border-gray-600 bg-gray-800">
              <Icon className="h-2.5 w-2.5 text-blue-400" />
            </div>
            <div className="mb-1.5 flex items-center gap-2">
              <span className="text-sm font-medium text-gray-100">{meta.label}</span>
              <span className="text-[10px] text-gray-500">{event}</span>
              {meta.deny && (
                <span className="inline-flex items-center gap-1 rounded bg-red-500/10 px-1.5 py-0.5 text-[10px] text-red-300">
                  <OctagonX className="h-3 w-3" />
                  拦截型:exit 2 可拒绝该工具调用
                </span>
              )}
            </div>
            <div className="space-y-2">
              {rules[event].map((rule, ri) => (
                <div key={ri} className="rounded-lg border border-gray-700 bg-gray-900/60 p-2.5">
                  {rule.matcher && (
                    <div className="mb-1.5 text-[11px] text-gray-400">
                      匹配工具:
                      <code className="ml-1 rounded bg-gray-700 px-1.5 py-0.5 text-gray-200">
                        {rule.matcher}
                      </code>
                    </div>
                  )}
                  {rule.commands.map((c, ci) => (
                    <div key={ci} className="flex items-start gap-2">
                      <pre className="min-w-0 flex-1 overflow-x-auto whitespace-pre-wrap break-all rounded bg-gray-950 px-2.5 py-1.5 font-mono text-xs leading-relaxed text-green-300">
                        {c.command}
                      </pre>
                      {c.timeout != null && (
                        <span className="shrink-0 pt-1.5 text-[10px] text-gray-500">
                          {c.timeout}s
                        </span>
                      )}
                    </div>
                  ))}
                </div>
              ))}
            </div>
          </div>
        );
      })}
    </div>
  );
}
