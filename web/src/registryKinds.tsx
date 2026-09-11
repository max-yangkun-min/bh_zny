/* eslint-disable react-refresh/only-export-components -- 配置模块:导出 kind 常量,内含 render 函数 */
// 三类资源的前端配置——市场页/详情页按此渲染差异部分(设计文档 §2.8)。

import { Puzzle, Webhook, Workflow } from "lucide-react";
import type { ReactNode } from "react";
import { hooksApi, pluginsApi, workflowsApi, type RegistryClient, type RegistryDetail } from "./api/registryClient";
import FlowChartView from "./components/FlowChartView";
import HookEventTimeline from "./components/HookEventTimeline";

export interface RegistryKindUI {
  api: RegistryClient;
  label: string;
  icon: typeof Workflow;
  /** 类型主题色(design/resource-builders.pen):卡片左缘条 / 图标底 / 文字 / hover。 */
  accent: { bar: string; tile: string; text: string; hover: string; button: string };
  subtitle: string;
  builderPath?: string;
  editPath?: (detail: RegistryDetail) => string | null;
  /** 安装前的知情确认;null = 不确认。 */
  installConfirm: (detail: RegistryDetail) => string | null;
  /** 详情页信息区差异行。 */
  renderInfo: (detail: RegistryDetail) => ReactNode;
  /** 详情页富展示区(流程图 / 事件轴 / 组件清单)。 */
  renderRich?: (detail: RegistryDetail) => ReactNode;
  uploadHint: string;
}

const EVENT_LABELS: Record<string, string> = {
  ChatStart: "对话开始",
  SkillStart: "技能开始",
  PreToolUse: "工具调用前",
  PostToolUse: "工具调用后",
  SkillEnd: "技能结束",
  Stop: "回合结束",
};

function Row({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="flex items-start gap-3 text-sm">
      <span className="w-28 shrink-0 text-gray-400">{label}</span>
      <div className="flex flex-wrap items-center gap-1.5">{children}</div>
    </div>
  );
}

function Badge({ children, tone = "blue" }: { children: ReactNode; tone?: "blue" | "red" | "gray" | "teal" }) {
  const cls = {
    blue: "bg-blue-500/10 text-blue-300",
    red: "bg-red-500/10 text-red-400",
    gray: "bg-gray-700 text-gray-300",
    teal: "bg-teal-500/10 text-teal-400",
  }[tone];
  return <span className={`rounded px-2 py-0.5 text-xs ${cls}`}>{children}</span>;
}

export const PLUGIN_KIND: RegistryKindUI = {
  api: pluginsApi,
  label: "插件",
  icon: Puzzle,
  accent: {
    bar: "bg-teal-500",
    tile: "bg-teal-500/10 text-teal-400",
    text: "text-teal-400",
    hover: "hover:border-teal-500",
    button: "bg-teal-600 hover:bg-teal-500",
  },
  subtitle: "技能包 + MCP 工具组。安装后新会话自动可用,/ 菜单可选到插件里的技能。",
  uploadHint: "zip 根目录须有 plugin.json(Agent Plugins 1.0.0:带 $schema 与 name);技能放 skills/<名>/SKILL.md;MCP 放 mcp.json(server 须带 type)",
  installConfirm: () => null,
  renderInfo: (d) => {
    const skills = (d.extras.skills as string[] | undefined) ?? [];
    return (
      <div className="space-y-3">
        <Row label="技能">
          {skills.length === 0 ? <span className="text-gray-600">无</span> : skills.map((s) => <Badge key={s} tone="teal">{s}</Badge>)}
        </Row>
        <Row label="MCP 工具组">
          {(() => {
            const servers = (d.extras.mcp_servers as string[] | undefined) ?? [];
            if (servers.length > 0) return servers.map((s) => <Badge key={s}>{s}</Badge>);
            return d.extras.has_mcp ? <Badge>mcp.json</Badge> : <span className="text-gray-600">无</span>;
          })()}
        </Row>
        {(d.extras.has_config as boolean | undefined) ? (
          <Row label="配置"><Badge tone="teal">安装后需填写</Badge></Row>
        ) : null}
        {(d.extras.has_app as boolean | undefined) ? (
          <Row label="交互卡片"><Badge tone="teal">MCP Apps</Badge></Row>
        ) : null}
      </div>
    );
  },
};

export const WORKFLOW_KIND: RegistryKindUI = {
  api: workflowsApi,
  label: "工作流",
  icon: Workflow,
  accent: {
    bar: "bg-violet-500",
    tile: "bg-violet-500/10 text-violet-400",
    text: "text-violet-400",
    hover: "hover:border-violet-500",
    button: "bg-violet-600 hover:bg-violet-500",
  },
  subtitle: "多步编排:按流程派子智能体与命令执行。安装后在会话 / 菜单里显式触发。",
  uploadHint: "zip 根目录须有 workflow.json;结构化(kind=dsl)需 flow.json,代码档需 main.py",
  builderPath: "/workflows/new",
  editPath: (d) => (d.extras.kind === "dsl" && d.editable ? `/workflows/${d.name}/edit` : null),
  installConfirm: () => null,
  renderInfo: (d) => (
    <div className="space-y-3">
      <Row label="类型">
        <Badge>{d.extras.kind === "dsl" ? "结构化(DSL)" : "代码"}工作流</Badge>
      </Row>
      <Row label="触发方式">
        <span className="text-gray-300">用户在会话 / 菜单显式触发(不会被模型自动调用)</span>
      </Row>
    </div>
  ),
  renderRich: (d) =>
    d.extras.kind === "dsl" ? (
      <section className="rounded-xl border border-gray-700 bg-gray-800 p-5">
        <h2 className="mb-4 font-medium text-gray-100">流程图</h2>
        <FlowChartView api={workflowsApi} name={d.name} />
      </section>
    ) : null,
};

export const HOOK_KIND: RegistryKindUI = {
  api: hooksApi,
  label: "Hook",
  icon: Webhook,
  accent: {
    bar: "bg-amber-500",
    tile: "bg-amber-500/10 text-amber-400",
    text: "text-amber-400",
    hover: "hover:border-amber-500",
    button: "bg-amber-500 hover:bg-amber-400 !text-[#221a0c]",
  },
  subtitle: "生命周期钩子:装了即自动生效,在指定事件点执行命令(工具调用前可拦截)。",
  uploadHint: "zip 根目录须有 hook.json",
  builderPath: "/hooks/new",
  installConfirm: (d) =>
    d.extras.can_deny === true
      ? "此 Hook 含「工具调用前」拦截:安装后会在每次工具调用前自动运行,并可能拒绝该操作。确认安装?"
      : "此 Hook 安装后将在对应事件点自动运行(无需手动触发)。确认安装?",
  renderInfo: (d) => {
    const events = (d.extras.events as string[] | undefined) ?? [];
    return (
      <div className="space-y-3">
        <Row label="监听事件">
          {events.map((e) => <Badge key={e}>{EVENT_LABELS[e] || e}</Badge>)}
          {d.extras.can_deny === true && <Badge tone="red">拦截型:可拒绝工具调用</Badge>}
        </Row>
        <Row label="命令条数"><span className="text-gray-300">{String(d.extras.entry_count ?? 0)}</span></Row>
        <Row label="生效方式"><span className="text-gray-300">安装即生效(事件驱动,无需手动触发)</span></Row>
      </div>
    );
  },
  renderRich: (d) =>
    d.extras.rules ? (
      <section className="rounded-xl border border-gray-700 bg-gray-800 p-5">
        <h2 className="mb-4 font-medium text-gray-100">事件轴</h2>
        <HookEventTimeline rules={d.extras.rules as never} />
      </section>
    ) : null,
};

export const KINDS: Record<string, RegistryKindUI> = {
  plugins: PLUGIN_KIND,
  workflows: WORKFLOW_KIND,
  hooks: HOOK_KIND,
};
