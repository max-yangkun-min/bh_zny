import { fetchJSON, getAuthHeaders, safeParseJson } from "./http";
import type { ResourceItem, ResourceListResponse } from "./resourceTypes";
import type {
  HealthCheckLog,
  ProviderListResponse,
  RegisterProviderRequest,
  ToolInfo,
  ToolProviderDetail,
  ToolProviderSummary,
} from "./toolTypes";

interface RawToolInfo {
  id: number;
  tool_key: string;
  name: string;
  description: string;
  input_schema_json: string;
  extra_json: string;
}

interface RawProviderDetail extends ResourceItem {
  tools?: RawToolInfo[];
  health_check_logs?: HealthCheckLog[];
}

const BASE = "";

function mapTool(raw: RawToolInfo): ToolInfo {
  return {
    id: raw.id,
    tool_key: raw.tool_key,
    name: raw.name,
    description: raw.description,
    input_schema: safeParseJson(raw.input_schema_json),
    extra: safeParseJson(raw.extra_json),
  };
}

export async function fetchProviders(): Promise<ProviderListResponse> {
  return fetchJSON<ResourceListResponse>(`${BASE}/tools/providers`);
}

export async function fetchProviderDetail(id: number): Promise<ToolProviderDetail> {
  const raw = await fetchJSON<RawProviderDetail>(`${BASE}/tools/providers/${id}`);
  return {
    ...raw,
    tools: (raw.tools ?? []).map(mapTool),
    health_check_logs: raw.health_check_logs ?? [],
  };
}

export async function registerProvider(req: RegisterProviderRequest): Promise<ToolProviderSummary> {
  return fetchJSON<ResourceItem>(`${BASE}/tools/providers`, {
    method: "POST",
    headers: { "Content-Type": "application/json", ...getAuthHeaders() },
    body: JSON.stringify(req),
  });
}

export async function updateProvider(
  id: number,
  req: { name?: string; description?: string; url?: string; tags?: string[]; config?: Record<string, unknown> },
): Promise<ToolProviderSummary> {
  return fetchJSON<ResourceItem>(`${BASE}/tools/providers/${id}`, {
    method: "PUT",
    headers: { "Content-Type": "application/json", ...getAuthHeaders() },
    body: JSON.stringify(req),
  });
}

export async function deleteProvider(id: number): Promise<void> {
  await fetchJSON(`${BASE}/tools/providers/${id}`, {
    method: "DELETE",
    headers: getAuthHeaders(),
  });
}

export async function refreshProvider(id: number): Promise<ToolProviderSummary> {
  return fetchJSON<ResourceItem>(`${BASE}/tools/providers/${id}/refresh`, {
    method: "POST",
    headers: getAuthHeaders(),
  });
}
