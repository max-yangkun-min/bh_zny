import { fetchJSON } from "./http";
import { RESOURCE_TEMPLATES, getTemplate } from "../data/resourceTemplates";
import type {
  CreateResourceRequest,
  ResourceDetail,
  ResourceItem,
  ResourceListResponse,
  DiscoveredTool,
  TemplateInfo,
  TestResult,
  UpdateResourceRequest,
} from "./resourceTypes";

const BASE = "/api";

// ---------------------------------------------------------------------------
// Resource CRUD
// ---------------------------------------------------------------------------

export async function fetchResources(
  type?: string,
  subtype?: string,
  options?: { ownerMe?: boolean },
): Promise<ResourceListResponse> {
  const params = new URLSearchParams();
  if (type) params.set("type", type);
  if (subtype) params.set("subtype", subtype);
  if (options?.ownerMe) params.set("owner", "me");
  const qs = params.toString();
  return fetchJSON<ResourceListResponse>(`${BASE}/resources${qs ? `?${qs}` : ""}`);
}

export async function fetchResource(
  id: number,
  options?: { reveal?: boolean },
): Promise<ResourceDetail> {
  const qs = options?.reveal ? "?reveal=true" : "";
  return fetchJSON<ResourceDetail>(`${BASE}/resources/${id}${qs}`);
}

export async function createResource(req: CreateResourceRequest): Promise<ResourceItem> {
  return fetchJSON<ResourceItem>(`${BASE}/resources`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(req),
  });
}

export async function updateResource(
  id: number,
  req: UpdateResourceRequest,
): Promise<ResourceItem> {
  return fetchJSON<ResourceItem>(`${BASE}/resources/${id}`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(req),
  });
}

export async function deleteResource(id: number): Promise<void> {
  await fetchJSON(`${BASE}/resources/${id}`, { method: "DELETE" });
}

// 测试连接：测已存资源（需登录，结果落库）。
export async function testResource(body: { id: number; test_message?: string }): Promise<TestResult> {
  return fetchJSON<TestResult>(`${BASE}/resources/test`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

// 深度交互（仅 tool/http、tool/mcp）：列工具 + 试调用。
export async function discoverResourceTools(id: number): Promise<DiscoveredTool[]> {
  return fetchJSON<DiscoveredTool[]>(`${BASE}/resources/${id}/discover`, { method: "POST" });
}

export async function invokeResourceTool(
  id: number,
  call: Record<string, unknown>,
): Promise<Record<string, unknown>> {
  return fetchJSON<Record<string, unknown>>(`${BASE}/resources/${id}/invoke`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(call),
  });
}

// ---------------------------------------------------------------------------
// Static form templates — data bundled with the frontend (no /api/templates).
// ---------------------------------------------------------------------------

export async function fetchTemplates(): Promise<Record<string, TemplateInfo>> {
  return RESOURCE_TEMPLATES;
}

export async function fetchTemplate(
  type: string,
  subtype: string,
  driver?: string,
): Promise<TemplateInfo> {
  const tpl = getTemplate(type, subtype, driver);
  if (!tpl) {
    throw new Error(`No template for ${type}/${subtype}${driver ? `/${driver}` : ""}`);
  }
  return tpl;
}
