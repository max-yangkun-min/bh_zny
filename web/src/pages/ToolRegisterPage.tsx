import { useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import {
  ArrowLeft,
  CheckCircle2,
  Cpu,
  Globe,
  PlugZap,
  Send,
  ShieldCheck,
  Wrench,
} from "lucide-react";
import { registerProvider } from "../api/toolClient";
import type { RegisterProviderRequest, ToolProviderType } from "../api/toolTypes";

type MCPTransport = "streamable_http" | "sse";
type N8NMethod = "GET" | "POST" | "PUT" | "DELETE";

const providerOptions: Array<{
  type: ToolProviderType;
  label: string;
  description: string;
  className: string;
  icon: typeof Cpu;
}> = [
  {
    type: "mcp",
    label: "MCP",
    description: "连接 MCP Server，自动发现可调用工具",
    className: "border-blue-500/30 bg-blue-500/10 text-blue-300",
    icon: Cpu,
  },
  {
    type: "openapi",
    label: "OpenAPI",
    description: "解析 OpenAPI 文档，将接口转换为工具",
    className: "border-green-500/30 bg-green-500/10 text-green-300",
    icon: Globe,
  },
  {
    type: "n8n",
    label: "n8n",
    description: "注册 workflow webhook，统一纳入发现和探活",
    className: "border-orange-500/30 bg-orange-500/10 text-orange-300",
    icon: PlugZap,
  },
  {
    type: "dify",
    label: "Dify",
    description: "接入 Dify App，自动同步表单和元数据",
    className: "border-purple-500/30 bg-purple-500/10 text-purple-300",
    icon: Wrench,
  },
];

function buildRequest(params: {
  providerType: ToolProviderType;
  name: string;
  description: string;
  url: string;
  tagsInput: string;
  transport: MCPTransport;
  httpMethod: N8NMethod;
  instanceUrl: string;
  apiKey: string;
  appApiKey: string;
}): RegisterProviderRequest {
  const tags = params.tagsInput
    .split(",")
    .map((tag) => tag.trim())
    .filter(Boolean);

  const request: RegisterProviderRequest = {
    provider_type: params.providerType,
    name: params.name.trim(),
    description: params.description.trim(),
    url: params.url.trim(),
    tags,
    config: {},
  };

  if (params.providerType === "mcp") {
    request.config = { transport: params.transport };
  } else if (params.providerType === "n8n") {
    request.config = {
      http_method: params.httpMethod,
      ...(params.instanceUrl.trim() ? { instance_url: params.instanceUrl.trim() } : {}),
      ...(params.apiKey.trim() ? { api_key: params.apiKey.trim() } : {}),
    };
  } else if (params.providerType === "dify") {
    request.config = { app_api_key: params.appApiKey.trim() };
  }

  return request;
}

export default function ToolRegisterPage() {
  const navigate = useNavigate();
  const [providerType, setProviderType] = useState<ToolProviderType>("mcp");
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [url, setUrl] = useState("");
  const [tagsInput, setTagsInput] = useState("");
  const [transport, setTransport] = useState<MCPTransport>("streamable_http");
  const [httpMethod, setHttpMethod] = useState<N8NMethod>("POST");
  const [instanceUrl, setInstanceUrl] = useState("");
  const [apiKey, setApiKey] = useState("");
  const [appApiKey, setAppApiKey] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const isValid =
    name.trim() !== "" &&
    url.trim() !== "" &&
    (providerType !== "dify" || appApiKey.trim() !== "");

  async function handleSubmit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!isValid || submitting) {
      return;
    }

    setSubmitting(true);
    setError(null);

    try {
      const request = buildRequest({
        providerType,
        name,
        description,
        url,
        tagsInput,
        transport,
        httpMethod,
        instanceUrl,
        apiKey,
        appApiKey,
      });
      const provider = await registerProvider(request);
      navigate(`/tools/${provider.id}`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "注册失败");
      setSubmitting(false);
    }
  }

  return (
    <div className="mx-auto max-w-5xl space-y-6">
      <div className="flex items-center gap-2 text-sm text-gray-500">
        <Link to="/tools" className="inline-flex items-center gap-1 transition-colors hover:text-gray-200">
          <ArrowLeft className="h-4 w-4" />
          <span>返回 Tool 列表</span>
        </Link>
      </div>

      <div>
        <div className="inline-flex items-center gap-2 rounded-full border border-indigo-500/20 bg-indigo-500/10 px-3 py-1 text-sm text-indigo-300">
          <ShieldCheck className="h-4 w-4" />
          <span>注册 Provider</span>
        </div>
        <h1 className="mt-5 text-4xl font-extrabold tracking-tight text-gray-50">
          注册工具服务
        </h1>
        <p className="mt-3 text-base text-gray-400">
          选择 Provider 类型并填写连接信息，系统会自动发现可用工具。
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
            <span>第一步：选择 Provider 类型</span>
          </div>

          <div className="mt-5 grid gap-4 md:grid-cols-2">
            {providerOptions.map((option) => {
              const Icon = option.icon;
              const selected = option.type === providerType;

              return (
                <button
                  key={option.type}
                  type="button"
                  onClick={() => setProviderType(option.type)}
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
            <span>第二步：填写连接信息</span>
          </div>

          <div className="mt-5 grid gap-5 md:grid-cols-2">
            <div className="md:col-span-1">
              <label className="mb-2 block text-sm font-medium text-gray-300">名称</label>
              <input
                type="text"
                value={name}
                onChange={(event) => setName(event.target.value)}
                placeholder="例如：Internal MCP Hub"
                className="w-full rounded-xl border border-gray-700 bg-gray-900 px-4 py-3 text-sm text-gray-100 placeholder-gray-500 focus:border-indigo-500 focus:outline-none"
              />
            </div>

            <div className="md:col-span-1">
              <label className="mb-2 block text-sm font-medium text-gray-300">URL</label>
              <input
                type="url"
                value={url}
                onChange={(event) => setUrl(event.target.value)}
                placeholder="https://example.com"
                className="w-full rounded-xl border border-gray-700 bg-gray-900 px-4 py-3 text-sm text-gray-100 placeholder-gray-500 focus:border-indigo-500 focus:outline-none"
              />
            </div>

            <div className="md:col-span-2">
              <label className="mb-2 block text-sm font-medium text-gray-300">描述</label>
              <textarea
                value={description}
                onChange={(event) => setDescription(event.target.value)}
                rows={4}
                placeholder="说明该工具服务的用途、覆盖场景和主要能力"
                className="w-full rounded-xl border border-gray-700 bg-gray-900 px-4 py-3 text-sm text-gray-100 placeholder-gray-500 focus:border-indigo-500 focus:outline-none"
              />
            </div>

            <div className="md:col-span-2">
              <label className="mb-2 block text-sm font-medium text-gray-300">标签</label>
              <input
                type="text"
                value={tagsInput}
                onChange={(event) => setTagsInput(event.target.value)}
                placeholder="internal, automation, workflow"
                className="w-full rounded-xl border border-gray-700 bg-gray-900 px-4 py-3 text-sm text-gray-100 placeholder-gray-500 focus:border-indigo-500 focus:outline-none"
              />
              <p className="mt-2 text-xs text-gray-500">使用逗号分隔多个标签</p>
            </div>

            {providerType === "mcp" && (
              <div className="md:col-span-2">
                <label className="mb-2 block text-sm font-medium text-gray-300">Transport</label>
                <select
                  value={transport}
                  onChange={(event) => setTransport(event.target.value as MCPTransport)}
                  className="w-full rounded-xl border border-gray-700 bg-gray-900 px-4 py-3 text-sm text-gray-100 focus:border-indigo-500 focus:outline-none"
                >
                  <option value="streamable_http">streamable_http</option>
                  <option value="sse">sse</option>
                </select>
              </div>
            )}

            {providerType === "n8n" && (
              <>
                <div>
                  <label className="mb-2 block text-sm font-medium text-gray-300">HTTP Method</label>
                  <select
                    value={httpMethod}
                    onChange={(event) => setHttpMethod(event.target.value as N8NMethod)}
                    className="w-full rounded-xl border border-gray-700 bg-gray-900 px-4 py-3 text-sm text-gray-100 focus:border-indigo-500 focus:outline-none"
                  >
                    <option value="GET">GET</option>
                    <option value="POST">POST</option>
                    <option value="PUT">PUT</option>
                    <option value="DELETE">DELETE</option>
                  </select>
                </div>

                <div>
                  <label className="mb-2 block text-sm font-medium text-gray-300">Instance URL</label>
                  <input
                    type="url"
                    value={instanceUrl}
                    onChange={(event) => setInstanceUrl(event.target.value)}
                    placeholder="https://n8n.example.com"
                    className="w-full rounded-xl border border-gray-700 bg-gray-900 px-4 py-3 text-sm text-gray-100 placeholder-gray-500 focus:border-indigo-500 focus:outline-none"
                  />
                </div>

                <div className="md:col-span-2">
                  <label className="mb-2 block text-sm font-medium text-gray-300">API Key</label>
                  <input
                    type="password"
                    value={apiKey}
                    onChange={(event) => setApiKey(event.target.value)}
                    placeholder="可选，用于校验 workflow 状态"
                    className="w-full rounded-xl border border-gray-700 bg-gray-900 px-4 py-3 text-sm text-gray-100 placeholder-gray-500 focus:border-indigo-500 focus:outline-none"
                  />
                </div>
              </>
            )}

            {providerType === "dify" && (
              <div className="md:col-span-2">
                <label className="mb-2 block text-sm font-medium text-gray-300">App API Key</label>
                <input
                  type="password"
                  value={appApiKey}
                  onChange={(event) => setAppApiKey(event.target.value)}
                  placeholder="app-xxxxxxxx"
                  className="w-full rounded-xl border border-gray-700 bg-gray-900 px-4 py-3 text-sm text-gray-100 placeholder-gray-500 focus:border-indigo-500 focus:outline-none"
                />
              </div>
            )}
          </div>

          <div className="mt-6 flex flex-col gap-3 border-t border-gray-800 pt-6 sm:flex-row sm:items-center sm:justify-between">
            <p className="text-sm text-gray-500">
              提交后会自动尝试发现工具并更新健康状态。
            </p>
            <button
              type="submit"
              disabled={!isValid || submitting}
              className="inline-flex items-center justify-center gap-2 rounded-xl bg-indigo-600 px-5 py-3 text-sm font-medium text-white transition-colors hover:bg-indigo-500 disabled:cursor-not-allowed disabled:opacity-60"
            >
              <Send className="h-4 w-4" />
              <span>{submitting ? "注册中..." : "注册 Provider"}</span>
            </button>
          </div>
        </section>
      </form>
    </div>
  );
}
