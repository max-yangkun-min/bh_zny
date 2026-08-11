import { useState } from "react";
import { discoverResourceTools, invokeResourceTool } from "../api/resourceClient";
import type { DiscoveredTool } from "../api/resourceTypes";

// http/mcp 工具的「深度交互」面板：发现工具 → 选一个 → 填参 → 试调用看返回。
// subtype 决定填参表单：http=method/path/query/body/headers，mcp=args(JSON)。
export function ResourceToolPanel({ id, subtype }: { id: number; subtype: string }) {
  const [tools, setTools] = useState<DiscoveredTool[] | null>(null);
  const [discovering, setDiscovering] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [selected, setSelected] = useState<DiscoveredTool | null>(null);

  // 试调用输入（按 subtype 用其中一部分）
  const [path, setPath] = useState("");
  const [method, setMethod] = useState("GET");
  const [query, setQuery] = useState("");
  const [body, setBody] = useState("");
  const [headers, setHeaders] = useState("");
  const [args, setArgs] = useState("");

  const [invoking, setInvoking] = useState(false);
  const [result, setResult] = useState<unknown>(null);

  async function discover() {
    setDiscovering(true);
    setError(null);
    setTools(null);
    setSelected(null);
    setResult(null);
    try {
      setTools(await discoverResourceTools(id));
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setDiscovering(false);
    }
  }

  function select(t: DiscoveredTool) {
    setSelected(t);
    setResult(null);
    setError(null);
    if (subtype === "http" || subtype === "http_stream") {
      setMethod((t.method || "GET").toUpperCase());
      setPath(t.path || "/");
      setQuery("");
      setBody("");
      setHeaders("");
    } else {
      setArgs("{}");
    }
  }

  // 解析一个可空 JSON 文本框，空=undefined，非法=抛错。
  function parseJson(label: string, text: string): unknown {
    if (!text.trim()) return undefined;
    try {
      return JSON.parse(text);
    } catch {
      throw new Error(`${label} 不是合法 JSON`);
    }
  }

  async function invoke() {
    if (!selected) return;
    setInvoking(true);
    setError(null);
    setResult(null);
    try {
      const call =
        subtype === "http"
          ? {
              method,
              path,
              query: parseJson("Query", query),
              body: parseJson("Body", body),
              headers: parseJson("Headers", headers),
            }
          : subtype === "http_stream"
            ? {
                // 流式：url/method 固定用资源配置，只允许覆盖 body/headers
                body: parseJson("Body", body),
                headers: parseJson("Headers", headers),
              }
            : { name: selected.name, args: parseJson("Args", args) ?? {} };
      setResult(await invokeResourceTool(id, call));
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setInvoking(false);
    }
  }

  return (
    <section className="rounded-3xl border border-gray-800 bg-gray-900 p-6">
      <div className="flex items-center justify-between">
        <h2 className="text-lg font-semibold text-gray-100">工具调试</h2>
        <button
          type="button"
          onClick={discover}
          disabled={discovering}
          className="rounded-xl border border-blue-500/30 bg-blue-500/10 px-4 py-2 text-sm font-medium text-blue-300 hover:bg-blue-500/20 disabled:opacity-50"
        >
          {discovering ? "发现中…" : tools ? "重新发现" : "发现工具"}
        </button>
      </div>

      {error && (
        <p className="mt-4 rounded-xl border border-red-800 bg-red-950/40 px-4 py-2 text-sm text-red-200">
          {error}
        </p>
      )}

      {tools && tools.length === 0 && (
        <p className="mt-4 text-sm text-gray-500">未发现可用工具</p>
      )}

      {tools && tools.length > 0 && (
        <div className="mt-4 grid gap-4 lg:h-[32rem] lg:grid-cols-[280px_1fr]">
          {/* 工具列表 */}
          <ul className="max-h-96 space-y-1 overflow-auto rounded-xl border border-gray-800 bg-gray-950 p-2 lg:h-full lg:max-h-none">
            {tools.map((t) => (
              <li key={`${t.method ?? ""}:${t.path ?? t.name}`}>
                <button
                  type="button"
                  onClick={() => select(t)}
                  className={`w-full rounded-lg px-3 py-2 text-left text-sm ${
                    selected === t ? "bg-blue-500/20 text-blue-200" : "text-gray-300 hover:bg-gray-800"
                  }`}
                >
                  <div className="flex items-center gap-2">
                    {t.method && (
                      <span className="shrink-0 rounded bg-gray-800 px-1.5 py-0.5 text-xs text-gray-400">
                        {t.method}
                      </span>
                    )}
                    <span className="truncate font-medium">{t.path || t.name}</span>
                  </div>
                  {t.summary && <p className="mt-0.5 truncate text-xs text-gray-500">{t.summary}</p>}
                </button>
              </li>
            ))}
          </ul>

          {/* 试调用 */}
          <div className="flex flex-col lg:h-full lg:min-h-0">
            {!selected ? (
              <p className="text-sm text-gray-500">从左侧选一个工具试调用</p>
            ) : (
              <div className="flex flex-1 flex-col gap-3 lg:min-h-0">
                {subtype === "http_stream" ? (
                  <>
                    <p className="text-sm text-gray-300">
                      <span className="mr-2 rounded bg-gray-800 px-1.5 py-0.5 text-xs text-gray-400">{method}</span>
                      <span className="break-all font-mono text-xs">{path}</span>
                    </p>
                    <p className="text-xs text-gray-500">
                      预览最多读取 20 行 / 10 秒后自动断开；每行带相对到达时间（毫秒），可确认是否真在流式推送。
                    </p>
                    {selected.request_schema != null && <pre className="max-h-32 overflow-auto whitespace-pre-wrap rounded-lg border border-gray-800 bg-gray-950 p-2 text-xs text-gray-500">{JSON.stringify(selected.request_schema, null, 2)}</pre>}
                    <textarea
                      value={body}
                      onChange={(e) => setBody(e.target.value)}
                      rows={3}
                      placeholder="请求体 JSON（可选，覆盖资源配置）"
                      className="w-full rounded-lg border border-gray-700 bg-gray-950 px-3 py-2 font-mono text-xs text-gray-100"
                    />
                    <textarea
                      value={headers}
                      onChange={(e) => setHeaders(e.target.value)}
                      rows={2}
                      placeholder='请求头 JSON（可选），如 {"Authorization": "Bearer xxx"}'
                      className="w-full rounded-lg border border-gray-700 bg-gray-950 px-3 py-2 font-mono text-xs text-gray-100"
                    />
                  </>
                ) : subtype === "http" ? (
                  <>
                    <div className="flex gap-2">
                      <input
                        value={method}
                        onChange={(e) => setMethod(e.target.value.toUpperCase())}
                        className="w-24 rounded-lg border border-gray-700 bg-gray-950 px-3 py-2 text-sm text-gray-100"
                      />
                      <input
                        value={path}
                        onChange={(e) => setPath(e.target.value)}
                        className="flex-1 rounded-lg border border-gray-700 bg-gray-950 px-3 py-2 text-sm text-gray-100"
                      />
                    </div>
                    <textarea
                      value={query}
                      onChange={(e) => setQuery(e.target.value)}
                      rows={2}
                      placeholder='Query 参数 JSON，如 {"limit": 10}'
                      className="w-full rounded-lg border border-gray-700 bg-gray-950 px-3 py-2 font-mono text-xs text-gray-100"
                    />
                    <textarea
                      value={body}
                      onChange={(e) => setBody(e.target.value)}
                      rows={4}
                      placeholder="请求体 JSON（POST/PUT/PATCH）"
                      className="w-full rounded-lg border border-gray-700 bg-gray-950 px-3 py-2 font-mono text-xs text-gray-100"
                    />
                    <textarea
                      value={headers}
                      onChange={(e) => setHeaders(e.target.value)}
                      rows={2}
                      placeholder='请求头 JSON，如 {"Authorization": "Bearer xxx", "X-API-Key": "..."}'
                      className="w-full rounded-lg border border-gray-700 bg-gray-950 px-3 py-2 font-mono text-xs text-gray-100"
                    />
                  </>
                ) : (
                  <>
                    <p className="text-sm text-gray-300">{selected.name}</p>
                    {selected.input_schema != null && (
                      <pre className="max-h-32 w-full min-w-0 overflow-auto whitespace-pre-wrap break-words rounded-lg border border-gray-800 bg-gray-950 p-2 text-xs text-gray-500">
                        {JSON.stringify(selected.input_schema, null, 2)}
                      </pre>
                    )}
                    <textarea
                      value={args}
                      onChange={(e) => setArgs(e.target.value)}
                      rows={5}
                      placeholder='参数 JSON，如 {"city": "北京"}'
                      className="w-full rounded-lg border border-gray-700 bg-gray-950 px-3 py-2 font-mono text-xs text-gray-100"
                    />
                  </>
                )}

                <button
                  type="button"
                  onClick={invoke}
                  disabled={invoking}
                  className="rounded-xl bg-blue-600 px-4 py-2 text-sm font-medium text-white hover:bg-blue-500 disabled:opacity-50"
                >
                  {invoking ? "调用中…" : "调用"}
                </button>

                {result != null && (
                  <pre className="max-h-80 w-full min-w-0 overflow-auto whitespace-pre-wrap break-words rounded-xl border border-gray-800 bg-gray-950 p-3 text-xs text-gray-200 lg:max-h-none lg:min-h-0 lg:flex-1">
                    {JSON.stringify(result, null, 2)}
                  </pre>
                )}
              </div>
            )}
          </div>
        </div>
      )}
    </section>
  );
}
