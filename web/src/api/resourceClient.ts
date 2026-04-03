import { fetchJSON, getAuthHeaders } from "./http";
import type {
  CreateResourceRequest,
  CreateScenarioRequest,
  ResourceItem,
  ResourceListResponse,
  Scenario,
  ScenarioListResponse,
  TestConnectionResponse,
  UpdateResourceRequest,
  UpdateScenarioRequest,
} from "./resourceTypes";

const BASE = "";

// --- Data Sources ---

export async function fetchDataSources(): Promise<ResourceListResponse> {
  return fetchJSON<ResourceListResponse>(`${BASE}/data-sources`);
}

export async function fetchDataSource(id: number): Promise<ResourceItem> {
  return fetchJSON<ResourceItem>(`${BASE}/data-sources/${id}`);
}

export async function createDataSource(req: CreateResourceRequest): Promise<ResourceItem> {
  return fetchJSON<ResourceItem>(`${BASE}/data-sources`, {
    method: "POST",
    headers: { "Content-Type": "application/json", ...getAuthHeaders() },
    body: JSON.stringify(req),
  });
}

export async function updateDataSource(id: number, req: UpdateResourceRequest): Promise<ResourceItem> {
  return fetchJSON<ResourceItem>(`${BASE}/data-sources/${id}`, {
    method: "PUT",
    headers: { "Content-Type": "application/json", ...getAuthHeaders() },
    body: JSON.stringify(req),
  });
}

export async function deleteDataSource(id: number): Promise<void> {
  await fetchJSON(`${BASE}/data-sources/${id}`, { method: "DELETE", headers: getAuthHeaders() });
}

export async function fetchDataSourceTemplate(subtype: string, driver: string): Promise<Record<string, unknown>> {
  return fetchJSON(`${BASE}/data-sources/templates/${subtype}/${driver}`);
}

export async function testDataSourceConnection(id: number): Promise<TestConnectionResponse> {
  return fetchJSON<TestConnectionResponse>(`${BASE}/data-sources/${id}/test`, {
    method: "POST",
    headers: getAuthHeaders(),
  });
}

// --- Knowledge Bases ---

export async function fetchKnowledgeBases(): Promise<ResourceListResponse> {
  return fetchJSON<ResourceListResponse>(`${BASE}/knowledge-bases`);
}

export async function fetchKnowledgeBase(id: number): Promise<ResourceItem> {
  return fetchJSON<ResourceItem>(`${BASE}/knowledge-bases/${id}`);
}

export async function createKnowledgeBase(req: CreateResourceRequest): Promise<ResourceItem> {
  return fetchJSON<ResourceItem>(`${BASE}/knowledge-bases`, {
    method: "POST",
    headers: { "Content-Type": "application/json", ...getAuthHeaders() },
    body: JSON.stringify(req),
  });
}

export async function updateKnowledgeBase(id: number, req: UpdateResourceRequest): Promise<ResourceItem> {
  return fetchJSON<ResourceItem>(`${BASE}/knowledge-bases/${id}`, {
    method: "PUT",
    headers: { "Content-Type": "application/json", ...getAuthHeaders() },
    body: JSON.stringify(req),
  });
}

export async function deleteKnowledgeBase(id: number): Promise<void> {
  await fetchJSON(`${BASE}/knowledge-bases/${id}`, { method: "DELETE", headers: getAuthHeaders() });
}

// --- Agents ---

export async function fetchAgents(): Promise<ResourceListResponse> {
  return fetchJSON<ResourceListResponse>(`${BASE}/agents`);
}

export async function fetchAgent(id: number): Promise<ResourceItem> {
  return fetchJSON<ResourceItem>(`${BASE}/agents/${id}`);
}

export async function createAgent(req: CreateResourceRequest): Promise<ResourceItem> {
  return fetchJSON<ResourceItem>(`${BASE}/agents`, {
    method: "POST",
    headers: { "Content-Type": "application/json", ...getAuthHeaders() },
    body: JSON.stringify(req),
  });
}

export async function updateAgent(id: number, req: UpdateResourceRequest): Promise<ResourceItem> {
  return fetchJSON<ResourceItem>(`${BASE}/agents/${id}`, {
    method: "PUT",
    headers: { "Content-Type": "application/json", ...getAuthHeaders() },
    body: JSON.stringify(req),
  });
}

export async function deleteAgent(id: number): Promise<void> {
  await fetchJSON(`${BASE}/agents/${id}`, { method: "DELETE", headers: getAuthHeaders() });
}

// --- Scenarios ---

export async function fetchScenarios(): Promise<ScenarioListResponse> {
  return fetchJSON<ScenarioListResponse>(`${BASE}/scenarios`);
}

export async function fetchScenario(id: number): Promise<Scenario> {
  return fetchJSON<Scenario>(`${BASE}/scenarios/${id}`);
}

export async function createScenario(req: CreateScenarioRequest): Promise<Scenario> {
  return fetchJSON<Scenario>(`${BASE}/scenarios`, {
    method: "POST",
    headers: { "Content-Type": "application/json", ...getAuthHeaders() },
    body: JSON.stringify(req),
  });
}

export async function updateScenario(id: number, req: UpdateScenarioRequest): Promise<Scenario> {
  return fetchJSON<Scenario>(`${BASE}/scenarios/${id}`, {
    method: "PUT",
    headers: { "Content-Type": "application/json", ...getAuthHeaders() },
    body: JSON.stringify(req),
  });
}

export async function deleteScenario(id: number): Promise<void> {
  await fetchJSON(`${BASE}/scenarios/${id}`, { method: "DELETE", headers: getAuthHeaders() });
}
