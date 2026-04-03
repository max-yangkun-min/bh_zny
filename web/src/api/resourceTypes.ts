export interface ResourceItem {
  id: number;
  type: string;
  name: string;
  description: string;
  tags: string[];
  subtype: string;
  driver: string | null;
  config: Record<string, unknown>;
  created_at: string;
  updated_at: string;
  status: string | null;
  status_message: string | null;
  last_tested_at: string | null;
}

export interface TestConnectionResponse {
  success: boolean;
  message: string;
  latency_ms: number | null;
}

export type ResourceBase = ResourceItem;
export type DataSource = ResourceItem;
export type KnowledgeBase = ResourceItem;
export type Agent = ResourceItem;

export interface CreateResourceRequest {
  name: string;
  description?: string;
  tags?: string[];
  subtype: string;
  driver?: string;
  config: Record<string, unknown>;
}

export interface UpdateResourceRequest {
  name?: string;
  description?: string;
  tags?: string[];
  config?: Record<string, unknown>;
}

export interface ResourceListResponse {
  items: ResourceItem[];
  total: number;
}

export interface Scenario {
  id: number;
  type: string;
  name: string;
  description: string;
  examples: string[];
  skills: string[];
  image: string | null;
  created_at: string;
  updated_at: string;
}

export interface CreateScenarioRequest {
  name: string;
  description?: string;
  examples?: string[];
  skills?: string[];
  image?: string | null;
}

export interface UpdateScenarioRequest {
  name?: string;
  description?: string;
  examples?: string[];
  skills?: string[];
  image?: string | null;
}

export interface ScenarioListResponse {
  items: Scenario[];
  total: number;
}
