import type { ResourceItem, ResourceListResponse } from "./resourceTypes";

export type ToolProviderType = "mcp" | "http";
export type ToolHealthStatus = "healthy" | "unhealthy" | "unknown";

export interface ToolInfo {
  id: number;
  tool_key: string;
  name: string;
  description: string;
  input_schema: unknown;
  extra: unknown;
}

// Tool provider summary is now a ResourceItem with tool-specific fields in config
export type ToolProviderSummary = ResourceItem;

export interface ToolProviderDetail extends ResourceItem {
  tools: ToolInfo[];
  health_check_logs: HealthCheckLog[];
}

export interface HealthCheckLog {
  id: number;
  provider_id: number;
  status: string;
  message: string | null;
  latency_ms: number | null;
  checked_at: string;
}

export interface RegisterProviderRequest {
  provider_type: ToolProviderType;
  name: string;
  description: string;
  url: string;
  tags: string[];
  config: Record<string, unknown>;
}

export { type ResourceListResponse as ProviderListResponse };
