import { fetchJSON } from "./http";
import { RESOURCE_TEMPLATES, getTemplate } from "../data/resourceTemplates";
import type {
  CreateResourceRequest,
  ResourceDetail,
  ResourceItem,
  ResourceListResponse,
  TemplateInfo,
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
