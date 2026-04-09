import { fetchJSON, getAuthHeaders } from "./http";
import type {
  ActionResult,
  CreateResourceRequest,
  ResourceDetail,
  ResourceItem,
  ResourceListResponse,
  TemplateInfo,
  UpdateResourceRequest,
} from "./resourceTypes";

const BASE = "/api";

// --- Resources ---

export async function fetchResources(
  type?: string,
  subtype?: string,
): Promise<ResourceListResponse> {
  const params = new URLSearchParams();
  if (type) params.set("type", type);
  if (subtype) params.set("subtype", subtype);
  const qs = params.toString();
  return fetchJSON<ResourceListResponse>(`${BASE}/resources${qs ? `?${qs}` : ""}`);
}

export async function fetchResource(id: number): Promise<ResourceDetail> {
  return fetchJSON<ResourceDetail>(`${BASE}/resources/${id}`);
}

export async function createResource(req: CreateResourceRequest): Promise<ResourceItem> {
  return fetchJSON<ResourceItem>(`${BASE}/resources`, {
    method: "POST",
    headers: { "Content-Type": "application/json", ...getAuthHeaders() },
    body: JSON.stringify(req),
  });
}

export async function updateResource(
  id: number,
  req: UpdateResourceRequest,
): Promise<ResourceItem> {
  return fetchJSON<ResourceItem>(`${BASE}/resources/${id}`, {
    method: "PUT",
    headers: { "Content-Type": "application/json", ...getAuthHeaders() },
    body: JSON.stringify(req),
  });
}

export async function deleteResource(id: number): Promise<void> {
  await fetchJSON(`${BASE}/resources/${id}`, {
    method: "DELETE",
    headers: getAuthHeaders(),
  });
}

export async function executeAction(
  id: number,
  action: string,
  params?: Record<string, unknown>,
): Promise<ActionResult> {
  return fetchJSON<ActionResult>(`${BASE}/resources/${id}/actions/${action}`, {
    method: "POST",
    headers: { "Content-Type": "application/json", ...getAuthHeaders() },
    body: JSON.stringify({ params: params ?? {} }),
  });
}

// --- Templates ---

export async function fetchTemplates(): Promise<Record<string, TemplateInfo>> {
  return fetchJSON<Record<string, TemplateInfo>>(`${BASE}/templates`);
}

export async function fetchTemplate(
  type: string,
  subtype: string,
  driver?: string,
): Promise<TemplateInfo> {
  const params = new URLSearchParams();
  if (driver) params.set("driver", driver);
  const qs = params.toString();
  return fetchJSON<TemplateInfo>(
    `${BASE}/templates/${type}/${subtype}${qs ? `?${qs}` : ""}`,
  );
}

// --- Convenience wrappers ---

export async function testConnection(id: number): Promise<ActionResult> {
  return executeAction(id, "test_connection");
}

export async function discoverTools(id: number): Promise<ActionResult> {
  return executeAction(id, "discover");
}
