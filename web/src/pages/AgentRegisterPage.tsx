import { useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { ArrowLeft, CheckCircle2, Cpu, Globe, Send } from "lucide-react";
import { createAgent } from "../api/resourceClient";

type AgentSubtype = "mcp" | "http";

const subtypeOptions: Array<{
  type: AgentSubtype;
  label: string;
  description: string;
  className: string;
  icon: typeof Cpu;
}> = [
  {
    type: "mcp",
    label: "MCP",
    description: "连接 MCP 智能体服务",
    className: "border-blue-500/30 bg-blue-500/10 text-blue-300",
    icon: Cpu,
  },
  {
    type: "http",
    label: "HTTP",
    description: "连接 HTTP 智能体服务",
    className: "border-green-500/30 bg-green-500/10 text-green-300",
    icon: Globe,
  },
];

const configPlaceholder = `{
  "url": "https://agent.example.com",
  "api_key": "sk-xxx",
  "model": "gpt-4"
}`;

export default function AgentRegisterPage() {
  const navigate = useNavigate();
  const [subtype, setSubtype] = useState<AgentSubtype>("mcp");
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [tagsInput, setTagsInput] = useState("");
  const [configText, setConfigText] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const isValid = name.trim() !== "";

  async function handleSubmit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!isValid || submitting) return;

    setSubmitting(true);
    setError(null);

    let config: Record<string, unknown> = {};
    if (configText.trim()) {
      try {
        config = JSON.parse(configText.trim());
      } catch {
        setError("JSON 配置格式不正确，请检查语法");
        setSubmitting(false);
        return;
      }
    }

    try {
      const tags = tagsInput
        .split(",")
        .map((t) => t.trim())
        .filter(Boolean);

      const result = await createAgent({
        name: name.trim(),
        description: description.trim(),
        tags,
        subtype,
        config,
      });
      navigate(`/agents/${result.id}`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "注册失败");
      setSubmitting(false);
    }
  }

  return (
    <div className="mx-auto max-w-5xl space-y-6">
      <Link
        to="/agents"
        className="flex items-center gap-2 text-sm text-gray-500 transition-colors hover:text-gray-200"
      >
        <ArrowLeft className="h-4 w-4" />
        <span>返回智能体列表</span>
      </Link>

      <div>
        <div className="inline-flex items-center gap-2 rounded-full border border-indigo-500/20 bg-indigo-500/10 px-3 py-1 text-sm text-indigo-300">
          <Cpu className="h-4 w-4" />
          <span>注册智能体</span>
        </div>
        <h1 className="mt-5 text-4xl font-extrabold tracking-tight text-gray-50">
          注册智能体
        </h1>
        <p className="mt-3 text-base text-gray-400">
          选择智能体类型并填写连接信息。
        </p>
      </div>

      {error && (
        <div className="rounded-2xl border border-red-800 bg-red-950/40 px-5 py-4 text-sm text-red-200">
          {error}
        </div>
      )}

      <form onSubmit={handleSubmit} className="space-y-6">
        <section className="rounded-3xl border border-gray-800 bg-gray-900 p-6">
          <div className="flex items-center gap-2 text-sm font-medium text-gray-200">
            <CheckCircle2 className="h-4 w-4 text-indigo-300" />
            <span>第一步：选择智能体类型</span>
          </div>

          <div className="mt-5 grid gap-4 md:grid-cols-2">
            {subtypeOptions.map((option) => {
              const Icon = option.icon;
              const selected = option.type === subtype;

              return (
                <button
                  key={option.type}
                  type="button"
                  onClick={() => setSubtype(option.type)}
                  className={`rounded-2xl border p-5 text-left transition-colors ${
                    selected
                      ? option.className
                      : "border-gray-800 bg-gray-950 text-gray-300 hover:border-gray-700 hover:bg-gray-950/80"
                  }`}
                >
                  <div className="flex items-center gap-3">
                    <div className={`flex h-11 w-11 items-center justify-center rounded-xl border ${selected ? "border-current/40 bg-black/10" : "border-gray-800 bg-gray-900"}`}>
                      <Icon className="h-5 w-5" />
                    </div>
                    <div>
                      <p className="text-lg font-semibold">{option.label}</p>
                      <p className={`mt-1 text-sm ${selected ? "text-current/80" : "text-gray-500"}`}>
                        {option.description}
                      </p>
                    </div>
                  </div>
                </button>
              );
            })}
          </div>
        </section>

        <section className="rounded-3xl border border-gray-800 bg-gray-900 p-6">
          <div className="flex items-center gap-2 text-sm font-medium text-gray-200">
            <Send className="h-4 w-4 text-indigo-300" />
            <span>第二步：填写基本信息</span>
          </div>

          <div className="mt-5 grid gap-5 md:grid-cols-2">
            <div className="md:col-span-1">
              <label className="mb-2 block text-sm font-medium text-gray-300">
                名称 <span className="ml-1 text-red-400">*</span>
              </label>
              <input
                type="text"
                value={name}
                onChange={(e) => setName(e.target.value)}
                placeholder="例如：客服智能体"
                className="w-full rounded-xl border border-gray-700 bg-gray-900 px-4 py-3 text-sm text-gray-100 placeholder-gray-500 focus:border-indigo-500 focus:outline-none"
              />
            </div>

            <div className="md:col-span-1">
              <label className="mb-2 block text-sm font-medium text-gray-300">标签</label>
              <input
                type="text"
                value={tagsInput}
                onChange={(e) => setTagsInput(e.target.value)}
                placeholder="agent, customer-service"
                className="w-full rounded-xl border border-gray-700 bg-gray-900 px-4 py-3 text-sm text-gray-100 placeholder-gray-500 focus:border-indigo-500 focus:outline-none"
              />
              <p className="mt-2 text-xs text-gray-500">使用逗号分隔多个标签</p>
            </div>

            <div className="md:col-span-2">
              <label className="mb-2 block text-sm font-medium text-gray-300">描述</label>
              <textarea
                value={description}
                onChange={(e) => setDescription(e.target.value)}
                rows={3}
                placeholder="说明该智能体的用途和能力"
                className="w-full rounded-xl border border-gray-700 bg-gray-900 px-4 py-3 text-sm text-gray-100 placeholder-gray-500 focus:border-indigo-500 focus:outline-none"
              />
            </div>

            <div className="md:col-span-2">
              <label className="mb-2 block text-sm font-medium text-gray-300">配置（JSON）</label>
              <textarea
                value={configText}
                onChange={(e) => setConfigText(e.target.value)}
                rows={8}
                placeholder={configPlaceholder}
                className="w-full rounded-xl border border-gray-700 bg-gray-900 px-4 py-3 font-mono text-sm text-gray-100 placeholder-gray-500 focus:border-indigo-500 focus:outline-none"
              />
              <p className="mt-2 text-xs text-gray-500">可选，请填写有效的 JSON 格式配置</p>
            </div>
          </div>

          <div className="mt-6 flex flex-col gap-3 border-t border-gray-800 pt-6 sm:flex-row sm:items-center sm:justify-end">
            <button
              type="submit"
              disabled={!isValid || submitting}
              className="inline-flex items-center justify-center gap-2 rounded-xl bg-indigo-600 px-5 py-3 text-sm font-medium text-white transition-colors hover:bg-indigo-500 disabled:cursor-not-allowed disabled:opacity-60"
            >
              <Send className="h-4 w-4" />
              <span>{submitting ? "注册中..." : "注册智能体"}</span>
            </button>
          </div>
        </section>
      </form>
    </div>
  );
}
