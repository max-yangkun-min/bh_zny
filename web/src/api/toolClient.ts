import type {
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

interface RawProviderSummary {
  id: number;
  provider_type: ToolProviderSummary["provider_type"];
  name: string;
  description: string;
  normalized_url: string;
  health_status: ToolProviderSummary["health_status"];
  health_message: string | null;
  last_checked_at: string | null;
  tool_count: number;
  tags: string;
  created_at: string;
}

interface RawProviderDetail extends RawProviderSummary {
  tools?: RawToolInfo[];
}

interface RawProviderListResponse {
  providers: RawProviderSummary[];
}

const BASE = "";

function getAuthHeaders(): HeadersInit {
  if (typeof window === "undefined") {
    return {};
  }

  const apiKey =
    window.localStorage.getItem("bladehub_api_key") ??
    window.localStorage.getItem("api_key") ??
    import.meta.env.VITE_API_KEY;

  if (!apiKey) {
    return {};
  }

  return {
    Authorization: apiKey.startsWith("Bearer ") ? apiKey : `Bearer ${apiKey}`,
  };
}

function safeParseJson(value: string): unknown {
  try {
    return JSON.parse(value);
  } catch {
    return value;
  }
}

function parseTags(value: string): string[] {
  return value
    .split(",")
    .map((tag) => tag.trim())
    .filter(Boolean);
}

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

function mapProvider(raw: RawProviderSummary): ToolProviderSummary {
  return {
    id: raw.id,
    provider_type: raw.provider_type,
    name: raw.name,
    description: raw.description,
    url: raw.normalized_url,
    health_status: raw.health_status,
    health_message: raw.health_message,
    last_checked_at: raw.last_checked_at,
    tool_count: raw.tool_count,
    tags: parseTags(raw.tags),
    created_at: raw.created_at,
  };
}

function mapProviderDetail(raw: RawProviderDetail): ToolProviderDetail {
  const tools = (raw.tools ?? []).map(mapTool);
  return {
    ...mapProvider({ ...raw, tool_count: raw.tool_count ?? tools.length }),
    tools,
  };
}

async function fetchJSON<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, init);
  if (!res.ok) {
    let message = `API error: ${res.status} ${res.statusText}`;
    try {
      const data = (await res.json()) as { detail?: unknown };
      if (typeof data.detail === "string") {
        message = data.detail;
      }
    } catch {
      // ignore
    }
    throw new Error(message);
  }

  if (res.status === 204) {
    return undefined as T;
  }

  return res.json() as Promise<T>;
}

export async function fetchProviders(): Promise<ProviderListResponse> {
  const res = await fetchJSON<RawProviderListResponse>(`${BASE}/tools/providers`);
  return {
    providers: res.providers.map(mapProvider),
  };
}

export async function fetchProviderDetail(id: number): Promise<ToolProviderDetail> {
  const res = await fetchJSON<RawProviderDetail>(`${BASE}/tools/providers/${id}`);
  return mapProviderDetail(res);
}

export async function registerProvider(req: RegisterProviderRequest): Promise<ToolProviderSummary> {
  const res = await fetchJSON<RawProviderSummary>(`${BASE}/tools/providers`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      ...getAuthHeaders(),
    },
    body: JSON.stringify(req),
  });
  return mapProvider(res);
}

export async function deleteProvider(id: number): Promise<void> {
  await fetchJSON(`${BASE}/tools/providers/${id}`, {
    method: "DELETE",
    headers: getAuthHeaders(),
  });
}

export async function refreshProvider(id: number): Promise<ToolProviderSummary> {
  const res = await fetchJSON<RawProviderSummary>(`${BASE}/tools/providers/${id}/refresh`, {
    method: "POST",
    headers: getAuthHeaders(),
  });
  return mapProvider(res);
}
