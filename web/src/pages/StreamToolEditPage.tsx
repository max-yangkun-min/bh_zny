import { useEffect, useState } from "react";
import { ArrowLeft, Save, Trash2 } from "lucide-react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { fetchResource, updateResource } from "../api/resourceClient";
import type { ResourceDetail } from "../api/resourceTypes";
import { StreamRequestSchemaFields, buildRequestSchema, type SchemaField } from "../components/StreamRequestSchemaFields";

type HeaderField = { name: string; value: string };

const inputClass = "w-full rounded-xl border border-gray-700 bg-gray-900 px-4 py-3 text-sm text-gray-100 placeholder-gray-500 focus:border-blue-500 focus:outline-none";
const emptyHeaderField = (): HeaderField => ({ name: "", value: "" });

function displayValue(value: unknown): string {
  return typeof value === "string" ? value : JSON.stringify(value ?? "");
}

function schemaFields(schema: unknown): SchemaField[] {
  if (!schema || typeof schema !== "object") return [];
  const value = schema as { properties?: Record<string, Record<string, unknown>>; required?: string[] };
  const toField = (name: string, spec: Record<string, unknown>, required: string[]): SchemaField => {
    const type = (["string", "integer", "float", "dict", "list"].includes(String(spec.type)) ? spec.type : "string") as SchemaField["type"];
    let children: SchemaField[] = [];
    if (type === "dict") {
      const properties = spec.properties && typeof spec.properties === "object" ? spec.properties as Record<string, Record<string, unknown>> : {};
      const childRequired = Array.isArray(spec.required) ? spec.required.filter((item): item is string => typeof item === "string") : [];
      children = Object.entries(properties).map(([childName, childSpec]) => toField(childName, childSpec, childRequired));
    } else if (type === "list" && spec.items && typeof spec.items === "object") {
      const item = spec.items as Record<string, unknown>;
      if (item.type === "dict" && item.properties && typeof item.properties === "object") {
        const itemRequired = Array.isArray(item.required) ? item.required.filter((entry): entry is string => typeof entry === "string") : [];
        children = Object.entries(item.properties as Record<string, Record<string, unknown>>).map(([childName, childSpec]) => toField(childName, childSpec, itemRequired));
      } else children = [toField("", item, [])];
    }
    return { name, description: String(spec.description ?? ""), type, fixed: spec.const === undefined ? "" : displayValue(spec.const), defaultValue: spec.default === undefined ? "" : displayValue(spec.default), required: required.includes(name), children };
  };
  return Object.entries(value.properties ?? {}).map(([name, spec]) => toField(name, spec, value.required ?? []));
}

export default function StreamToolEditPage() {
  const { id } = useParams<{ id: string }>();
  const navigate = useNavigate();
  const [resource, setResource] = useState<ResourceDetail | null>(null);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [tags, setTags] = useState("");
  const [url, setUrl] = useState("");
  const [method, setMethod] = useState("GET");
  const [duration, setDuration] = useState<"bounded" | "unbounded">("bounded");
  const [expected, setExpected] = useState(60);
  const [headerMode, setHeaderMode] = useState<"json" | "table">("json");
  const [headersJson, setHeadersJson] = useState("");
  const [headerFields, setHeaderFields] = useState<HeaderField[]>([]);
  const [bodyMode, setBodyMode] = useState<"json" | "schema">("json");
  const [bodyJson, setBodyJson] = useState("");
  const [requestFields, setRequestFields] = useState<SchemaField[]>([]);
  const [parseEnabled, setParseEnabled] = useState(false);
  const [parse, setParse] = useState("");
  const [chunkDesc, setChunkDesc] = useState("");

  useEffect(() => {
    let cancelled = false;
    async function load() {
      const resourceId = Number(id);
      if (!id || Number.isNaN(resourceId)) { setError("无效的工具 ID"); setLoading(false); return; }
      try {
        const item = await fetchResource(resourceId, { reveal: true });
        if (item.subtype !== "http_stream") throw new Error("该页面仅用于编辑流式工具");
        if (cancelled) return;
        const config = item.config ?? {};
        setResource(item);
        setName(item.name);
        setDescription(item.description);
        setTags(item.tags.join(", "));
        setUrl(String(config.url ?? ""));
        setMethod(String(config.method ?? "GET").toUpperCase());
        setDuration(config.duration === "unbounded" ? "unbounded" : "bounded");
        setExpected(Number(config.expected_seconds) || 60);
        const headers = config.headers && typeof config.headers === "object" && !Array.isArray(config.headers) ? config.headers as Record<string, unknown> : {};
        setHeadersJson(Object.keys(headers).length ? JSON.stringify(headers, null, 2) : "");
        setHeaderFields(Object.entries(headers).map(([key, value]) => ({ name: key, value: String(value ?? "") })));
        if (config.request_schema) { setBodyMode("schema"); setRequestFields(schemaFields(config.request_schema)); }
        else { setBodyMode("json"); setBodyJson(config.body === undefined ? "" : JSON.stringify(config.body, null, 2)); }
        setParseEnabled(Boolean(config.parse));
        setParse(String(config.parse ?? ""));
        setChunkDesc(String(config.chunk_desc ?? ""));
      } catch (err) {
        if (!cancelled) setError(err instanceof Error ? err.message : "加载失败");
      } finally { if (!cancelled) setLoading(false); }
    }
    void load();
    return () => { cancelled = true; };
  }, [id]);

  async function save() {
    if (!resource || saving) return;
    if (!name.trim() || !url.trim()) { setError("名称和接口地址不能为空"); return; }
    setSaving(true);
    setError(null);
    try {
      const config: Record<string, unknown> = { ...resource.config, url: url.trim(), method, duration };
      if (duration === "bounded") config.expected_seconds = expected;
      else delete config.expected_seconds;
      if (headerMode === "json") {
        if (headersJson.trim()) {
          const parsed = JSON.parse(headersJson);
          if (!parsed || Array.isArray(parsed) || typeof parsed !== "object") throw new Error("请求头 JSON 顶层必须是对象");
          config.headers = parsed;
        } else delete config.headers;
      } else {
        const value = Object.fromEntries(headerFields.filter((field) => field.name.trim()).map((field) => [field.name.trim(), field.value]));
        if (Object.keys(value).length) config.headers = value; else delete config.headers;
      }
      if (method === "POST" && bodyMode === "json") {
        delete config.request_schema;
        if (bodyJson.trim()) config.body = JSON.parse(bodyJson); else delete config.body;
      } else if (method === "POST") {
        delete config.body;
        config.request_schema = buildRequestSchema(requestFields);
      } else {
        delete config.body;
        delete config.request_schema;
      }
      if (parseEnabled && parse.trim()) config.parse = parse.trim(); else delete config.parse;
      if (chunkDesc.trim()) config.chunk_desc = chunkDesc.trim(); else delete config.chunk_desc;
      await updateResource(resource.id, {
        name: name.trim(), description: description.trim(),
        tags: tags.split(",").map((tag) => tag.trim()).filter(Boolean), config,
      });
      navigate(`/tools/${resource.id}`, { state: { saved: true } });
    } catch (err) {
      setError(err instanceof SyntaxError ? "请求头或请求体不是合法 JSON" : err instanceof Error ? err.message : "保存失败");
    } finally { setSaving(false); }
  }

  if (loading) return <div className="h-40 animate-pulse rounded-2xl bg-gray-900" />;
  if (!resource) return <div className="rounded-2xl border border-red-800 bg-red-950/40 p-6 text-red-200">{error ?? "工具不存在"}</div>;

  return <div className="space-y-6">
    <Link to={`/tools/${resource.id}`} className="inline-flex items-center gap-1 text-sm text-gray-500 hover:text-gray-300"><ArrowLeft className="h-4 w-4" />返回工具详情</Link>
    <div><h1 className="text-2xl font-bold text-gray-50">编辑流式工具</h1><p className="mt-1 text-sm text-gray-500">通过可视化表单修改基本信息和连接配置</p></div>
    {error && <div className="rounded-xl border border-red-800 bg-red-950/40 px-4 py-3 text-sm text-red-200">{error}</div>}

    <section className="space-y-5 rounded-2xl border border-gray-800 bg-gray-900/70 p-6">
      <h2 className="text-lg font-semibold text-gray-100">基本信息</h2>
      <div className="grid gap-5 md:grid-cols-2"><label className="text-sm text-gray-300">工具名称<input value={name} onChange={(e) => setName(e.target.value)} className={`${inputClass} mt-2`} /></label><label className="text-sm text-gray-300">标签（逗号分隔）<input value={tags} onChange={(e) => setTags(e.target.value)} className={`${inputClass} mt-2`} /></label></div>
      <label className="block text-sm text-gray-300">描述<textarea value={description} onChange={(e) => setDescription(e.target.value)} rows={3} className={`${inputClass} mt-2`} /></label>
    </section>

    <section className="space-y-5 rounded-2xl border border-gray-800 bg-gray-900/70 p-6">
      <h2 className="text-lg font-semibold text-gray-100">连接配置</h2>
      <label className="block text-sm text-gray-300">接口地址<input value={url} onChange={(e) => setUrl(e.target.value)} className={`${inputClass} mt-2 font-mono`} /></label>
      <div className="grid gap-5 md:grid-cols-2"><label className="text-sm text-gray-300">请求方式<select value={method} onChange={(e) => setMethod(e.target.value)} className={`${inputClass} mt-2`}><option>GET</option><option>POST</option></select></label><label className="text-sm text-gray-300">输出时长<div className="mt-2 flex gap-2"><select value={duration} onChange={(e) => setDuration(e.target.value as "bounded" | "unbounded")} className={inputClass}><option value="bounded">一段时间后自动结束</option><option value="unbounded">持续输出不结束</option></select>{duration === "bounded" && <input type="number" value={expected} onChange={(e) => setExpected(Number(e.target.value) || 60)} className={`${inputClass} w-28`} title="预计运行秒数" />}</div></label></div>

      <div><div className="mb-3 flex border-b border-gray-800"><button type="button" onClick={() => setHeaderMode("json")} className={`border-b-2 px-4 py-2 text-sm ${headerMode === "json" ? "border-blue-400 text-blue-300" : "border-transparent text-gray-500"}`}>请求头 JSON</button><button type="button" onClick={() => setHeaderMode("table")} className={`border-b-2 px-4 py-2 text-sm ${headerMode === "table" ? "border-blue-400 text-blue-300" : "border-transparent text-gray-500"}`}>请求头表格</button></div>{headerMode === "json" ? <textarea value={headersJson} onChange={(e) => setHeadersJson(e.target.value)} rows={4} placeholder='{"Authorization": "Bearer xxx"}' className={`${inputClass} font-mono text-xs`} /> : <div className="space-y-2 rounded-xl border border-gray-800 bg-gray-950 p-4">{headerFields.map((field, i) => <div key={i} className="flex gap-2"><input value={field.name} onChange={(e) => setHeaderFields((list) => list.map((item, j) => j === i ? { ...item, name: e.target.value } : item))} placeholder="请求头名称" className={inputClass} /><input value={field.value} onChange={(e) => setHeaderFields((list) => list.map((item, j) => j === i ? { ...item, value: e.target.value } : item))} placeholder="请求头值" className={inputClass} /><button type="button" onClick={() => setHeaderFields((list) => list.filter((_, j) => j !== i))} className="px-2 text-gray-500 hover:text-red-300"><Trash2 className="h-4 w-4" /></button></div>)}<button type="button" onClick={() => setHeaderFields((list) => [...list, emptyHeaderField()])} className="text-xs text-blue-300">+ 添加请求头</button></div>}</div>

      {method === "POST" && <div><div className="mb-3 flex border-b border-gray-800"><button type="button" onClick={() => setBodyMode("json")} className={`border-b-2 px-4 py-2 text-sm ${bodyMode === "json" ? "border-blue-400 text-blue-300" : "border-transparent text-gray-500"}`}>请求体 JSON</button><button type="button" onClick={() => setBodyMode("schema")} className={`border-b-2 px-4 py-2 text-sm ${bodyMode === "schema" ? "border-blue-400 text-blue-300" : "border-transparent text-gray-500"}`}>请求体 Schema 字段</button></div>{bodyMode === "json" ? <textarea value={bodyJson} onChange={(e) => setBodyJson(e.target.value)} rows={5} className={`${inputClass} font-mono text-xs`} /> : <StreamRequestSchemaFields fields={requestFields} setFields={setRequestFields} />}</div>}

      <div><label className="flex cursor-pointer items-center gap-3 text-sm font-medium text-gray-300"><button type="button" role="switch" aria-checked={parseEnabled} onClick={() => setParseEnabled((value) => !value)} className={`relative h-5 w-9 rounded-full ${parseEnabled ? "bg-blue-500" : "bg-gray-700"}`}><span className={`absolute top-0.5 h-4 w-4 rounded-full bg-white transition-transform ${parseEnabled ? "translate-x-4" : "translate-x-0.5"}`} /></button>逐条解析表达式（可选，jq 语法）</label>{parseEnabled && <input value={parse} onChange={(e) => setParse(e.target.value)} placeholder=".delta.text" className={`${inputClass} mt-3 font-mono`} />}</div>
      <label className="block text-sm text-gray-300">输出内容说明<textarea value={chunkDesc} onChange={(e) => setChunkDesc(e.target.value)} rows={2} className={`${inputClass} mt-2`} /></label>
    </section>

    <div className="flex justify-end gap-3"><Link to={`/tools/${resource.id}`} className="rounded-xl border border-gray-700 px-5 py-3 text-sm text-gray-300 hover:bg-gray-800">取消</Link><button type="button" onClick={save} disabled={saving} className="inline-flex items-center gap-2 rounded-xl bg-blue-600 px-5 py-3 text-sm font-medium text-white hover:bg-blue-500 disabled:opacity-60"><Save className="h-4 w-4" />{saving ? "保存中..." : "保存修改"}</button></div>
  </div>;
}
