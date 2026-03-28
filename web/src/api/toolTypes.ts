export type ToolProviderType = "mcp" | "openapi" | "n8n" | "dify";
export type ToolHealthStatus = "healthy" | "unhealthy" | "unknown";

export interface ToolInfo {
  id: number;
  tool_key: string;
  name: string;
  description: string;
  input_schema: unknown;
  extra: unknown;
}

export interface ToolProviderSummary {
  id: number;
  provider_type: ToolProviderType;
  name: string;
  description: string;
  url: string;
  health_status: ToolHealthStatus;
  health_message: string | null;
  last_checked_at: string | null;
  tool_count: number;
  tags: string[];
  created_at: string;
}

export interface ToolProviderDetail extends ToolProviderSummary {
  tools: ToolInfo[];
}

export interface RegisterProviderRequest {
  provider_type: ToolProviderType;
  name: string;
  description: string;
  url: string;
  tags: string[];
  config: Record<string, unknown>;
}

export interface ProviderListResponse {
  providers: ToolProviderSummary[];
}
