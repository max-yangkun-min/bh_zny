import { useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import {
  ArrowLeft,
  ArrowRight,
  Check,
  ChevronLeft,
  Cpu,
  Globe,
  Send,
  Upload,
} from "lucide-react";
import { createResource } from "../api/resourceClient";

type ProviderType = "mcp" | "http";
type MCPTransport = "streamable_http" | "sse";

// 顺序对齐 .pen：HTTP / OpenAPI 在前、默认选中；MCP 在后。
const providerOptions: Array<{
  type: ProviderType;
  label: string;
  description: string;
  icon: typeof Cpu;
}> = [
  {
    type: "http",
    label: "HTTP / OpenAPI",
    description: "通过 OpenAPI 描述，把 HTTP 接口注册为可调用工具。",
    icon: Globe,
  },
  {
    type: "mcp",
    label: "MCP Tool Provider",
    description: "连接 MCP Server，自动发现其提供的工具集。",
    icon: Cpu,
  },
];

const inputClass =
  "w-full rounded-xl border border-gray-700 bg-gray-900 px-4 py-3 text-sm text-gray-100 placeholder-gray-500 focus:border-blue-500 focus:outline-none";

export default function ToolRegisterPage() {
  const navigate = useNavigate();
  const [step, setStep] = useState(1);

  // Step 1
  const [providerType, setProviderType] = useState<ProviderType>("http");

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

      // Embed any uploaded OpenAPI spec directly into the resource config so
      // it travels with the resource — the registry no longer stores spec
      // caches separately.
      if (providerType === "http" && openapiContent) {
        config.openapi_spec = openapiContent;
      }

      const resource = await createResource({
        type: "tool",
        subtype: providerType,
        name: name.trim(),
        description: description.trim(),
        tags: tagList,
        config,
      });

      navigate(`/tools/${resource.id}`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "注册失败");
      setSubmitting(false);
    }
  }

  const steps = [
    { num: 1, label: "选择类型" },
    { num: 2, label: "基本信息" },
    { num: 3, label: "连接配置" },
  ];

  return (
    <div className="max-w-5xl space-y-6">
      <Link
        to="/tools"
        className="inline-flex items-center gap-1 text-sm text-gray-500 transition-colors hover:text-gray-300"
      >
        <ChevronLeft className="h-4 w-4" />
        <span>工具</span>
      </Link>

      <div>
        <h1 className="text-2xl font-bold text-gray-50">新建工具</h1>
        <p className="mt-1 text-sm text-gray-400">
          通过向导把 HTTP 接口或 MCP 服务注册为工具。
        </p>
      </div>

      {/* Step indicator — 数字圆点，对齐 .pen */}
      <div className="flex items-center gap-3">
        {steps.map((s, i) => {
          const active = step === s.num;
          const done = step > s.num;
          return (
            <div key={s.num} className="flex items-center gap-3">
              {i > 0 && (
                <div
                  className={`h-px w-10 ${done ? "bg-blue-500" : "bg-gray-700"}`}
                />
              )}
              <button
                type="button"
                onClick={() => {
                  if (s.num <= step) setStep(s.num);
                }}
                className="inline-flex items-center gap-2"
              >
                <span
                  className={`flex h-7 w-7 items-center justify-center rounded-full text-sm font-semibold transition-colors ${
                    active
                      ? "bg-blue-600 text-white"
                      : done
                        ? "bg-blue-500/20 text-blue-300"
                        : "bg-gray-800 text-gray-500"
                  }`}
                >
                  {s.num}
                </span>
                <span
                  className={`text-sm font-medium ${
                    active ? "text-gray-100" : done ? "text-blue-300" : "text-gray-500"
                  }`}
                >
                  {s.label}
                </span>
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
        <>
          <section className="rounded-2xl border border-gray-800 bg-gray-900 p-6">
            <p className="mb-4 text-sm font-medium text-gray-200">工具类型</p>
            <div className="grid gap-4 md:grid-cols-2">
              {providerOptions.map((option) => {
                const Icon = option.icon;
                const selected = option.type === providerType;
                return (
                  <button
                    key={option.type}
                    type="button"
                    onClick={() => setProviderType(option.type)}
                    className={`relative rounded-2xl border p-5 text-left transition-colors ${
                      selected
                        ? "border-blue-500 bg-blue-500/10"
                        : "border-gray-800 bg-gray-950 hover:border-gray-700"
                    }`}
                  >
                    {selected && (
                      <Check className="absolute right-4 top-4 h-5 w-5 text-blue-400" />
                    )}
                    <div className="flex items-center gap-3">
                      <div
                        className={`flex h-11 w-11 items-center justify-center rounded-xl ${selected ? "bg-blue-500/20 text-blue-300" : "bg-gray-900 text-gray-400"}`}
                      >
                        <Icon className="h-5 w-5" />
                      </div>
                      <div className="min-w-0 pr-6">
                        <p className="text-base font-semibold text-gray-50">{option.label}</p>
                        <p className="mt-1 text-sm text-gray-400">{option.description}</p>
                      </div>
                    </div>
                  </button>
                );
              })}
            </div>
          </section>
          <div className="flex justify-end">
            <button
              type="button"
              onClick={() => setStep(2)}
              className="inline-flex items-center gap-2 rounded-lg bg-blue-600 px-5 py-2.5 text-sm font-medium text-white hover:bg-blue-700"
            >
              <span>下一步</span>
              <ArrowRight className="h-4 w-4" />
            </button>
          </div>
        </>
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
              className="inline-flex items-center gap-2 rounded-xl bg-blue-600 px-5 py-2.5 text-sm font-medium text-white hover:bg-blue-500 disabled:cursor-not-allowed disabled:opacity-60"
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
                  <label className="inline-flex cursor-pointer items-center gap-2 rounded-xl border border-gray-700 bg-gray-950 px-4 py-2.5 text-sm text-gray-300 transition-colors hover:border-blue-500 hover:text-white">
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
              className="inline-flex items-center gap-2 rounded-xl bg-blue-600 px-5 py-2.5 text-sm font-medium text-white hover:bg-blue-500 disabled:cursor-not-allowed disabled:opacity-60"
            >
              <Send className="h-4 w-4" />
              <span>{submitting ? "注册中..." : "完成注册"}</span>
            </button>
          </div>
        </section>
      )}
    </div>
  );
}
