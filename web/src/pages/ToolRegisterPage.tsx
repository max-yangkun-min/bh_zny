import { useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import {
  ArrowLeft,
  ArrowRight,
  CheckCircle2,
  Cpu,
  Globe,
  Send,
  Settings2,
  ShieldCheck,
  Tags,
  Upload,
} from "lucide-react";
import { createResource } from "../api/resourceClient";

type ProviderType = "mcp" | "http";
type MCPTransport = "streamable_http" | "sse";

const providerOptions: Array<{
  type: ProviderType;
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
    type: "http",
    label: "HTTP",
    description: "解析 OpenAPI 文档，将接口转换为工具",
    className: "border-green-500/30 bg-green-500/10 text-green-300",
    icon: Globe,
  },
];

const inputClass =
  "w-full rounded-xl border border-gray-700 bg-gray-900 px-4 py-3 text-sm text-gray-100 placeholder-gray-500 focus:border-indigo-500 focus:outline-none";

export default function ToolRegisterPage() {
  const navigate = useNavigate();
  const [step, setStep] = useState(1);

  // Step 1
  const [providerType, setProviderType] = useState<ProviderType>("mcp");

  // Step 2 — basic info
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [tagsInput, setTagsInput] = useState("");

  // Step 3 — connection config
  const [url, setUrl] = useState("");
  const [transport, setTransport] = useState<MCPTransport>("streamable_http");
  const [openapiFile, setOpenapiFile] = useState<File | null>(null);
  const [openapiContent, setOpenapiContent] = useState<string>("");
  const [timeout, setTimeout_] = useState(30);
  const [maxRetries, setMaxRetries] = useState(3);

  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const canGoStep2 = true; // provider type is always selected
  const canGoStep3 = name.trim() !== "";
  const canSubmit =
    providerType === "mcp"
      ? url.trim() !== ""
      : url.trim() !== "" || openapiContent !== "";

  async function handleFileUpload(file: File) {
    setOpenapiFile(file);
    const text = await file.text();
    setOpenapiContent(text);

    // Try to extract server URL from the spec
    try {
      let spec: Record<string, unknown>;
      try {
        spec = JSON.parse(text);
      } catch {
        // Could be YAML — we'll let the backend handle parsing,
        // but try a simple regex for server url
        const match = text.match(/servers:\s*\n\s*-\s*url:\s*(.+)/);
        if (match) {
          const extracted = match[1].trim().replace(/["']/g, "");
          if (extracted && !url.trim()) setUrl(extracted);
        }
        return;
      }
      const servers = spec.servers as Array<{ url?: string }> | undefined;
      if (Array.isArray(servers) && servers.length > 0) {
        // Prefer LAN address
        const lanPatterns = [/\/\/localhost[:/]/, /\/\/127\./, /\/\/10\./, /\/\/192\.168\./, /\/\/172\.(1[6-9]|2\d|3[01])\./];
        const urls = servers.map((s) => s.url?.trim().replace(/\/$/, "")).filter(Boolean) as string[];
        const lanUrl = urls.find((u) => lanPatterns.some((p) => p.test(u)));
        const bestUrl = lanUrl || urls[0];
        if (bestUrl && !url.trim()) setUrl(bestUrl);
      }
    } catch {
      // Ignore parse errors, backend will validate
    }
  }

  async function handleSubmit() {
    if (!canSubmit || submitting) return;
    setSubmitting(true);
    setError(null);

    try {
      const tagList = tagsInput
        .split(",")
        .map((t) => t.trim())
        .filter(Boolean);

      const config: Record<string, unknown> = {};
      if (url.trim()) config.url = url.trim();
      if (providerType === "mcp") {
        config.transport = transport;
      }
      if (timeout !== 30) config.timeout = timeout;
      if (maxRetries !== 3) config.max_retries = maxRetries;

      // If no URL but has openapi content, use a placeholder URL
      if (!url.trim() && openapiContent) {
        config.url = "http://localhost";
      }

      const resource = await createResource({
        type: "tool",
        subtype: providerType,
        name: name.trim(),
        description: description.trim(),
        tags: tagList,
        config,
      });

      // If openapi file was uploaded, send it via upload_spec action
      if (providerType === "http" && openapiContent) {
        const { executeAction } = await import("../api/resourceClient");
        await executeAction(resource.id, "upload_spec", {
          content: openapiContent,
        });
      }

      navigate(`/tools/${resource.id}`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "注册失败");
      setSubmitting(false);
    }
  }

  const steps = [
    { num: 1, label: "选择类型", icon: CheckCircle2 },
    { num: 2, label: "基本信息", icon: Tags },
    { num: 3, label: "连接配置", icon: Settings2 },
  ];

  return (
    <div className="mx-auto max-w-5xl space-y-6">
      <div className="flex items-center gap-2 text-sm text-gray-500">
        <Link
          to="/tools"
          className="inline-flex items-center gap-1 transition-colors hover:text-gray-200"
        >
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

      {/* Step indicator */}
      <div className="flex items-center justify-center gap-2">
        {steps.map((s, i) => {
          const Icon = s.icon;
          const active = step === s.num;
          const done = step > s.num;
          return (
            <div key={s.num} className="flex items-center gap-2">
              {i > 0 && (
                <div
                  className={`h-px w-12 ${done ? "bg-indigo-500" : "bg-gray-700"}`}
                />
              )}
              <button
                type="button"
                onClick={() => {
                  if (s.num <= step) setStep(s.num);
                }}
                className={`inline-flex items-center gap-2 rounded-full px-4 py-2 text-sm font-medium transition-colors ${
                  active
                    ? "bg-indigo-600 text-white"
                    : done
                      ? "bg-indigo-500/20 text-indigo-300"
                      : "bg-gray-800 text-gray-500"
                }`}
              >
                <Icon className="h-4 w-4" />
                <span>{s.label}</span>
              </button>
            </div>
          );
        })}
      </div>

      {error && (
        <div className="rounded-2xl border border-red-800 bg-red-950/40 px-5 py-4 text-sm text-red-200">
          {error}
        </div>
      )}

      {/* Step 1: Select provider type */}
      {step === 1 && (
        <section className="rounded-3xl border border-gray-800 bg-gray-900 p-6">
          <div className="mt-2 grid gap-4 md:grid-cols-2">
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
                      : "border-gray-800 bg-gray-950 text-gray-300 hover:border-gray-700"
                  }`}
                >
                  <div className="flex items-center gap-3">
                    <div
                      className={`flex h-11 w-11 items-center justify-center rounded-xl border ${selected ? "border-current/40 bg-black/10" : "border-gray-800 bg-gray-900"}`}
                    >
                      <Icon className="h-5 w-5" />
                    </div>
                    <div>
                      <p className="text-lg font-semibold">{option.label}</p>
                      <p
                        className={`mt-1 text-sm ${selected ? "text-current/80" : "text-gray-500"}`}
                      >
                        {option.description}
                      </p>
                    </div>
                  </div>
                </button>
              );
            })}
          </div>
          <div className="mt-6 flex justify-end">
            <button
              type="button"
              onClick={() => setStep(2)}
              className="inline-flex items-center gap-2 rounded-xl bg-indigo-600 px-5 py-2.5 text-sm font-medium text-white hover:bg-indigo-500"
            >
              <span>下一步</span>
              <ArrowRight className="h-4 w-4" />
            </button>
          </div>
        </section>
      )}

      {/* Step 2: Basic info */}
      {step === 2 && (
        <section className="rounded-3xl border border-gray-800 bg-gray-900 p-6">
          <div className="grid gap-5 md:grid-cols-2">
            <div>
              <label className="mb-2 block text-sm font-medium text-gray-300">
                名称 <span className="text-red-400">*</span>
              </label>
              <input
                type="text"
                value={name}
                onChange={(e) => setName(e.target.value)}
                placeholder="例如：Internal MCP Hub"
                className={inputClass}
              />
            </div>
            <div>
              <label className="mb-2 block text-sm font-medium text-gray-300">
                标签
              </label>
              <input
                type="text"
                value={tagsInput}
                onChange={(e) => setTagsInput(e.target.value)}
                placeholder="internal, automation"
                className={inputClass}
              />
              <p className="mt-1 text-xs text-gray-500">使用逗号分隔多个标签</p>
            </div>
            <div className="md:col-span-2">
              <label className="mb-2 block text-sm font-medium text-gray-300">
                描述
              </label>
              <textarea
                value={description}
                onChange={(e) => setDescription(e.target.value)}
                rows={3}
                placeholder="说明该工具服务的用途、覆盖场景和主要能力"
                className={inputClass}
              />
            </div>
          </div>
          <div className="mt-6 flex justify-between">
            <button
              type="button"
              onClick={() => setStep(1)}
              className="inline-flex items-center gap-2 rounded-xl border border-gray-700 bg-gray-950 px-4 py-2.5 text-sm text-gray-300 hover:bg-gray-900"
            >
              <ArrowLeft className="h-4 w-4" />
              <span>上一步</span>
            </button>
            <button
              type="button"
              onClick={() => setStep(3)}
              disabled={!canGoStep3}
              className="inline-flex items-center gap-2 rounded-xl bg-indigo-600 px-5 py-2.5 text-sm font-medium text-white hover:bg-indigo-500 disabled:cursor-not-allowed disabled:opacity-60"
            >
              <span>下一步</span>
              <ArrowRight className="h-4 w-4" />
            </button>
          </div>
        </section>
      )}

      {/* Step 3: Connection config */}
      {step === 3 && (
        <section className="rounded-3xl border border-gray-800 bg-gray-900 p-6 space-y-6">
          <div className="grid gap-5 md:grid-cols-2">
            {/* URL — required for MCP, optional for HTTP if uploading file */}
            <div className="md:col-span-2">
              <label className="mb-2 block text-sm font-medium text-gray-300">
                URL{" "}
                {providerType === "mcp" && (
                  <span className="text-red-400">*</span>
                )}
              </label>
              <input
                type="url"
                value={url}
                onChange={(e) => setUrl(e.target.value)}
                placeholder={
                  providerType === "mcp"
                    ? "https://mcp-server.example.com"
                    : "https://api.example.com（可选，若上传 OpenAPI 文件则无需填写）"
                }
                className={inputClass}
              />
            </div>

            {/* MCP: transport selection */}
            {providerType === "mcp" && (
              <div>
                <label className="mb-2 block text-sm font-medium text-gray-300">
                  Transport <span className="text-red-400">*</span>
                </label>
                <select
                  value={transport}
                  onChange={(e) =>
                    setTransport(e.target.value as MCPTransport)
                  }
                  className={inputClass}
                >
                  <option value="streamable_http">streamable_http</option>
                  <option value="sse">sse</option>
                </select>
              </div>
            )}

            {/* HTTP: upload OpenAPI file */}
            {providerType === "http" && (
              <div className="md:col-span-2">
                <label className="mb-2 block text-sm font-medium text-gray-300">
                  上传 OpenAPI 文件
                  {!url.trim() && (
                    <span className="text-red-400"> *</span>
                  )}
                </label>
                <div className="flex items-center gap-4">
                  <label className="inline-flex cursor-pointer items-center gap-2 rounded-xl border border-gray-700 bg-gray-950 px-4 py-2.5 text-sm text-gray-300 transition-colors hover:border-indigo-500 hover:text-white">
                    <Upload className="h-4 w-4" />
                    <span>选择文件</span>
                    <input
                      type="file"
                      accept=".json,.yaml,.yml"
                      className="hidden"
                      onChange={(e) => {
                        const file = e.target.files?.[0];
                        if (file) handleFileUpload(file);
                      }}
                    />
                  </label>
                  {openapiFile && (
                    <span className="text-sm text-gray-400">
                      {openapiFile.name} (
                      {(openapiFile.size / 1024).toFixed(1)} KB)
                    </span>
                  )}
                </div>
                <p className="mt-2 text-xs text-gray-500">
                  支持 JSON 或 YAML 格式的 OpenAPI 规范文件
                </p>
              </div>
            )}
          </div>

          {/* Optional config */}
          <div className="border-t border-gray-800 pt-5">
            <p className="mb-4 text-sm font-medium text-gray-400">
              可选参数
            </p>
            <div className="grid gap-5 md:grid-cols-2">
              <div>
                <label className="mb-2 block text-sm font-medium text-gray-300">
                  超时时间（秒）
                </label>
                <input
                  type="number"
                  value={timeout}
                  onChange={(e) => setTimeout_(Number(e.target.value) || 30)}
                  placeholder="30"
                  className={inputClass}
                />
              </div>
              <div>
                <label className="mb-2 block text-sm font-medium text-gray-300">
                  最大重试次数
                </label>
                <input
                  type="number"
                  value={maxRetries}
                  onChange={(e) => setMaxRetries(Number(e.target.value) || 3)}
                  placeholder="3"
                  className={inputClass}
                />
              </div>
            </div>
          </div>

          <div className="flex justify-between border-t border-gray-800 pt-5">
            <button
              type="button"
              onClick={() => setStep(2)}
              className="inline-flex items-center gap-2 rounded-xl border border-gray-700 bg-gray-950 px-4 py-2.5 text-sm text-gray-300 hover:bg-gray-900"
            >
              <ArrowLeft className="h-4 w-4" />
              <span>上一步</span>
            </button>
            <button
              type="button"
              onClick={handleSubmit}
              disabled={!canSubmit || submitting}
              className="inline-flex items-center gap-2 rounded-xl bg-indigo-600 px-5 py-2.5 text-sm font-medium text-white hover:bg-indigo-500 disabled:cursor-not-allowed disabled:opacity-60"
            >
              <Send className="h-4 w-4" />
              <span>{submitting ? "注册中..." : "注册 Provider"}</span>
            </button>
          </div>
        </section>
      )}
    </div>
  );
}
