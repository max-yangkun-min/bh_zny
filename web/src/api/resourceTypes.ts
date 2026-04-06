export interface ActionDef {
  key: string;
  label: string;
  group: string;
  description: string;
  params_schema: Record<string, unknown> | null;
  dangerous: boolean;
}

export interface ResourceItem {
  id: number;
  type: string;
  subtype: string;
  driver: string | null;
  name: string;
  description: string;
  tags: string[];
  config: Record<string, unknown>;
  status: string | null;
  status_message: string | null;
  last_checked_at: string | null;
  extra: Record<string, unknown>;
  capabilities: string[];
  actions: ActionDef[];
  created_at: string;
  updated_at: string;
}

export interface ResourceDetail extends ResourceItem {
  tools: ToolInfo[];
  health_check_logs: HealthCheckLog[];
}

export interface ToolInfo {
  id: number;
  resource_id: number;
  tool_key: string;
  name: string;
  description: string;
  input_schema: unknown;
  extra: unknown;
}

export interface HealthCheckLog {
  id: number;
  resource_id: number;
  status: string;
  message: string | null;
  latency_ms: number | null;
  checked_at: string;
}

export interface CreateResourceRequest {
  type: string;
  subtype: string;
  driver?: string | null;
  name: string;
  description?: string;
  tags?: string[];
  config?: Record<string, unknown>;
  extra?: Record<string, unknown>;
}

export interface UpdateResourceRequest {
  name?: string;
  description?: string;
  tags?: string[];
  config?: Record<string, unknown>;
  extra?: Record<string, unknown>;
}

export interface ResourceListResponse {
  items: ResourceItem[];
  total: number;
}

export interface ActionResult {
  success: boolean;
  message: string;
  data: Record<string, unknown>;
  latency_ms: number | null;
}

export interface TemplateInfo {
  type: string;
  subtype: string;
  driver: string | null;
  display_name: string;
  description: string;
  capabilities: string[];
  actions: ActionDef[];
  fields: ConfigField[];
  defaults: Record<string, unknown>;
}

export interface ConfigField {
  key: string;
  label: string;
  field_type: string;
  placeholder?: string;
  required?: boolean;
  default?: unknown;
  options?: string[];
  secret?: boolean;
}
