import { useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import {
  Activity,
  ArrowLeft,
  ArrowRight,
  Check,
  ChevronLeft,
  Cpu,
  Globe,
  ListPlus,
  Plus,
  Send,
  Trash2,
  Upload,
} from "lucide-react";
import { createResource } from "../api/resourceClient";
import { StreamRequestSchemaFields, buildRequestSchema, type SchemaField } from "../components/StreamRequestSchemaFields";

type ProviderType = "http" | "http_set" | "http_stream" | "mcp";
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
    type: "http_set",
    label: "接口集",
    description: "没有 OpenAPI 文件也能用：逐个登记接口地址和参数，注册成一组可调用的接口。",
    icon: ListPlus,
  },
  {
    type: "http_stream",
    label: "流式接口",
    description: "登记一个持续输出内容的接口（SSE），智能体调用时输出会逐条实时展示。",
    icon: Activity,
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

// 接口集里单个接口的表单态。query 参数用「名称 | 说明 | 必填」逐行填，提交时解析。
type EndpointForm = {
  name: string;
  method: string;
  path: string;
  description: string;
  queryParams: string;
  bodyExample: string;
};

type HeaderField = { name: string; value: string };
const emptyHeaderField = (): HeaderField => ({ name: "", value: "" });

const emptyEndpoint = (): EndpointForm => ({
  name: "",
  method: "GET",
  path: "",
  description: "",
  queryParams: "",
  bodyExample: "",
});

function parseQueryParams(text: string): Array<{ name: string; description: string; required: boolean }> {
  return text
    .split("\n")
    .map((line) => line.trim())
    .filter(Boolean)
    .map((line) => {
      const [name = "", description = "", flag = ""] = line.split("|").map((s) => s.trim());
      return { name, description, required: flag.includes("必填") };
    })
    .filter((p) => p.name);
}

// 用户把整段 JSON 对象贴进「查询参数」框时，失焦自动转成「名称 | 说明」行；
// 转不了原样保留，后端还有参数名校验兜底。
function jsonToParamLines(text: string): string {
  const t = text.trim();
  if (!t.startsWith("{")) return text;
  try {
    const obj: unknown = JSON.parse(t);
    if (typeof obj !== "object" || obj === null || Array.isArray(obj)) return text;
    const entries = Object.entries(obj as Record<string, unknown>);
    // key 带行格式的分隔符（| 或换行）时放弃转换，交给后端校验拒掉，
    // 否则会静默劈出错误的参数名——正是本功能要消灭的问题
    if (entries.some(([k]) => /[|\r\n]/.test(k))) return text;
    return entries
      .map(([k, v]) => {
        // 说明里的 | 和换行会破坏行格式，规范化成全角逗号/空格
        const desc =
          typeof v === "string" ? v.replace(/[|\r\n]+/g, "，").replace(/\s+/g, " ").trim() : "";
        return desc ? `${k} | ${desc}` : k;
      })
      .join("\n");
  } catch {
    return text;
  }
}

// 请求体示例的即时校验提示；后端同样会拒，这里只是提前亮出来
function bodyExampleProblem(text: string): string | null {
  const t = text.trim();
  if (!t) return null;
  try {
    const v: unknown = JSON.parse(t);
    return typeof v === "object" && v !== null ? null : "需为 JSON 对象或数组";
  } catch {
    return "不是合法 JSON";
  }
}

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

  // Step 3 — 接口集
  const [endpoints, setEndpoints] = useState<EndpointForm[]>([emptyEndpoint()]);

  // Step 3 — 流式接口
  const [streamMethod, setStreamMethod] = useState("GET");
  const [streamDuration, setStreamDuration] = useState<"bounded" | "unbounded">("bounded");
  const [streamExpected, setStreamExpected] = useState(60);
  const [streamParse, setStreamParse] = useState("");
  const [streamChunkDesc, setStreamChunkDesc] = useState("");
  const [streamHeaders, setStreamHeaders] = useState("");
  const [streamHeaderMode, setStreamHeaderMode] = useState<"json" | "table">("json");
  const [streamHeaderFields, setStreamHeaderFields] = useState<HeaderField[]>([]);
  const [streamBody, setStreamBody] = useState("");
  const [streamBodyMode, setStreamBodyMode] = useState<"json" | "schema">("json");
  const [streamRequestFields, setStreamRequestFields] = useState<SchemaField[]>([]);
  const [streamParseEnabled, setStreamParseEnabled] = useState(false);

  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const canGoStep3 = name.trim() !== "";
  const canSubmit =
    providerType === "mcp"
      ? url.trim() !== ""
      : providerType === "http_set"
        ? url.trim() !== "" && endpoints.some((e) => e.path.trim().startsWith("/"))
        : providerType === "http_stream"
          ? url.trim() !== ""
          : url.trim() !== "" || openapiContent !== "";

  function patchEndpoint(index: number, patch: Partial<EndpointForm>) {
    setEndpoints((list) => list.map((e, i) => (i === index ? { ...e, ...patch } : e)));
  }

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
      if (providerType === "http" || providerType === "mcp") {
        if (timeout !== 30) config.timeout = timeout;
        if (maxRetries !== 3) config.max_retries = maxRetries;
      }

      if (providerType === "http_set") {
        // 后端据此生成 openapi_spec；提交的 subtype 仍是 http，下游链路完全复用
        config.endpoints = endpoints
          .filter((e) => e.path.trim())
          .map((e) => ({
            name: e.name.trim(),
            method: e.method,
            path: e.path.trim(),
            description: e.description.trim(),
            query_params: parseQueryParams(e.queryParams),
            // GET 的请求体框是隐藏的，残留草稿不提交，避免报一个页面上看不见的字段错
            body_example: e.method === "GET" ? "" : e.bodyExample.trim(),
          }));
      }

      if (providerType === "http_stream") {
        config.method = streamMethod;
        config.duration = streamDuration;
        if (streamDuration === "bounded") config.expected_seconds = streamExpected;
        if (streamParseEnabled && streamParse.trim()) config.parse = streamParse.trim();
        if (streamChunkDesc.trim()) config.chunk_desc = streamChunkDesc.trim();
        if (streamHeaderMode === "json" && streamHeaders.trim()) {
          try { config.headers = JSON.parse(streamHeaders); } catch { throw new Error("请求头不是合法 JSON"); }
        } else if (streamHeaderMode === "table") {
          const headers = Object.fromEntries(streamHeaderFields.filter((f) => f.name.trim()).map((f) => [f.name.trim(), f.value]));
          if (Object.keys(headers).length) config.headers = headers;
        }
        // 切回 GET 后残留的 body 不提交（GET+body 会被 curl 静默转成 POST）
        if (streamMethod === "POST" && streamBodyMode === "json" && streamBody.trim()) config.body = streamBody.trim();
        if (streamMethod === "POST" && streamBodyMode === "schema" && streamRequestFields.some((f) => f.name.trim())) config.request_schema = buildRequestSchema(streamRequestFields);
      }

      // If no URL but has openapi content, use a placeholder URL
      if (providerType === "http" && !url.trim() && openapiContent) {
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
        // 接口集提交为 http（openapi_spec 由后端从 endpoints 生成）
        subtype: providerType === "http_set" ? "http" : providerType,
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
            {/* URL — required for all except http-with-spec-file */}
            <div className="md:col-span-2">
              <label className="mb-2 block text-sm font-medium text-gray-300">
                {providerType === "http_set"
                  ? "服务地址（各接口路径的公共前缀）"
                  : providerType === "http_stream"
                    ? "接口完整地址"
                    : "URL"}{" "}
                {providerType !== "http" && <span className="text-red-400">*</span>}
              </label>
              <input
                type="url"
                value={url}
                onChange={(e) => setUrl(e.target.value)}
                placeholder={
                  providerType === "mcp"
                    ? "https://mcp-server.example.com"
                    : providerType === "http_set"
                      ? "https://api.example.com"
                      : providerType === "http_stream"
                        ? "https://api.example.com/events"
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

          {/* 接口集：逐个登记接口 */}
          {providerType === "http_set" && (
            <div className="space-y-4">
              {endpoints.map((ep, i) => (
                <div key={i} className="rounded-2xl border border-gray-800 bg-gray-950 p-4 space-y-3">
                  <div className="flex items-center justify-between">
                    <p className="text-sm font-medium text-gray-300">接口 {i + 1}</p>
                    {endpoints.length > 1 && (
                      <button
                        type="button"
                        onClick={() => setEndpoints((list) => list.filter((_, j) => j !== i))}
                        className="text-gray-500 hover:text-red-400"
                      >
                        <Trash2 className="h-4 w-4" />
                      </button>
                    )}
                  </div>
                  <div className="grid gap-3 md:grid-cols-[110px_1fr_1fr]">
                    <select
                      value={ep.method}
                      onChange={(e) => patchEndpoint(i, { method: e.target.value })}
                      className={inputClass}
                    >
                      {["GET", "POST", "PUT", "PATCH", "DELETE"].map((m) => (
                        <option key={m} value={m}>{m}</option>
                      ))}
                    </select>
                    <input
                      value={ep.path}
                      onChange={(e) => patchEndpoint(i, { path: e.target.value })}
                      placeholder="路径，如 /orders"
                      className={inputClass}
                    />
                    <input
                      value={ep.name}
                      onChange={(e) => patchEndpoint(i, { name: e.target.value })}
                      placeholder="接口名称，如 查询订单"
                      className={inputClass}
                    />
                  </div>
                  <textarea
                    value={ep.description}
                    onChange={(e) => patchEndpoint(i, { description: e.target.value })}
                    rows={2}
                    placeholder="接口功能说明：做什么、什么时候用、返回什么"
                    className={inputClass}
                  />
                  <textarea
                    value={ep.queryParams}
                    onChange={(e) => patchEndpoint(i, { queryParams: e.target.value })}
                    onBlur={(e) => {
                      const converted = jsonToParamLines(e.target.value);
                      if (converted !== e.target.value) patchEndpoint(i, { queryParams: converted });
                    }}
                    rows={2}
                    placeholder={"查询参数，每行一个：名称 | 说明 | 必填（选填）\n例如：status | 订单状态 | 必填"}
                    className={inputClass}
                  />
                  {ep.method !== "GET" && (
                    <div>
                      <textarea
                        value={ep.bodyExample}
                        onChange={(e) => patchEndpoint(i, { bodyExample: e.target.value })}
                        rows={3}
                        placeholder='请求体示例 JSON，如 {"sku": "A1", "count": 2}'
                        className={`${inputClass} font-mono text-xs`}
                      />
                      {bodyExampleProblem(ep.bodyExample) && (
                        <p className="mt-1 text-xs text-red-400">
                          请求体示例{bodyExampleProblem(ep.bodyExample)}
                        </p>
                      )}
                    </div>
                  )}
                </div>
              ))}
              <button
                type="button"
                onClick={() => setEndpoints((list) => [...list, emptyEndpoint()])}
                className="inline-flex items-center gap-2 rounded-xl border border-dashed border-gray-700 px-4 py-2.5 text-sm text-gray-400 hover:border-blue-500 hover:text-blue-300"
              >
                <Plus className="h-4 w-4" />
                <span>再加一个接口</span>
              </button>
            </div>
          )}

          {/* 流式接口配置 */}
          {providerType === "http_stream" && (
            <div className="grid gap-5 md:grid-cols-2">
              <div>
                <label className="mb-2 block text-sm font-medium text-gray-300">请求方式</label>
                <select
                  value={streamMethod}
                  onChange={(e) => setStreamMethod(e.target.value)}
                  className={inputClass}
                >
                  <option value="GET">GET</option>
                  <option value="POST">POST</option>
                </select>
              </div>
              <div>
                <label className="mb-2 block text-sm font-medium text-gray-300">输出时长</label>
                <div className="flex gap-2">
                  <select
                    value={streamDuration}
                    onChange={(e) => setStreamDuration(e.target.value as "bounded" | "unbounded")}
                    className={inputClass}
                  >
                    <option value="bounded">一段时间后自动结束</option>
                    <option value="unbounded">持续输出不结束</option>
                  </select>
                  {streamDuration === "bounded" && (
                    <input
                      type="number"
                      value={streamExpected}
                      onChange={(e) => setStreamExpected(Number(e.target.value) || 60)}
                      className={`${inputClass} w-28`}
                      title="预计运行秒数"
                    />
                  )}
                </div>
                {streamDuration === "bounded" && (
                  <p className="mt-1 text-xs text-gray-500">预计运行秒数，用于生成超时建议</p>
                )}
              </div>
              <div className="md:col-span-2">
                <div className="mb-3 flex border-b border-gray-800"><button type="button" onClick={() => setStreamHeaderMode("json")} className={`border-b-2 px-4 py-2 text-sm ${streamHeaderMode === "json" ? "border-blue-400 text-blue-300" : "border-transparent text-gray-500"}`}>请求头 JSON</button><button type="button" onClick={() => setStreamHeaderMode("table")} className={`border-b-2 px-4 py-2 text-sm ${streamHeaderMode === "table" ? "border-blue-400 text-blue-300" : "border-transparent text-gray-500"}`}>请求头表格</button></div>
                {streamHeaderMode === "json" ? <textarea value={streamHeaders} onChange={(e) => setStreamHeaders(e.target.value)} rows={4} placeholder='{"Authorization": "Bearer xxx"}' className={`${inputClass} font-mono text-xs`} /> : <div className="space-y-2 rounded-xl border border-gray-800 bg-gray-950 p-4">{streamHeaderFields.map((field, i) => <div key={i} className="flex gap-2"><input value={field.name} onChange={(e) => setStreamHeaderFields((x) => x.map((f, j) => j === i ? { ...f, name: e.target.value } : f))} placeholder="请求头名称" className={inputClass} /><input value={field.value} onChange={(e) => setStreamHeaderFields((x) => x.map((f, j) => j === i ? { ...f, value: e.target.value } : f))} placeholder="请求头值" className={inputClass} /><button type="button" onClick={() => setStreamHeaderFields((x) => x.filter((_, j) => j !== i))} className="px-2 text-gray-500 hover:text-red-300">×</button></div>)}<button type="button" onClick={() => setStreamHeaderFields((x) => [...x, emptyHeaderField()])} className="text-xs text-blue-300">+ 添加请求头</button></div>}
              </div>
              {streamMethod === "POST" && (
                <div className="md:col-span-2">
                  <div className="mb-3 flex border-b border-gray-800">
                    {[{ value: "json", label: "请求体 JSON" }, { value: "schema", label: "请求体 Schema 字段" }].map((tab) => (
                      <button key={tab.value} type="button" onClick={() => setStreamBodyMode(tab.value as "json" | "schema")} className={`border-b-2 px-4 py-2 text-sm ${streamBodyMode === tab.value ? "border-blue-400 text-blue-300" : "border-transparent text-gray-500 hover:text-gray-300"}`}>{tab.label}</button>
                    ))}
                  </div>
                  {streamBodyMode === "json" ? <textarea value={streamBody} onChange={(e) => setStreamBody(e.target.value)} rows={5} placeholder='{"query": "..."}' className={`${inputClass} font-mono text-xs`} /> : <div className="rounded-xl border border-gray-800 bg-gray-950 p-4">
                    <StreamRequestSchemaFields fields={streamRequestFields} setFields={setStreamRequestFields} />
                  </div>}
                </div>
              )}
              <div className="md:col-span-2">
                <label className="flex cursor-pointer items-center gap-3 text-sm font-medium text-gray-300"><button type="button" role="switch" aria-checked={streamParseEnabled} onClick={() => setStreamParseEnabled((v) => !v)} className={`relative h-5 w-9 rounded-full transition-colors ${streamParseEnabled ? "bg-blue-500" : "bg-gray-700"}`}><span className={`absolute top-0.5 h-4 w-4 rounded-full bg-white transition-transform ${streamParseEnabled ? "translate-x-4" : "translate-x-0.5"}`} /></button>逐条解析表达式（可选，jq 语法）</label>
                {streamParseEnabled && <><input value={streamParse} onChange={(e) => setStreamParse(e.target.value)} placeholder=".delta.text" className={`${inputClass} mt-3 font-mono`} /><p className="mt-1 text-xs text-gray-500">填写后每条输出会先经过该表达式提取，只把有用的部分展示出来；留空则原样展示</p></>}
              </div>
              <div className="md:col-span-2">
                <label className="mb-2 block text-sm font-medium text-gray-300">输出内容说明</label>
                <textarea
                  value={streamChunkDesc}
                  onChange={(e) => setStreamChunkDesc(e.target.value)}
                  rows={2}
                  placeholder="说明每条输出是什么，例如：每条是一段 AI 生成的增量文本"
                  className={inputClass}
                />
              </div>
            </div>
          )}

          {/* Optional config */}
          {(providerType === "http" || providerType === "mcp") && (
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
          )}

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
